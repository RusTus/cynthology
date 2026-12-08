"""Surveillance: record IP cameras (RTSP) into a shared folder, live pictures, retention by days and size.

Each camera is recorded by ffmpeg in its own systemd service (cyn-cam@<id>, account cyn-surveillance,
hardened): the stream is copied as it comes (no re-encoding: little CPU) into 5-minute MP4 files
    <surveillance share>/<camera>/<YYYY-MM-DD>/<HH-MM-SS>.mp4
which play in the browser (H.264) and are ordinary files in File Station. A second output writes a
small JPEG once a second for the live view (/run/cyn-surveillance/<id>/live.jpg).
Camera addresses (with their passwords) are kept in files only the recorder account and root can read.
Retention (cairnstone-surveillance.timer, every 15 minutes): older than N days goes, and the oldest
go while a camera uses more than its size limit.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .auth import require_admin
from .camargs import ffmpeg_args  # noqa: F401  (the recorder's command)
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/surveillance", tags=["surveillance"])
SVC = "cyn-surveillance"
DIR = os.path.join(STATE_DIR, "surveillance")
CFG = os.path.join(DIR, "cameras.json")
CAMDIR = "/var/lib/cyn-surveillance/cams"            # <id>.json for the recorder (svc-readable only)
LIVE = "/run/cyn-surveillance"
SHARE = "surveillance"
ID_RE = re.compile(r"[a-z0-9]{8}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}")


def _load() -> dict:
    try:
        return json.load(open(CFG))
    except (OSError, ValueError):
        return {"cameras": {}}


def _save(d: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    fd = os.open(CFG + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(CFG + ".new", CFG)


def share_path() -> str | None:
    from . import shares
    s = next((x for x in shares.load() if x["name"] == SHARE), None)
    return s["path"] if s else None


def _unit(cid: str) -> str:
    return f"cyn-cam@{cid}"


def _active(cid: str) -> bool:
    return DEV or subprocess.run(["systemctl", "is-active", "--quiet", _unit(cid)]).returncode == 0


def masked(url: str) -> str:
    """rtsp://user:pass@host/path -> rtsp://user:•••@host/path (pure)."""
    p = urllib.parse.urlsplit(url)
    if p.password:
        netloc = f"{p.username}:•••@{p.hostname}" + (f":{p.port}" if p.port else "")
        return urllib.parse.urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))
    return url


# ---------- setup ----------

def _ensure_ready(pool_id: int | None = None) -> str:
    """The recorder account and the 'surveillance' shared folder (administrators only)."""
    from . import shares
    path = share_path()
    if not path:
        from .storage import load_pools
        pools = load_pools()
        pool = next((p for p in pools if p["id"] == pool_id), pools[0] if pools else None)
        if not pool:
            raise HTTPException(400, "create a storage pool first")
        shares.create_share(shares.Share(name=SHARE, pool_id=pool["id"], description="Camera recordings (Surveillance)", recycle_bin=False,
                                         read_users=[], write_users=["@cairnstone-admin"]), None)
        path = share_path()
    if not DEV:
        if subprocess.run(["id", SVC], capture_output=True).returncode != 0:
            run(["useradd", "-r", "-s", "/usr/sbin/nologin", "-d", "/var/lib/cyn-surveillance", SVC])
        os.makedirs(CAMDIR, exist_ok=True)
        run(["chown", "-R", f"{SVC}:{SVC}", "/var/lib/cyn-surveillance"])
        os.chmod("/var/lib/cyn-surveillance", 0o700)
        from . import shares as sh
        rec = next(x for x in sh.load() if x["name"] == SHARE)
        sh.apply_acls(path, {}, rec)                   # (administrators only - also over SFTP/rsync)
        run(["setfacl", "-m", f"u:{SVC}:rwx,d:u:{SVC}:rwx", path], check=False)
    return path


class Camera(BaseModel):
    name: str
    url: str = Field(max_length=1000)      # rtsp://user:password@192.168.1.20:554/stream1
    enabled: bool = True
    keep_days: int = Field(14, ge=1, le=3650)
    max_gb: int = Field(0, ge=0, le=100000)  # 0 = no size limit


def _write_cam(cid: str, cam: dict, folder: str) -> None:
    if DEV:
        return
    p = os.path.join(CAMDIR, f"{cid}.json")
    fd = os.open(p + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"url": cam["url"], "out": folder, "live": os.path.join(LIVE, cid)}, f)
    os.replace(p + ".new", p)
    run(["chown", f"{SVC}:{SVC}", p])


def _apply(cid: str, cam: dict) -> None:
    if DEV:
        return
    if cam["enabled"]:
        run(["systemctl", "enable", _unit(cid)], check=False)
        run(["systemctl", "restart", _unit(cid)])
    else:
        run(["systemctl", "disable", "--now", _unit(cid)], check=False)


def _check(body: Camera) -> None:
    if not NAME_RE.fullmatch(body.name):
        raise HTTPException(400, "camera name: letters, digits, spaces, - and _")
    p = urllib.parse.urlsplit(body.url)
    if p.scheme not in ("rtsp", "rtsps", "http", "https") or not p.hostname or any(c in body.url for c in "\r\n "):
        raise HTTPException(400, "the camera's stream address: rtsp://user:password@address:554/path (see the camera's manual)")


@router.get("")
def status(_=Depends(require_admin)):
    cams = []
    for cid, c in _load()["cameras"].items():
        folder = c["folder"]
        newest, size = 0, 0
        if not DEV and os.path.isdir(folder):
            for root, _d, fs in os.walk(folder):
                for f in fs:
                    try:
                        st = os.lstat(os.path.join(root, f))
                    except OSError:
                        continue
                    size += st.st_size
                    newest = max(newest, int(st.st_mtime))
        cams.append({"id": cid, "name": c["name"], "url": masked(c["url"]), "enabled": c["enabled"], "keep_days": c["keep_days"],
                     "max_gb": c["max_gb"], "running": _active(cid) if c["enabled"] else False, "size": size, "last": newest,
                     "recording": bool(newest and time.time() - newest < 120)})
    return {"share": SHARE if share_path() else None, "cameras": sorted(cams, key=lambda x: x["name"].lower())}


@router.post("/cameras")
def add_camera(body: Camera, _=Depends(require_admin)):
    _check(body)
    path = _ensure_ready()
    d = _load()
    if any(c["name"].lower() == body.name.lower() for c in d["cameras"].values()):
        raise HTTPException(409, "a camera with this name exists")
    cid = secrets.token_hex(4)
    cam = {**body.model_dump(), "folder": os.path.join(path, body.name)}
    d["cameras"][cid] = cam
    _save(d)
    _write_cam(cid, cam, cam["folder"])
    _apply(cid, cam)
    return {"ok": True, "id": cid}


class Edit(BaseModel):
    url: str | None = None
    enabled: bool | None = None
    keep_days: int | None = Field(None, ge=1, le=3650)
    max_gb: int | None = Field(None, ge=0, le=100000)


@router.put("/cameras/{cid}")
def edit_camera(cid: str, body: Edit, _=Depends(require_admin)):
    d = _load()
    cam = d["cameras"].get(cid)
    if not cam:
        raise HTTPException(404, "no such camera")
    if body.url is not None and body.url != masked(cam["url"]):     # (the masked address back = unchanged)
        _check(Camera(name=cam["name"], url=body.url))
        cam["url"] = body.url
    for k in ("enabled", "keep_days", "max_gb"):
        if getattr(body, k) is not None:
            cam[k] = getattr(body, k)
    _save(d)
    _write_cam(cid, cam, cam["folder"])
    _apply(cid, cam)
    return {"ok": True}


@router.delete("/cameras/{cid}")
def delete_camera(cid: str, delete_recordings: bool = False, _=Depends(require_admin)):
    d = _load()
    cam = d["cameras"].pop(cid, None)
    if not cam:
        raise HTTPException(404, "no such camera")
    if not DEV:
        run(["systemctl", "disable", "--now", _unit(cid)], check=False)
        try:
            os.remove(os.path.join(CAMDIR, f"{cid}.json"))
        except OSError:
            pass
        if delete_recordings and cam["folder"].startswith((share_path() or "/nonexistent") + "/"):
            shutil.rmtree(cam["folder"], ignore_errors=True)
    _save(d)
    return {"ok": True}


@router.post("/test")
def test_camera(body: Camera, _=Depends(require_admin)):
    """Try the address: what the camera sends (codec, size) and a picture."""
    _check(body)
    if DEV:
        return {"ok": True, "codec": "h264", "width": 1920, "height": 1080}
    args = ["ffprobe", "-v", "error", *(["-rtsp_transport", "tcp"] if body.url.startswith("rtsp") else []), "-timeout", "8000000",
            "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height", "-of", "json", body.url]
    # (as the recorder's account, without access to anything: the address is the user's input)
    r = subprocess.run(["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", "--", *args], capture_output=True, text=True, timeout=30)
    try:
        st = json.loads(r.stdout)["streams"][0]
    except (ValueError, KeyError, IndexError):
        raise HTTPException(400, "no video from this address: " + (r.stderr.strip().splitlines() or ["check address, user and password"])[-1][:200])
    note = "" if st.get("codec_name") == "h264" else "Recordings in this format (e.g. H.265) only play in some browsers (Safari, Edge); set the camera to H.264 for all."
    return {"ok": True, "codec": st.get("codec_name"), "width": st.get("width"), "height": st.get("height"), "note": note}


def read_live(cid: str) -> bytes | None:
    """The camera's newest live picture (written once a second by its recorder), or None."""
    if not ID_RE.fullmatch(cid):
        return None
    p = os.path.join(LIVE, cid, "live.jpg")
    try:                     # (the folder belongs to the recorder account: never follow a link it put there)
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            import stat as st_
            if not st_.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise OSError("not a file")
            return f.read(5 << 20)
    except OSError:
        return None


def wall_cameras(only: list[str]) -> list[dict]:
    """Recording cameras for the wall display (id and name; only the chosen ones, or all when none chosen)."""
    return sorted(({"id": cid, "name": c["name"]} for cid, c in _load()["cameras"].items()
                   if c.get("enabled") and (not only or cid in only)), key=lambda x: x["name"].lower())


@router.get("/cameras/{cid}/live.jpg")
def live(cid: str, _=Depends(require_admin)):
    if not ID_RE.fullmatch(cid):
        raise HTTPException(400, "bad camera")
    data = read_live(cid)
    if data is None:
        raise HTTPException(404, "no picture (yet)")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/cameras/{cid}/recordings")
def recordings(cid: str, day: str = "", _=Depends(require_admin)):
    """Days with recordings, or the recordings of one day (as File Station paths, for the player)."""
    cam = _load()["cameras"].get(cid)
    if not cam:
        raise HTTPException(404, "no such camera")
    folder = cam["folder"]
    if not os.path.isdir(folder):
        return []
    if not day:
        return sorted((d for d in os.listdir(folder) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)
                       and any(f.endswith(".mp4") for f in os.listdir(os.path.join(folder, d)))), reverse=True)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(400, "bad day")
    dd = os.path.join(folder, day)
    out = []
    for f in sorted(os.listdir(dd)) if os.path.isdir(dd) else []:
        if f.endswith(".mp4"):
            try:
                st = os.lstat(os.path.join(dd, f))
            except OSError:
                continue
            out.append({"time": f[:-4].replace("-", ":"), "size": st.st_size, "path": f"{SHARE}/{cam['name']}/{day}/{f}"})
    return out


# ---------- retention ----------

def enforce() -> None:
    """Every 15 minutes: delete what's older than keep_days, then the oldest while over max_gb. The camera folders
    are walked relative to opened folders without following links (os.fwalk + dir_fd): a folder swapped for a
    link is never entered, so nothing outside them can be deleted."""
    import stat as st_
    from . import safepath
    from .camargs import day_folders
    now = time.time()
    for cid, c in _load()["cameras"].items():
        folder = c["folder"]
        try:      # (the camera folder is <share>/<name>: opened from the share without following links)
            top = safepath.open_dir(os.path.dirname(folder), folder)
        except (HTTPException, OSError):
            continue
        try:
            for d in day_folders(folder):            # (ready before midnight, for the recorder)
                try:
                    os.close(safepath.makedirs_at(top, os.path.basename(d)))
                except (HTTPException, OSError):
                    pass
            files = []
            for dirpath, dirs, fs, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
                for f in fs:
                    try:
                        st = os.stat(f, dir_fd=dfd, follow_symlinks=False)
                        if not st_.S_ISREG(st.st_mode):
                            continue
                        if st.st_mtime < now - c["keep_days"] * 86400:
                            os.unlink(f, dir_fd=dfd)
                        else:
                            files.append((st.st_mtime, st.st_size, os.path.normpath(os.path.join(dirpath, f))))
                    except OSError:
                        pass
            if c.get("max_gb"):
                limit, total = c["max_gb"] << 30, sum(sz for _, sz, _ in files)
                drop = set()
                for _, sz, rel in sorted(files):
                    if total <= limit:
                        break
                    drop.add(rel)
                    total -= sz
                if drop:      # (a second walk deletes them, again relative to opened folders)
                    for dirpath, _d, fs, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
                        for f in fs:
                            if os.path.normpath(os.path.join(dirpath, f)) in drop:
                                try:
                                    os.unlink(f, dir_fd=dfd)
                                except OSError:
                                    pass
            keep = {os.path.basename(d) for d in day_folders(folder)}
            for d in os.listdir(top):
                if d not in keep:
                    try:
                        os.rmdir(d, dir_fd=top)          # (only empty folders: fails otherwise)
                    except OSError:
                        pass
        finally:
            os.close(top)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["enforce"]:
        enforce()
