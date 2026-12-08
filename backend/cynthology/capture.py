"""Tape Capture: digitize VHS tapes (or a camcorder, a DVD player - anything with yellow/red/white plugs) through a
USB video capture stick plugged into the NAS, straight into a shared folder - so a tape shows up in Jellyfin.

The page lists the capture sticks (V4L2 video devices that capture; the stick's own sound card is found through
the USB device they share), shows a live picture and whether sound is coming in, and records. The recorder
(capworker.py) runs as its own systemd unit and account (cyn-capture), allowed only into the chosen folder:
de-interlaced H.264 + AAC, stopping by itself at the end of the tape, the blank end cut off, optionally split at
blank gaps. Only one recording at a time (one stick, one tape).

Nothing is probed until the page is opened (the sticks are looked at when it asks), and the preview only runs
while the page is open and asking for it.
"""
import fcntl
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, run

router = APIRouter(prefix="/api/capture", tags=["capture"])
ACCOUNT = "cyn-capture"
HOME = "/var/lib/cyn-capture" if not DEV else os.path.abspath("./.cyn-state/capture")
UNIT, PREVIEW_UNIT = "cyn-capture", "cyn-capture-preview"
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capworker.py")
_lock = threading.Lock()
_dev: dict = {"state": "idle", "since": 0.0, "job": None}
_told: dict = {"finished": 0.0}

# ---------- finding the capture sticks ----------

VIDIOC_QUERYCAP = 0x80685600            # _IOR('V', 0, struct v4l2_capability), 104 bytes
CAP_VIDEO_CAPTURE, CAP_DEVICE_CAPS = 0x00000001, 0x80000000


def parse_cap(buf: bytes) -> dict:
    """struct v4l2_capability -> {driver, card, bus, capture}."""
    driver, card, bus, _version, caps, dcaps = struct.unpack("=16s32s32sIII", buf[:92])
    eff = dcaps if caps & CAP_DEVICE_CAPS else caps
    txt = lambda b: b.split(b"\0", 1)[0].decode("utf-8", "replace").strip()  # noqa: E731
    return {"driver": txt(driver), "card": txt(card), "bus": txt(bus), "capture": bool(eff & CAP_VIDEO_CAPTURE)}


def _querycap(dev: str) -> dict | None:
    try:
        fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        buf = bytearray(104)
        fcntl.ioctl(fd, VIDIOC_QUERYCAP, buf)
        return parse_cap(bytes(buf))
    except OSError:
        return None
    finally:
        os.close(fd)


def _usb_device(path: str) -> str | None:
    """The USB device (not the interface) a sysfs device belongs to."""
    p = os.path.realpath(path)
    while p not in ("/", "/sys"):
        if os.path.exists(os.path.join(p, "idVendor")):
            return p
        p = os.path.dirname(p)
    return None


def audio_for(video_sys: str, sound_root: str = "/sys/class/sound") -> str | None:
    """The ALSA capture device of the same USB stick (hw:CARD=<id>,DEV=0), or None."""
    usb = _usb_device(os.path.join(video_sys, "device"))
    if not usb or not os.path.isdir(sound_root):
        return None
    for n in sorted(os.listdir(sound_root)):
        if not re.fullmatch(r"card\d+", n):
            continue
        if _usb_device(os.path.join(sound_root, n, "device")) == usb:
            try:
                cid = open(os.path.join(sound_root, n, "id")).read().strip()
            except OSError:
                cid = n[4:]
            if re.fullmatch(r"[A-Za-z0-9_]{1,32}", cid):
                return f"hw:CARD={cid},DEV=0"
    return None


def devices() -> list[dict]:
    if DEV:
        return [{"device": "/dev/video0", "name": "USB2.0 Video Capture (MacroSilicon MS2106)", "driver": "uvcvideo",
                 "audio": "hw:CARD=MS2106,DEV=0", "usb": True}]
    out = []
    base = "/sys/class/video4linux"
    for n in sorted(os.listdir(base) if os.path.isdir(base) else [], key=lambda x: int(re.sub(r"\D", "", x) or 0)):
        if not re.fullmatch(r"video\d+", n):
            continue
        cap = _querycap(f"/dev/{n}")
        if not cap or not cap["capture"]:
            continue
        sysd = os.path.join(base, n)
        usb = _usb_device(os.path.join(sysd, "device"))
        if any(d["usb_path"] == usb for d in out if usb):
            continue                                   # (one stick, several nodes: keep the first)
        out.append({"device": f"/dev/{n}", "name": cap["card"] or n, "driver": cap["driver"],
                    "audio": audio_for(sysd), "usb": bool(usb), "usb_path": usb})
    for d in out:
        d.pop("usb_path", None)
    return out


# ---------- the recorder's unit ----------

def _ensure_account() -> None:
    if DEV:
        os.makedirs(HOME, exist_ok=True)
        return
    if subprocess.run(["id", ACCOUNT], capture_output=True).returncode != 0:
        run(["useradd", "-r", "-M", "-d", HOME, "-s", "/usr/sbin/nologin", "-G", "video,audio", ACCOUNT])
    os.makedirs(HOME, exist_ok=True)
    run(["chown", f"{ACCOUNT}:{ACCOUNT}", HOME])
    os.chmod(HOME, 0o750)


def _active(unit: str) -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


def unit_props(rw: list[str]) -> list[str]:
    """The recorder's confinement (pure; unit tested): its own account, only its folder writable."""
    p = [f"User={ACCOUNT}", f"Group={ACCOUNT}", "SupplementaryGroups=video audio", "UMask=0002",
         "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes",
         "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes", "RestrictSUIDSGID=yes",
         "CapabilityBoundingSet=", "DevicePolicy=closed", "DeviceAllow=char-video4linux rw", "DeviceAllow=char-alsa rw",
         "Nice=5", f"ReadWritePaths={' '.join(rw)}"]
    out = []
    for x in p:
        out += ["-p", x]
    return out


def _start(unit: str, mode: str, job: dict, rw: list[str]) -> None:
    path = os.path.join(HOME, "job.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(job, f)
    os.replace(tmp, path)
    if DEV:
        return
    run(["chown", f"{ACCOUNT}:{ACCOUNT}", path])
    run(["systemctl", "reset-failed", unit], check=False)
    run(["systemd-run", f"--unit={unit}", "--collect", "--description", f"Cynthology: Tape Capture ({mode})",
         *unit_props(rw), "/usr/bin/python3", "-I", WORKER, mode, path])


def _stop(unit: str, signal_name: str = "INT") -> None:
    if not DEV:
        run(["systemctl", "kill", f"--signal={signal_name}", unit], check=False)


def status() -> dict:
    if DEV:
        return _dev_status()
    try:
        st = json.load(open(os.path.join(HOME, "status.json")))
    except (OSError, ValueError):
        st = {"state": "idle"}
    if st.get("state") in ("recording", "finishing") and not _active(UNIT):
        st["state"] = "failed"
        st["error"] = st.get("error") or "the recorder stopped unexpectedly"
    if st.get("state") == "preview" and not _active(PREVIEW_UNIT):
        st["state"] = "idle"
    return st


def history(limit: int = 10) -> list[dict]:
    if DEV:
        return [{"title": "Christmas 1994", "started": time.time() - 86400, "finished": time.time() - 80000, "seconds": 6420,
                 "files": ["Christmas 1994.mp4"], "size": 2_900_000_000, "why": "end of tape", "error": "", "folder": "video / Home Videos"}]
    out = []
    try:
        with open(os.path.join(HOME, "history.jsonl")) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out[-limit:][::-1]


# ---------- where recordings go ----------

def clean_title(t: str) -> str:
    t = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", t or "").strip(" .")
    t = re.sub(r"\s+", " ", t)[:120]
    if not t:
        raise HTTPException(400, "give the tape a title")
    return t


def clean_folder(f: str) -> str:
    parts = [p.strip() for p in (f or "").replace("\\", "/").split("/") if p.strip()]
    if any(p in (".", "..") or p.startswith(".") or re.search(r"[\x00-\x1f:*?\"<>|]", p) for p in parts) or len(parts) > 4:
        raise HTTPException(400, "that folder name isn't allowed")
    return "/".join(parts)


def _folder(share: str, sub: str) -> str:
    """Make (safely, without following links) the folder in the share; let the recorder's account write there."""
    from . import safepath
    from . import shares as shares_mod
    s = next((x for x in shares_mod.load() if x["name"] == share), None)
    if not s:
        raise HTTPException(400, "no such shared folder")
    if DEV:
        return os.path.join(s.get("path", f"/volume1/{share}"), sub)
    if not os.path.isdir(s["path"]):
        raise HTTPException(400, "that shared folder isn't available (locked or its volume is missing)")
    root = os.path.realpath(s["path"])
    rfd = os.open(root, safepath.DIR_FLAGS)
    try:
        fd = safepath.makedirs_at(rfd, sub) if sub else os.dup(rfd)
    finally:
        os.close(rfd)
    try:
        real = os.readlink(safepath.proc_path(fd))
        if real != root and not real.startswith(root + "/"):
            raise HTTPException(400, "that folder isn't inside the shared folder")
        run(["setfacl", "-m", f"u:{ACCOUNT}:rwx,d:u:{ACCOUNT}:rwx", safepath.proc_path(fd)])
    finally:
        os.close(fd)
    return real


# ---------- API ----------

class Source(BaseModel):
    device: str = Field(..., max_length=40)
    standard: str = Field("NTSC", pattern=r"^(NTSC|PAL|SECAM|)$")
    channel: int | None = Field(None, ge=0, le=7)          # input on the stick: 0 composite, 1 S-video (most sticks)
    deinterlace: bool = True
    trim_edges: bool = True


class RecordBody(Source):
    title: str = Field(..., max_length=200)
    share: str = Field(..., max_length=100)
    folder: str = Field("Home Videos", max_length=200)
    quality: str = Field("good", pattern=r"^(good|best|small)$")
    auto_stop: bool = True
    split: bool = False
    max_hours: float = Field(6, ge=0.25, le=10)


def _job(src: Source, devs: list[dict]) -> dict:
    d = next((x for x in devs if x["device"] == src.device), None)
    if not d:
        raise HTTPException(400, "that capture device isn't plugged in")
    return {"device": d["device"], "audio": d["audio"], "standard": src.standard or None, "channel": src.channel,
            "deinterlace": src.deinterlace, "trim_edges": src.trim_edges, "preview": os.path.join(HOME, "preview.jpg")}


@router.get("")
def get_capture(_=Depends(require_admin)):
    from . import shares as shares_mod
    st = status()
    if st.get("state") == "done" and st.get("finished", 0) > _told["finished"]:
        _told["finished"] = st["finished"]
        threading.Thread(target=_tell_jellyfin, daemon=True).start()
    vshares = [s["name"] for s in shares_mod.load() if not s.get("encrypted") or s.get("unlocked", True)]
    return {"devices": devices(), "status": st, "history": history(), "shares": vshares,
            "default_share": next((n for n in ("video", "Video", "videos", "media") if n in vshares), vshares[0] if vshares else ""),
            "ffmpeg": DEV or bool(shutil.which("ffmpeg"))}


def _tell_jellyfin() -> None:
    """A finished tape: ask Jellyfin to look for new files (if it's set up; otherwise it finds them by itself later)."""
    try:
        from . import livetv
        livetv._jf(livetv.load(), "/Library/Refresh", {})
    except Exception:  # noqa: BLE001
        pass


@router.post("/preview")
def post_preview(body: Source, _=Depends(require_admin)):
    """Start (or keep going) the live picture: about 40 seconds each time; the page asks again while it's open."""
    with _lock:
        st = status()
        if st.get("state") in ("recording", "finishing"):
            return {"ok": True, "recording": True}
        if DEV:
            _dev.update(state="preview", since=time.time())
            return {"ok": True}
        if _active(PREVIEW_UNIT):
            return {"ok": True}
        _ensure_account()
        _start(PREVIEW_UNIT, "preview", _job(body, devices()), [HOME])
    return {"ok": True}


@router.get("/preview.jpg")
def get_preview(_=Depends(require_admin)):
    if DEV:
        from .wall import _dev_picture
        return Response(_dev_picture(480, 360, "#1f3b73"), media_type="image/png", headers={"Cache-Control": "no-store"})
    p = os.path.join(HOME, "preview.jpg")
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise HTTPException(404, "no picture yet")
    try:
        data = os.read(fd, 2_000_000)
    finally:
        os.close(fd)
    if not data.startswith(b"\xff\xd8"):
        raise HTTPException(404, "no picture yet")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/record")
def post_record(body: RecordBody, _=Depends(require_admin)):
    title, sub = clean_title(body.title), clean_folder(body.folder)
    with _lock:
        st = status()
        if st.get("state") in ("recording", "finishing"):
            raise HTTPException(409, "a tape is being recorded already")
        job = _job(body, devices())
        if not DEV and not shutil.which("ffmpeg"):
            raise HTTPException(400, "ffmpeg isn't installed")
        _ensure_account()
        folder = _folder(body.share, sub)
        if not DEV:
            _stop(PREVIEW_UNIT, "TERM")                     # (the stick can only be opened once)
            for _ in range(30):
                if not _active(PREVIEW_UNIT):
                    break
                time.sleep(0.2)
        job.update(title=title, folder=folder, folder_label=f"{body.share} / {sub}" if sub else body.share,
                   crf={"best": 17, "good": 20, "small": 24}[body.quality], auto_stop=body.auto_stop, split=body.split,
                   max_seconds=int(body.max_hours * 3600), end_blank=30)
        if DEV:
            _dev.update(state="recording", since=time.time(), job=job)
            return {"ok": True}
        _start(UNIT, "record", job, [HOME, folder])
    return {"ok": True}


@router.post("/stop")
def post_stop(_=Depends(require_admin)):
    if DEV:
        if _dev["state"] == "recording":
            _dev.update(state="done", since=time.time())
        return {"ok": True}
    _stop(UNIT, "INT")
    return {"ok": True}


# ---------- development: a pretend stick ----------

def _dev_status() -> dict:
    j = _dev.get("job") or {}
    if _dev["state"] == "recording":
        secs = int(time.time() - _dev["since"]) + 2537
        return {"state": "recording", "title": j.get("title", ""), "started": _dev["since"], "seconds": secs,
                "size": secs * 410_000, "blank": False, "sound": True}
    if _dev["state"] == "done":
        return {"state": "done", "title": j.get("title", ""), "files": [j.get("title", "tape") + ".mp4"], "seconds": 5400,
                "size": 2_200_000_000, "why": "stopped", "finished": _dev["since"]}
    if _dev["state"] == "preview" and time.time() - _dev["since"] < 40:
        return {"state": "preview", "sound": True}
    return {"state": "idle"}
