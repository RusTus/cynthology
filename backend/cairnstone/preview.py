"""File previews (File Station and sharing links): thumbnails, media streaming, text viewing.

Thumbnails are made by thumbworker.py as the unprivileged cyn-thumb account (never as root),
with CPU, memory and time limits; it only gets the file descriptor opened here after the
access check. Results are cached in <state>/thumbs (keyed by file, size and modification
time; oldest removed beyond 1 GB).

Streaming: the browser's <video>/<audio>/PDF viewer can't send our Authorization header and
makes many range requests, so it gets a short-lived link for exactly one file.
"""
import hashlib
import json
import mimetypes
import os
import stat
import resource
import secrets
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import files, safepath
from .privileges import require_app
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/preview", tags=["preview"])
FILES_USER = require_app("files")       # (Control Panel > Application Privileges)
CACHE = os.path.join(STATE_DIR, "thumbs")
CACHE_MAX = 4 << 30          # (Photos fills it ahead of time: ~10 KB per picture)
SIZES = (256, 1600)
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".3gp", ".ts", ".mts", ".m2ts",
         ".flv", ".f4v", ".vob", ".ogv", ".divx", ".asf", ".rm", ".rmvb", ".m2v", ".dv", ".3g2", ".mxf"}
AUDIO = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav", ".wma", ".ac3", ".aiff", ".aif", ".mka",
         ".amr", ".ape", ".dts", ".m4b"}
TEXT = {".txt", ".md", ".log", ".csv", ".json", ".xml", ".yml", ".yaml", ".ini", ".conf", ".cfg", ".sh", ".py",
        ".js", ".css", ".html", ".htm", ".srt", ".nfo", ".toml", ".env", ".sql", ".c", ".h", ".cpp", ".java", ".go", ".rs"}
SANDBOX = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; media-src 'self'"}
_streams: dict[str, tuple[float, str]] = {}
_failed: dict[str, float] = {}                 # thumbnail key -> don't retry before (time)


def _fail(key: str) -> None:
    if len(_failed) > 5000:
        _failed.clear()
    _failed[key] = time.time() + 3600


_sem = threading.BoundedSemaphore(3)           # (a folder of 500 photos must not start 500 decoders)


def kind_of(name: str) -> str | None:
    ext = os.path.splitext(name.lower())[1]
    if ext in IMAGE:
        return "image"
    if ext in VIDEO:
        return "video"
    if ext == ".pdf":
        return "pdf"
    if ext in AUDIO:
        return "audio"
    if ext in TEXT:
        return "text"
    return None


def _limits():                                  # (runs in the worker before exec)
    resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (300 << 20, 300 << 20))


def cache_path(full: str, st: os.stat_result, size: int) -> str:
    """Where the thumbnail of this file version is cached (also filled ahead of time by Photos)."""
    key = hashlib.sha256(f"{full}|{st.st_ino}|{st.st_size}|{st.st_mtime_ns}|{size}".encode()).hexdigest()
    return os.path.join(CACHE, key[:2], key + ".webp")


def store_thumb(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


def in_encrypted_share(path: str) -> bool:
    from . import shares as shares_mod
    path = os.path.realpath(path)
    return any(s.get("encrypted") and (path == os.path.realpath(s["path"]) or path.startswith(os.path.realpath(s["path"]) + os.sep))
               for s in shares_mod.load())


def make_thumb(full: str, size: int, root: str | None = None, cache: bool = True) -> bytes:
    """root: the shared folder full was checked against (the file is opened below it without following links).
    cache=False (files in encrypted folders): made fresh each time, never written to the cache on the system disk."""
    kind = kind_of(full)
    if kind not in ("image", "video", "pdf"):
        raise HTTPException(415, "no thumbnail for this kind of file")
    st = os.stat(full)
    path = cache_path(full, st, size)
    key = os.path.basename(path)[:-5]
    try:
        if cache:
            with open(path, "rb") as f:
                os.utime(path)                  # (recently used: keep it)
                return f.read()
    except OSError:
        pass
    if _failed.get(key, 0) > time.time():               # (a file that couldn't be decoded: don't try again for a while)
        raise HTTPException(422, "can't make a thumbnail of this file")
    fd = safepath.open_file(root or os.path.dirname(full), full)
    try:
        backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [sys.executable, "-m", "cairnstone.thumbworker", kind, str(size), str(fd)]
        if not DEV:
            cmd = ["setpriv", "--reuid=cyn-thumb", "--regid=cyn-thumb", "--clear-groups", "--no-new-privs",
                   "--inh-caps=-all", "--bounding-set=-all", "--"] + cmd
        if not _sem.acquire(timeout=20):      # (busy: let the browser ask again instead of piling up threads)
            raise HTTPException(503, "busy making thumbnails - try again", headers={"Retry-After": "5"})
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60, cwd=backend, preexec_fn=_limits, pass_fds=(fd,),
                               env={"PATH": "/usr/bin:/bin", "PYTHONPATH": backend, "HOME": "/nonexistent"})
        finally:
            _sem.release()
    except subprocess.TimeoutExpired:
        _fail(key)
        raise HTTPException(504, "the thumbnail took too long")
    finally:
        os.close(fd)
    if r.returncode != 0 or not r.stdout:
        _fail(key)
        raise HTTPException(422, "can't make a thumbnail of this file")
    if cache:
        store_thumb(path, r.stdout)
        _trim_cache()
    return r.stdout


_last_trim = 0.0


def _trim_cache() -> None:
    global _last_trim
    if time.time() - _last_trim < 600:
        return
    _last_trim = time.time()
    entries = []
    for dp, _, fs in os.walk(CACHE):
        for f in fs:
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
                entries.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    total = sum(e[1] for e in entries)
    for _, sz, p in sorted(entries):
        if total <= CACHE_MAX * 0.8:
            break
        try:
            os.remove(p)
            total -= sz
        except OSError:
            pass


# ---------- API ----------

@router.get("/thumb")
def thumb(path: str, size: int = 256, user=Depends(FILES_USER)):
    share, full = files.resolve(user, path)
    if not os.path.isfile(full):
        raise HTTPException(404, "not a file")
    enc = bool(share.get("encrypted"))       # (an encrypted folder's pictures are never stored unencrypted - here or in the browser)
    data = make_thumb(full, 1600 if size > 256 else 256, root=os.path.realpath(share["path"]), cache=not enc)
    return Response(data, media_type="image/webp", headers={"Cache-Control": "no-store" if enc else "private, max-age=86400", **SANDBOX})


class StreamReq(BaseModel):
    path: str


@router.post("/stream")
def stream_link(body: StreamReq, user=Depends(FILES_USER)):
    """A link the browser's player can use directly (6 hours, this one file, many range requests).
    Video and audio the browser can't play (AVI, WMV, MPEG-2, AC-3 sound...) also get a link that
    converts it on the NAS while it plays (`tc`, with ?t=<seconds> to start further in)."""
    share, full = files.resolve(user, body.path)
    if not os.path.isfile(full) or kind_of(full) not in ("video", "audio", "pdf", "image"):
        raise HTTPException(415, "this file can't be played in the browser")
    root = os.path.realpath(share["path"])
    out = {"url": new_stream(root, full)}
    if kind_of(full) in ("video", "audio"):
        info = probe(root, full)
        out["tc"] = out["url"].replace("/api/preview/s/", "/api/preview/tc/", 1)
        out["transcode"] = needs_transcode(os.path.splitext(full)[1].lower(), info)
        out["duration"] = info.get("duration")
        out["fps"] = info.get("fps")
    srt = os.path.splitext(full)[0] + ".srt"            # (subtitles next to a video: Tape Capture writes them)
    if kind_of(full) == "video" and os.path.isfile(srt) and not os.path.islink(srt):
        out["subs"] = new_stream(root, srt).replace("/api/preview/s/", "/api/preview/vtt/", 1)
    en = os.path.splitext(full)[0] + ".en.srt"          # (and the English ones, for a tape in another language)
    if kind_of(full) == "video" and os.path.isfile(en) and not os.path.islink(en):
        out["subs_en"] = new_stream(root, en).replace("/api/preview/s/", "/api/preview/vtt/", 1)
    return out


class FrameReq(BaseModel):
    path: str
    t: float = Field(ge=0, le=7 * 24 * 3600)


def frame_name(stem: str, t: float) -> str:
    """"Camping trip - 1m25.40s.png": where in the video it came from."""
    m, sec = divmod(t, 60)
    return f"{stem} - {int(m)}m{sec:05.2f}s.png"


@router.post("/frame")
def save_frame(body: FrameReq, user=Depends(FILES_USER)):
    """The video player's screenshot: that moment, full size, as a PNG next to the video (never replacing anything)."""
    share, full = files.resolve(user, body.path)
    if not os.path.isfile(full) or kind_of(full) != "video":
        raise HTTPException(415, "that isn't a video")
    folder = body.path.rsplit("/", 1)[0]
    files.resolve(user, folder, write=True)
    root = os.path.realpath(share["path"])
    fd = safepath.open_file(root, full)
    try:
        r = subprocess.run(_sandboxed(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{body.t:.3f}",
                                       "-fd", str(fd), "-i", "fd:", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]),
                           capture_output=True, timeout=120, preexec_fn=_limits, pass_fds=(fd,),
                           env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "the NAS took too long to find that moment")
    finally:
        os.close(fd)
    if r.returncode != 0 or not r.stdout:
        raise HTTPException(422, "couldn't take a picture there" + (": " + r.stderr.decode("utf-8", "replace").strip()[-160:] if r.stderr else ""))
    dfd = safepath.open_dir(root, os.path.dirname(full))
    tmp = safepath.tmp_name("shot")
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o664, dir_fd=dfd)
        with os.fdopen(f, "wb") as out:
            out.write(r.stdout)
        files._own_at(dfd, tmp, user)
        name = safepath.publish(dfd, tmp, dfd, frame_name(os.path.splitext(os.path.basename(full))[0], body.t))
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass
        raise
    finally:
        os.close(dfd)
    return {"name": name, "path": f"{folder}/{name}"}


@router.get("/media")
def media(path: str, user=Depends(FILES_USER)):
    """Properties of a video or music file: codecs, frame rate, size, length, bit rates, sound."""
    share, full = files.resolve(user, path)
    if not os.path.isfile(full) or kind_of(full) not in ("video", "audio"):
        raise HTTPException(415, "that isn't a video or music file")
    info = probe(os.path.realpath(share["path"]), full)
    if not info:
        raise HTTPException(422, "couldn't read it")
    return info


@router.get("/vtt/{tok}/{name}")
def stream_vtt(tok: str, name: str):
    """A video's .srt subtitles, as WebVTT for the browser's player."""
    exp, root, full = _streams.get(tok, (0, "", ""))
    if exp < time.time() or not full.endswith(".srt"):
        raise HTTPException(403, "this preview link has expired - open the file again")
    return Response(srt_to_vtt(root, full), media_type="text/vtt; charset=utf-8", headers={**SANDBOX, "Cache-Control": "no-store"})


def srt_to_vtt(root: str, full: str) -> str:
    from . import safepath
    from .capworker import parse_srt, to_vtt
    fd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise HTTPException(404, "not a file")
        data = os.read(fd, 20_000_000)
    finally:
        os.close(fd)
    return to_vtt(parse_srt(data.decode("utf-8", "replace")))


def new_stream(root: str, full: str) -> str:
    """A short-lived link for one checked file (also used by Photos)."""
    now = time.time()
    for k in [k for k, v in _streams.items() if v[0] < now]:
        del _streams[k]
    tok = secrets.token_urlsafe(24)
    _streams[tok] = (now + 6 * 3600, root, full)
    from urllib.parse import quote
    return f"/api/preview/s/{tok}/{quote(os.path.basename(full))}"


@router.get("/s/{tok}/{name}")
def stream(tok: str, name: str):
    exp, root, full = _streams.get(tok, (0, "", ""))
    if exp < time.time():
        raise HTTPException(403, "this preview link has expired - open the file again")
    mt = mimetypes.guess_type(full)[0] or "application/octet-stream"
    # (opened again on every request without following links: the name may be a link by now)
    if kind_of(full) == "pdf":
        # (shown by our own PDF viewer page, which fetches it - never rendered as a document itself)
        return files.file_response(root, full, media_type="application/pdf", headers={**SANDBOX, "Content-Disposition": "attachment"})
    return files.file_response(root, full, media_type=mt, headers={**SANDBOX, "Content-Disposition": "inline"})


# ---------- playing what the browser can't: converted on the NAS while it plays ----------
BROWSER_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav"}
BROWSER_V = {"h264", "vp8", "vp9", "av1"}
BROWSER_A = {"aac", "mp3", "opus", "vorbis", "flac", "pcm_s16le", "pcm_s24le", "pcm_u8"}
_tc: dict[str, subprocess.Popen] = {}           # stream token -> its running conversion
_tc_lock = threading.Lock()
TC_MAX = 3                                      # (conversions at once - each one keeps a CPU core or two busy)


def needs_transcode(ext: str, info: dict) -> bool:
    """Whether a browser can't play this file as it is (pure). info: from probe()."""
    if ext not in BROWSER_EXT:
        return True
    v, a = info.get("vcodec"), info.get("acodec")
    return bool((v and v not in BROWSER_V) or (a and a not in BROWSER_A))


def tc_command(fd: int, info: dict, start: float) -> list[str]:
    """ffmpeg: whatever it is -> fragmented MP4 (H.264 + AAC) on stdout, from `start` seconds (pure).
    The file comes as an open descriptor: the cyn-thumb account may not open it by its name (not even
    /dev/fd/N - that is opened again with the account's own permissions)."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-fd", str(fd), "-i", "fd:", "-map", "0:v:0?", "-map", "0:a:0?", "-sn", "-dn"]
    if info.get("vcodec") == "h264" and info.get("pix_fmt") in ("yuv420p", "yuvj420p", None):
        cmd += ["-c:v", "copy"]                 # (already H.264, only the container was the problem: no work)
    elif info.get("vcodec"):
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-g", "60",
                "-vf", "yadif=deint=interlaced,scale='min(1920,iw)':-2,format=yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2"] if info.get("acodec") else []
    return cmd + ["-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]


def _sandboxed(cmd: list[str]) -> list[str]:
    if DEV:
        return cmd
    return ["setpriv", "--reuid=cyn-thumb", "--regid=cyn-thumb", "--clear-groups", "--no-new-privs",
            "--inh-caps=-all", "--bounding-set=-all", "--"] + cmd


def _tc_limits():                               # (a conversion runs as long as the film: memory capped, no CPU limit)
    resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    os.nice(5)


_probes: dict[str, dict] = {}


def _rate(v) -> float | None:
    """ffprobe's "30000/1001" -> 29.97 (None when it doesn't say)."""
    try:
        a, _, b = str(v).partition("/")
        f = float(a) / float(b or 1)
        return round(f, 3) if 0 < f <= 1000 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def media_info(data: dict) -> dict:
    """What ffprobe said, boiled down: the first picture and sound tracks, length, size, container (pure; unit tested)."""
    info: dict = {"audio_tracks": 0, "subtitle_tracks": 0}
    for s in data.get("streams", []):
        kind = s.get("codec_type")
        if kind == "video" and "vcodec" not in info and not s.get("disposition", {}).get("attached_pic"):
            info.update(vcodec=s.get("codec_name"), vprofile=s.get("profile"), pix_fmt=s.get("pix_fmt"),
                        fps=_rate(s.get("avg_frame_rate") or s.get("r_frame_rate")), width=s.get("width"), height=s.get("height"),
                        field_order=s.get("field_order"), vbitrate=_int(s.get("bit_rate")),
                        aspect=s.get("display_aspect_ratio") if s.get("display_aspect_ratio") not in (None, "0:1", "N/A") else None)
        elif kind == "audio":
            info["audio_tracks"] += 1
            if "acodec" not in info:
                info.update(acodec=s.get("codec_name"), channels=s.get("channels"), layout=s.get("channel_layout"),
                            sample_rate=_int(s.get("sample_rate")), abitrate=_int(s.get("bit_rate")))
        elif kind == "subtitle":
            info["subtitle_tracks"] += 1
    fmt = data.get("format", {})
    try:
        info["duration"] = round(float(fmt.get("duration")), 2)
    except (TypeError, ValueError):
        info["duration"] = None
    info.update(container=fmt.get("format_long_name") or fmt.get("format_name"), bitrate=_int(fmt.get("bit_rate")))
    return info


def probe(root: str, full: str) -> dict:
    """Codecs and length of a video or audio file (ffprobe, as the cyn-thumb account)."""
    try:
        st = os.stat(full)
    except OSError:
        return {}
    key = f"{full}|{st.st_mtime_ns}|{st.st_size}"
    if key in _probes:
        return _probes[key]
    fd = safepath.open_file(root, full)
    try:
        r = subprocess.run(_sandboxed(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                                       "-fd", str(fd), "fd:"]), capture_output=True, text=True, timeout=20,
                           preexec_fn=_limits, pass_fds=(fd,), env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        data = json.loads(r.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError):
        data = {}
    finally:
        os.close(fd)
    info = media_info(data)
    if len(_probes) > 500:
        _probes.clear()
    _probes[key] = info
    return info


def _stop(p: subprocess.Popen | None) -> None:
    if p and p.poll() is None:
        p.kill()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


@router.get("/tc/{tok}/{name}")
def transcode(tok: str, name: str, t: float = 0):
    """Play a video the browser can't: converted to MP4 while it plays. Seeking asks again with ?t=.
    The conversion stops when the player goes away or asks for another position."""
    from fastapi.responses import StreamingResponse
    exp, root, full = _streams.get(tok, (0, "", ""))
    if exp < time.time() or kind_of(full) not in ("video", "audio"):
        raise HTTPException(403, "this preview link has expired - open the file again")
    info = probe(root, full)
    fd = safepath.open_file(root, full)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HTTPException(404, "not a file")
    with _tc_lock:
        _stop(_tc.pop(tok, None))               # (a new position: the old conversion isn't needed any more)
        while len([p for p in _tc.values() if p.poll() is None]) >= TC_MAX:
            _stop(_tc.pop(next(iter(_tc))))     # (too many at once: the oldest one stops)
        try:
            p = subprocess.Popen(_sandboxed(tc_command(fd, info, max(0.0, t))), stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, preexec_fn=_tc_limits, pass_fds=(fd,),
                                 env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        finally:
            os.close(fd)
        _tc[tok] = p

    def body():
        try:
            while True:
                chunk = p.stdout.read(256 << 10)
                if not chunk:
                    break
                yield chunk
        finally:
            _stop(p)
            with _tc_lock:
                if _tc.get(tok) is p:
                    del _tc[tok]
    return StreamingResponse(body(), media_type="video/mp4" if kind_of(full) == "video" else "audio/mp4",
                             headers={**SANDBOX, "Cache-Control": "no-store"})


@router.get("/text")
def text(path: str, user=Depends(FILES_USER)):
    share, full = files.resolve(user, path)
    if not os.path.isfile(full):
        raise HTTPException(404, "not a file")
    limit = 1 << 20
    with os.fdopen(safepath.open_file(share["path"], full), "rb") as f:
        raw = f.read(limit + 1)
    if b"\x00" in raw[:8192]:
        raise HTTPException(415, "this looks like a binary file")
    try:
        body = raw[:limit].decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError:
        body, enc = raw[:limit].decode("latin-1"), "latin-1"
    return {"text": body, "truncated": len(raw) > limit, "encoding": enc,
            "writable": files.access(user, share) == "rw" if share.get("name") != "home" else True,
            "mtime": int(os.path.getmtime(full))}


# ---------- email messages (.eml) ----------
# Read by emlworker.py in its own process - unprivileged, with CPU / memory limits - since the message comes from
# anyone. The page shows the (allowlist-sanitized) HTML in a sandboxed frame: no scripts, no same-origin, remote
# pictures blocked by its CSP until asked; links open with noopener.

def _eml_limits():
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def _eml_run(user, path: str, *args: str) -> bytes:
    import stat as _stat
    share, full = files.resolve(user, path)
    if not os.path.isfile(full):
        raise HTTPException(404, "not a file")
    fd = safepath.open_file(share["path"], full, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise HTTPException(415, "not a file")
        os.set_blocking(fd, True)
        backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [sys.executable, "-m", "cairnstone.emlworker", args[0], str(fd), *args[1:]]
        if not DEV:
            cmd = ["setpriv", "--reuid=cyn-thumb", "--regid=cyn-thumb", "--clear-groups", "--no-new-privs",
                   "--inh-caps=-all", "--bounding-set=-all", "--"] + cmd
        if not _sem.acquire(timeout=20):
            raise HTTPException(503, "busy - try again", headers={"Retry-After": "5"})
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=40, cwd=backend, preexec_fn=_eml_limits, pass_fds=(fd,),
                               env={"PATH": "/usr/bin:/bin", "PYTHONPATH": backend, "HOME": "/nonexistent"})
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "reading this message took too long - download it instead")
        finally:
            _sem.release()
    finally:
        os.close(fd)
    if r.returncode == 3:
        raise HTTPException(413, "this message is too large to show here - download it")
    if r.returncode == 4:
        raise HTTPException(404, "no such attachment")
    if r.returncode != 0:
        raise HTTPException(422, "this message can't be read - download it instead")
    return r.stdout


@router.get("/eml")
def eml(path: str, user=Depends(FILES_USER)):
    return json.loads(_eml_run(user, path, "info"))


@router.get("/eml-part")
def eml_part(path: str, index: int, user=Depends(FILES_USER)):
    if not 0 <= index < 10000:
        raise HTTPException(404, "no such attachment")
    out = _eml_run(user, path, "part", str(index))
    head, _, data = out.partition(b"\n")
    name = json.loads(head).get("name", "")
    safe = "".join(ch for ch in name if ch.isprintable() and ch not in '"\\/')[:200] or "attachment"
    from urllib.parse import quote
    return Response(data, media_type="application/octet-stream",
                    headers={**SANDBOX, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe)}"})
