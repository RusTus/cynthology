"""Extract frames: a video (or a part of it) as numbered pictures in a new folder next to it.

ffmpeg runs as the cyn-thumb account (like the player's conversions), reading the open file and handing the
pictures back through a pipe; they're written here, owned by whoever asked. No AI, no queue behind Have fun."""
import os
import secrets
import stat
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


def fps_tag(fps) -> str:
    """" (29.97 fps)": the rate the frames were taken out at, on the folder - Make a video reads it back."""
    return f" ({round(fps, 3):g} fps)" if fps else ""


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
    return {k: j.get(k) for k in ("id", "kind", "state", "done", "total", "out", "result", "error", "source_name", "fmt")}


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
             "root": root, "full": full, "folder_path": folder_path, "folder": f"{stem} - frames{fps_tag(body.fps or info.get('fps'))}", "out": "",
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


# ---- and back again: pictures (in name order) into a video ----

PIC_EXT = {".png": "png", ".jpg": "mjpeg", ".jpeg": "mjpeg"}
MAX_PICTURES = 200_000


class VideoBody(BaseModel):
    paths: list[str] = []                       # these pictures (one folder) ...
    folder: str = ""                            # ... or every picture in this folder
    fps: float = Field(24, ge=0.5, le=120)
    sound: str = ""                             # a video or music file to take the sound from (optional)
    sound_start: float = Field(0, ge=0)


def video_name(folder: str) -> str:
    """The video's name from its pictures' folder, without the rate tag: "Trip - frames (29.97 fps)" -> "Trip - frames",
    "Trip - make it snow (frames, 8 fps)" -> "Trip - make it snow"."""
    import re
    return re.sub(r" \(frames(, [\d.]+ fps)?\)$| \([\d.]+ fps\)$", "", folder).strip() or "pictures"


def natural_key(name: str):
    """frame_2 before frame_10 (numbers compared as numbers)."""
    import re
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", name)]


def video_args(codec: str, fps: float, size: tuple[int, int] | None, sound: str | None, sound_start: float, out: str) -> list[str]:
    """ffmpeg: the pictures arrive one after another on stdin (pure; unit tested)."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "image2pipe", "-framerate", f"{fps:g}",
           "-c:v", codec, "-i", "-"]
    if sound:
        cmd += [*(["-ss", f"{sound_start:g}"] if sound_start > 0 else []), "-i", sound, "-map", "0:v", "-map", "1:a:0?",
                "-c:a", "aac", "-b:a", "192k", "-shortest"]
    if size:                                    # (pictures of another size are fitted into the first one's, not stretched)
        w, h = size[0] // 2 * 2, size[1] // 2 * 2
        vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    else:
        vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    return cmd + ["-vf", vf, "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-r", f"{fps:g}",
                  "-movflags", "+faststart", "-f", "mp4", out]


def _size(fd: int) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(os.fdopen(os.dup(fd), "rb")) as im:
            return im.size
    except Exception:                           # (no Pillow, or it can't tell: ffmpeg just keeps each one's own size)
        return None


def _run_video(j: dict) -> None:
    pfd = afd = None
    tmp = safepath.tmp_name("frv") + ".mp4"
    try:
        first = safepath.open_file(j["root"], j["pictures"][0])
        try:
            size = _size(first)
        finally:
            os.close(first)
        if j["sound"]:
            afd = safepath.open_file(j["sroot"], j["sound"], os.O_RDONLY | os.O_NONBLOCK)
        pfd = safepath.open_dir(j["root"], j["out_dir"])
        cmd = video_args(j["codec"], j["fps"], size, f"/proc/self/fd/{afd}" if afd is not None else None, j["sound_start"],
                         f"/proc/self/fd/{pfd}/{tmp}")
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=tuple(x for x in (pfd, afd) if x is not None))
        j["proc"] = p
        err = []
        t = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
        t.start()
        try:
            for full in j["pictures"]:
                if j.get("cancel"):
                    break
                fd = safepath.open_file(j["root"], full)
                with os.fdopen(fd, "rb") as f:
                    while (chunk := f.read(1 << 20)):
                        p.stdin.write(chunk)
                j["done"] += 1
        except BrokenPipeError:
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass
        rc = p.wait()
        t.join(5)
        if j.get("cancel"):
            j["state"] = "cancelled"
            return
        if rc != 0:
            raise RuntimeError("couldn't put the video together: " + ((err[0] if err else b"").decode("utf-8", "replace").strip()[-200:] or "ffmpeg failed"))
        files._own_at(pfd, tmp, j["user"])
        name = safepath.publish(pfd, tmp, pfd, j["out_name"])
        j.update(state="done", result=f"{j['out_path']}/{name}", out=f"{j['out_path']}/{name}")
    except Exception as e:
        j.update(state="failed", error=getattr(e, "detail", None) or str(e))
    finally:
        j.pop("proc", None)
        j["finished"] = time.time()
        if pfd is not None:
            try:
                os.unlink(tmp, dir_fd=pfd)
            except OSError:
                pass
            os.close(pfd)
        if afd is not None:
            os.close(afd)


@router.post("/video")
def make_video(body: VideoBody, user=Depends(FILES_USER)):
    """Pictures back into a video: in name order (frame_2 before frame_10), so many a second, with sound if asked."""
    if body.folder:
        folder_path = body.folder.rstrip("/")
        share, folder = files.resolve(user, folder_path)
        if not os.path.isdir(folder):
            raise HTTPException(404, "no such folder")
        fd = safepath.open_dir(os.path.realpath(share["path"]), folder)
        try:
            names = [n for n in os.listdir(fd) if os.path.splitext(n)[1].lower() in PIC_EXT and not n.startswith(".")
                     and stat.S_ISREG(os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode)]
        finally:
            os.close(fd)
        fulls = [os.path.join(folder, n) for n in names]
    else:
        if not body.paths:
            raise HTTPException(400, "no pictures picked")
        folder_path = body.paths[0].rsplit("/", 1)[0]
        if any(p.rsplit("/", 1)[0] != folder_path for p in body.paths):
            raise HTTPException(400, "pick pictures from one folder")
        share, folder = files.resolve(user, folder_path)
        fulls = []
        for p in body.paths:
            _s, full = files.resolve(user, p)
            if os.path.splitext(full)[1].lower() not in PIC_EXT or not os.path.isfile(full):
                raise HTTPException(415, f"{p.rsplit('/', 1)[-1]} isn't a PNG or JPG picture")
            fulls.append(full)
    if not fulls:
        raise HTTPException(404, "no PNG or JPG pictures there")
    if len(fulls) > MAX_PICTURES:
        raise HTTPException(413, f"{len(fulls)} pictures - {MAX_PICTURES} at most")
    codecs = {PIC_EXT[os.path.splitext(f)[1].lower()] for f in fulls}
    if len(codecs) > 1:
        raise HTTPException(400, "that's a mix of PNG and JPG pictures - pick just one kind")
    fulls.sort(key=lambda f: natural_key(os.path.basename(f)))
    root = os.path.realpath(share["path"])
    # next to the folder they're in ("Trip - frames.mp4" beside "Trip - frames/"), or in it at the top of a shared folder
    top = os.path.realpath(folder) == root
    out_dir, out_path = (folder, folder_path) if top else (os.path.dirname(folder), folder_path.rsplit("/", 1)[0])
    files.resolve(user, out_path, write=True)
    sroot = sfull = ""
    if body.sound:
        s, sfull = files.resolve(user, body.sound)
        if not os.path.isfile(sfull) or preview.kind_of(sfull) not in ("video", "audio"):
            raise HTTPException(415, "the sound has to come from a video or music file")
        sroot = os.path.realpath(s["path"])
    with _lock:
        if sum(1 for x in _jobs.values() if x["state"] == "working") >= MAX_RUNNING:
            raise HTTPException(429, "two are already running - wait for one to finish")
        j = {"id": secrets.token_hex(6), "kind": "video", "owner": user["user"], "user": user, "state": "working", "done": 0,
             "total": len(fulls), "root": root, "pictures": fulls, "codec": codecs.pop(), "fps": body.fps,
             "sound": sfull, "sroot": sroot, "sound_start": body.sound_start, "out_dir": out_dir, "out_path": out_path,
             "out_name": f"{video_name(os.path.basename(folder))}.mp4", "out": "", "result": "",
             "source_name": f"{len(fulls)} pictures", "fmt": "", "error": ""}
        _jobs[j["id"]] = j
    threading.Thread(target=_run_video, args=(j,), daemon=True).start()
    return _public(j)
