"""Extract frames: a video (or a part of it) as numbered pictures in a new folder next to it.

ffmpeg runs as the cyn-thumb account (like the player's conversions), reading the open file and handing the
pictures back through a pipe; they're written here, owned by whoever asked. No AI, no queue behind Have fun."""
import os
import secrets
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import files, preview, safepath

router = APIRouter(prefix="/api/frames", tags=["frames"])
FILES_USER = preview.FILES_USER
MAX_FRAMES = 200_000
MAX_RUNNING = 2
_jobs: dict[str, dict] = {}
_lock = threading.Lock()
END = {"jpg": b"\xff\xd9"}                  # (where each JPEG in the pipe ends)


class FramesBody(BaseModel):
    path: str
    fps: float = Field(0, ge=0, le=240)          # 0 = every frame
    start: float = Field(0, ge=0)
    length: float = Field(0, ge=0)               # 0 = to the end
    fmt: str = Field("png", pattern="^(png|jpg)$")


def frame_name(i: int, fmt: str) -> str:
    return f"frame_{i + 1:05d}.{fmt}"


def count(duration: float, video_fps: float | None, fps: float, start: float, length: float) -> int:
    span = max(0.0, duration - start)
    if length > 0:
        span = min(span, length)
    return int(span * (fps or video_fps or 30) + 1e-6)


def command(fd: int, fps: float, start: float, length: float, fmt: str) -> list[str]:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-fd", str(fd), "-i", "fd:", "-map", "0:v:0"]
    if length > 0:
        cmd += ["-t", f"{length:.3f}"]
    if fps > 0:
        cmd += ["-vf", f"fps={fps:g}"]
    else:
        cmd += ["-fps_mode", "passthrough"]
    cmd += ["-f", "image2pipe"] + (["-vcodec", "png"] if fmt == "png" else ["-vcodec", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj420p"])
    return cmd + ["-"]


def _png_len(buf: bytearray) -> int:
    """How long the PNG at the front is (walking its chunks to IEND), or 0 when it hasn't all arrived."""
    i = 8
    while i + 8 <= len(buf):
        n = int.from_bytes(buf[i:i + 4], "big")
        kind = bytes(buf[i + 4:i + 8])
        i += 12 + n
        if kind == b"IEND":
            return i if i <= len(buf) else 0
    return 0


def split(buf: bytearray, fmt: str):
    """Whole pictures off the front of what the pipe has sent so far."""
    if fmt == "png":
        while (n := _png_len(buf)):
            yield bytes(buf[:n])
            del buf[:n]
        return
    end = END[fmt]                              # (JPEG: FF D9 can't appear inside - 0xFF bytes are stuffed)
    while True:
        i = buf.find(end)
        if i < 0:
            return
        n = i + len(end)
        yield bytes(buf[:n])
        del buf[:n]


def _write(dfd: int, name: str, data: bytes, user: dict) -> None:
    tmp = safepath.tmp_name("frm")
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o664, dir_fd=dfd)
        with os.fdopen(f, "wb") as out:
            out.write(data)
        files._own_at(dfd, tmp, user)
        safepath.publish(dfd, tmp, dfd, name, unique=False)
    finally:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass


def _new_folder(pfd: int, name: str, user: dict) -> tuple[str, int]:
    for cand in safepath.names(name):
        try:
            os.mkdir(cand, 0o775, dir_fd=pfd)
        except FileExistsError:
            continue
        files._own_at(pfd, cand, user)
        return cand, os.open(cand, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
    raise HTTPException(409, "too many frame folders")


def _run(j: dict) -> None:
    fd = dfd = None
    try:
        fd = safepath.open_file(j["root"], j["full"])
        pfd = safepath.open_dir(j["root"], os.path.dirname(j["full"]))
        try:
            j["folder"], dfd = _new_folder(pfd, j["folder"], j["user"])
        finally:
            os.close(pfd)
        j["out"] = f"{j['folder_path']}/{j['folder']}"
        p = subprocess.Popen(preview._sandboxed(command(fd, j["fps"], j["start"], j["length"], j["fmt"])),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(fd,), preexec_fn=preview._tc_limits,
                             env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        j["proc"] = p
        os.close(fd)
        fd = None
        buf = bytearray()
        while True:
            chunk = p.stdout.read(1 << 20)
            if not chunk:
                break
            buf += chunk
            for pic in split(buf, j["fmt"]):
                _write(dfd, frame_name(j["done"], j["fmt"]), pic, j["user"])
                j["done"] += 1
                if j["done"] >= MAX_FRAMES:
                    p.kill()
                    break
            if j.get("cancel"):
                p.kill()
                break
        err = p.stderr.read().decode("utf-8", "replace").strip()
        rc = p.wait()
        if j.get("cancel"):
            j["state"] = "cancelled"
        elif rc != 0 and not j["done"]:
            j.update(state="failed", error=(err[-200:] or "ffmpeg stopped"))
        else:
            j["state"] = "done"
    except Exception as e:                       # (shown in the window: the job doesn't just vanish)
        j.update(state="failed", error=getattr(e, "detail", None) or str(e))
    finally:
        j.pop("proc", None)
        j["finished"] = time.time()
        for x in (fd, dfd):
            if x is not None:
                os.close(x)


def _public(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "state", "done", "total", "out", "error", "source_name", "fmt")}


@router.post("")
def extract(body: FramesBody, user=Depends(FILES_USER)):
    share, full = files.resolve(user, body.path)
    if not os.path.isfile(full) or preview.kind_of(full) != "video":
        raise HTTPException(415, "that isn't a video")
    folder_path = body.path.rsplit("/", 1)[0]
    files.resolve(user, folder_path, write=True)
    root = os.path.realpath(share["path"])
    info = preview.probe(root, full)
    if not info.get("duration"):
        raise HTTPException(415, "couldn't read that video")
    n = count(info["duration"], info.get("fps"), body.fps, body.start, body.length)
    if n < 1:
        raise HTTPException(400, "there are no frames in that part of the video")
    if n > MAX_FRAMES:
        raise HTTPException(413, f"that's {n} frames - {MAX_FRAMES} at most: pick fewer frames a second, or a shorter part")
    with _lock:
        if sum(1 for x in _jobs.values() if x["state"] == "working") >= MAX_RUNNING:
            raise HTTPException(429, "two are already being extracted - wait for one to finish")
        for k in [k for k, x in _jobs.items() if x["state"] != "working" and time.time() - x.get("finished", 0) > 86400]:
            del _jobs[k]
        stem = os.path.splitext(os.path.basename(full))[0]
        j = {"id": secrets.token_hex(6), "owner": user["user"], "user": user, "state": "working", "done": 0, "total": n,
             "root": root, "full": full, "folder_path": folder_path, "folder": f"{stem} - frames", "out": "",
             "source_name": os.path.basename(full), "fps": body.fps, "start": body.start, "length": body.length,
             "fmt": body.fmt, "error": ""}
        _jobs[j["id"]] = j
    threading.Thread(target=_run, args=(j,), daemon=True).start()
    return _public(j)


@router.get("/{jid}")
def job(jid: str, user=Depends(FILES_USER)):
    j = _jobs.get(jid)
    if not j or j["owner"] != user["user"]:
        raise HTTPException(404, "no such extraction")
    return _public(j)


@router.delete("/{jid}")
def cancel(jid: str, user=Depends(FILES_USER)):
    j = _jobs.get(jid)
    if not j or j["owner"] != user["user"]:
        raise HTTPException(404, "no such extraction")
    j["cancel"] = True
    p = j.get("proc")
    if p:
        p.kill()
    return {"ok": True}
