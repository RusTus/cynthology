"""File previews (File Station and sharing links): thumbnails, media streaming, text viewing.

Thumbnails are made by thumbworker.py as the unprivileged cyn-thumb account (never as root),
with CPU, memory and time limits; it only gets the file descriptor opened here after the
access check. Results are cached in <state>/thumbs (keyed by file, size and modification
time; oldest removed beyond 1 GB).

Streaming: the browser's <video>/<audio>/PDF viewer can't send our Authorization header and
makes many range requests, so it gets a short-lived link for exactly one file.
"""
import hashlib
import mimetypes
import os
import resource
import secrets
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import files, safepath
from .auth import current_user
from .privileges import require_app
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/preview", tags=["preview"])
FILES_USER = require_app("files")       # (Control Panel > Application Privileges)
CACHE = os.path.join(STATE_DIR, "thumbs")
CACHE_MAX = 4 << 30          # (Photos fills it ahead of time: ~10 KB per picture)
SIZES = (256, 1600)
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".3gp", ".ts", ".mts", ".m2ts"}
AUDIO = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav"}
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
        cmd = [sys.executable, "-m", "cynthology.thumbworker", kind, str(size), str(fd)]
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
    """A link the browser's player can use directly (6 hours, this one file, many range requests)."""
    share, full = files.resolve(user, body.path)
    if not os.path.isfile(full) or kind_of(full) not in ("video", "audio", "pdf", "image"):
        raise HTTPException(415, "this file can't be played in the browser")
    return {"url": new_stream(os.path.realpath(share["path"]), full)}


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
# Read with Python's own email parser - nothing to install. The page shows the HTML in a sandboxed frame
# (no scripts, no same-origin) with a CSP that blocks remote images until asked (tracking pixels); pictures sent
# inside the message (cid:) are put in as data: URLs here.
EML_LIMIT = 60 << 20


def _eml(user, path: str):
    import email
    from email import policy
    share, full = files.resolve(user, path)
    if not os.path.isfile(full):
        raise HTTPException(404, "not a file")
    fd = safepath.open_file(share["path"], full, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        import stat as _stat
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise HTTPException(415, "not a file")
        raw = f.read(EML_LIMIT + 1)
    if len(raw) > EML_LIMIT:
        raise HTTPException(413, "this message is too large to show here - download it")
    return email.message_from_bytes(raw, policy=policy.default)


def _parts(msg):
    """-> (text, html, attachments [(part, name)], inline {cid: part})"""
    text = html = None
    atts, inline = [], {}
    def leaves(m):                                     # (a forwarded message is one attachment, not opened up)
        if m.get_content_type() == "message/rfc822" and m is not msg:
            yield m
        elif m.is_multipart():
            for sub in m.iter_parts():
                yield from leaves(sub)
        else:
            yield m
    for part in leaves(msg):
        ctype = part.get_content_type()
        disp = part.get_content_disposition()
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if ctype == "text/plain" and disp != "attachment" and text is None:
            text = _content(part)
        elif ctype == "text/html" and disp != "attachment" and html is None:
            html = _content(part)
        else:
            if cid and ctype.startswith("image/") and disp != "attachment":
                inline[cid] = part
            ext = "eml" if ctype == "message/rfc822" else (mimetypes.guess_extension(ctype) or ".bin").lstrip(".")
            name = part.get_filename() or (f"{(part.get_content().get('Subject') or 'message')[:80]}.eml" if ctype == "message/rfc822"
                                           else f"{cid or 'part'}.{ext}")
            atts.append((part, name))
    return text, html, atts, inline


def _content(part) -> str:
    try:
        c = part.get_content()
        return c if isinstance(c, str) else c.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - (unknown charset etc.)
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


@router.get("/eml")
def eml(path: str, user=Depends(FILES_USER)):
    import base64
    import re as _re
    msg = _eml(user, path)
    text, html, atts, inline = _parts(msg)
    if html:
        budget = [10 << 20]

        def cid(m):
            p = inline.get(m.group(2))
            data = p.get_payload(decode=True) if p is not None else None
            if not data or len(data) > budget[0]:
                return m.group(0)
            budget[0] -= len(data)
            return f'{m.group(1)}data:{p.get_content_type()};base64,{base64.b64encode(data).decode()}'
        html = _re.sub(r'''(src\s*=\s*["']?)cid:([^"'\s>]+)''', cid, html[:5 << 20], flags=_re.I)
        # (no <meta> - e.g. a refresh that would load a web page in the frame - and no <base> of its own)
        html = _re.sub(r"<\s*(meta|base)\b[^>]*>", "", html, flags=_re.I)
    h = lambda k: str(msg.get(k, "") or "")[:2000]  # noqa: E731
    return {"subject": h("Subject"), "from": h("From"), "to": h("To"), "cc": h("Cc"), "date": h("Date"),
            "text": (text or "")[:2 << 20], "html": html or "",
            "attachments": [{"index": i, "name": n[:300], "type": p.get_content_type(),
                             "size": len(p.get_payload(decode=True) or (p.get_content().as_bytes() if p.get_content_type() == "message/rfc822" else b"")), "inline": bool((p.get("Content-ID") or "").strip())
                             and p.get_content_disposition() != "attachment"} for i, (p, n) in enumerate(atts)]}


@router.get("/eml-part")
def eml_part(path: str, index: int, user=Depends(FILES_USER)):
    msg = _eml(user, path)
    atts = _parts(msg)[2]
    if not 0 <= index < len(atts):
        raise HTTPException(404, "no such attachment")
    p, name = atts[index]
    data = p.get_payload(decode=True)
    if data is None:                                   # (a message attached as message/rfc822)
        data = p.get_content().as_bytes() if p.get_content_type() == "message/rfc822" else b""
    safe = "".join(ch for ch in name if ch.isprintable() and ch not in '"\\/')[:200] or "attachment"
    from urllib.parse import quote
    return Response(data, media_type="application/octet-stream",
                    headers={**SANDBOX, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe)}"})
