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
import stat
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
UNIT, PREVIEW_UNIT, ENHANCE_UNIT = "cyn-capture", "cyn-capture-preview", "cyn-enhance"
BUSY = ("recording", "finishing")
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capworker.py")
_lock = threading.Lock()
_dev: dict = {"state": "idle", "since": 0.0, "job": None}
_told: dict = {"finished": 0.0, "enhanced": 0.0}
_loop_started = False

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


def _sd_quote(path: str) -> str:
    """A path for a systemd path list: in quotes, as the list is split at spaces ("Home Videos" would otherwise
    become two paths that don't exist, and the job wouldn't even start) (pure; unit tested)."""
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def unit_props(rw: list[str], devices: bool = True) -> list[str]:
    """The recorder's confinement (pure; unit tested): its own account, only its folder writable. The clean-up
    (devices=False) gets no devices at all and runs in the background, giving way to everything else."""
    p = [f"User={ACCOUNT}", f"Group={ACCOUNT}", *(["SupplementaryGroups=video audio"] if devices else []), "UMask=0002",
         "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes",
         "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes", "RestrictSUIDSGID=yes",
         "CapabilityBoundingSet=", "DevicePolicy=closed",
         *(["DeviceAllow=char-video4linux rw", "DeviceAllow=char-alsa rw", "Nice=5"] if devices else
           ["Nice=15", "CPUWeight=20", "IOWeight=20"]),
         "ReadWritePaths=" + " ".join(_sd_quote(x) for x in rw)]
    out = []
    for x in p:
        out += ["-p", x]
    return out


def _start(unit: str, mode: str, job: dict, rw: list[str], path: str | None = None) -> None:
    path = path or os.path.join(HOME, "job.json")
    _write_json(path, job)
    if DEV:
        return
    run(["chown", f"{ACCOUNT}:{ACCOUNT}", path])
    run(["systemctl", "reset-failed", unit], check=False)
    run(["systemd-run", f"--unit={unit}", "--collect", "--description", f"Cairnstone: Tape Capture ({mode})",
         *unit_props(rw, devices=mode != "enhance"), "/usr/bin/python3", "-I", WORKER, mode, path])


def _write_json(path: str, obj: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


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
    if st.get("state") in BUSY and not _active(UNIT):
        st["state"] = "failed"
        st["error"] = st.get("error") or "the recorder stopped unexpectedly"
        kept = rescue_unfinished()
        if kept:
            st["error"] += f" - what it had recorded is kept as {kept}"
            st["files"] = [kept]
        _write_json(os.path.join(HOME, "status.json"), st)    # (once)
    if st.get("state") == "preview" and not _active(PREVIEW_UNIT):
        st["state"] = "idle"
    return st


# ---------- nothing left lying about ----------
# Everything the recorder and the clean-up make on the way lives in the video's own folder (hidden, while it's being
# made) or in HOME (status, a small picture, the steadying and chapter notes, the sound for the subtitles). All of it
# goes when the job ends; if the computer stops halfway, it's tidied the next time Cairnstone looks.

SCRATCH = ("preview.jpg", "steady.trf", "chapters.txt", "speech.mp3", "speech-check.mp3")


def _rm(path: str) -> bool:
    try:
        os.unlink(path)
        return True
    except OSError:
        return False


def tidy_home() -> None:
    """(nothing running) The working files in HOME from a recording or clean-up that stopped halfway."""
    for n in SCRATCH:
        if n == "speech-check.mp3" and _speech["busy"]:
            continue
        if n == "preview.jpg" and (_active(UNIT) or _active(PREVIEW_UNIT)):
            continue
        _rm(os.path.join(HOME, n))


def half_made(src: str) -> str:
    """The clean-up's hidden, half-made copy of a video (see capworker.enhance)."""
    return os.path.join(os.path.dirname(src), f".enhancing - {os.path.splitext(os.path.basename(src))[0]}.mp4")


def rescue_unfinished() -> str:
    """The recorder stopped unexpectedly (power cut, crash): don't leave the tape hidden in .capturing - <title>.mkv -
    keep what it got as "<title> (unfinished).mkv" (nothing usable: delete it), and drop half-made MP4s."""
    try:
        job = json.load(open(os.path.join(HOME, "job.json")))
        folder, title = job["folder"], job["title"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    tmp = os.path.join(folder, f".capturing - {title}.mkv")
    try:
        for n in os.listdir(folder):
            if n.startswith(title) and n.endswith(".mp4.part"):
                _rm(os.path.join(folder, n))
    except OSError:
        pass
    try:
        st = os.lstat(tmp)
    except OSError:
        return ""
    if not stat.S_ISREG(st.st_mode):
        return ""
    if st.st_size < 1 << 20:
        _rm(tmp)
        return ""
    from .capworker import _unique
    keep = _unique(os.path.join(folder, f"{title} (unfinished).mkv"))
    try:
        os.rename(tmp, keep)
    except OSError:
        return ""
    return os.path.basename(keep)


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
    cleanup: bool = True            # afterwards: smooth 60 frames a second, less noise, steadier, less hiss
    language: str = Field("", pattern=r"^([a-z]{2,3})?$")     # (subtitles: "" = Whisper works it out)
    english: bool = False           # English subtitles only (translated on the NAS when spoken in another language)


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
    en = enhance_state()
    if en["recent"] and (en["recent"][0].get("finished") or 0) > _told["enhanced"] and en["recent"][0].get("state") == "done":
        _told["enhanced"] = en["recent"][0]["finished"]
        threading.Thread(target=_tell_jellyfin, daemon=True).start()
    return {"devices": devices(), "status": st, "history": history(), "shares": vshares, "enhance": en,
            "speech": speech_installed(), "speech_state": speech_status(),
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
        if st.get("state") in BUSY:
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
        if st.get("state") in BUSY:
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
                   max_seconds=int(body.max_hours * 3600), end_blank=30, enhance=body.cleanup, language=body.language, english=body.english,
                   share_dir=f"{body.share}/{sub}" if sub else body.share)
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
            j = _dev.get("job") or {}
            if j.get("enhance"):
                os.makedirs(_qdir(), exist_ok=True)
                _write_json(os.path.join(_qdir(), f"{time.time_ns()}.json"),
                            {"src": os.path.join(j.get("folder", ""), j.get("title", "tape") + ".mp4"), "title": j.get("title", ""),
                             "folder_label": j.get("folder_label", "")})
        return {"ok": True}
    _stop(UNIT, "INT")
    return {"ok": True}


# ---------- cleaning up videos (one at a time, in the background) ----------

MAX_TRIES = 3


def _qdir() -> str:
    return os.path.join(HOME, "queue")


def _queue() -> list[tuple[str, dict]]:
    QUEUE = _qdir()
    out = []
    for n in sorted(os.listdir(QUEUE) if os.path.isdir(QUEUE) else []):
        if not n.endswith(".json"):
            continue
        try:
            out.append((n[:-5], json.load(open(os.path.join(QUEUE, n)))))
        except (OSError, ValueError):
            continue
    return out


def _enhance_history(limit: int = 5) -> list[dict]:
    out = []
    try:
        with open(os.path.join(HOME, "enhance-history.jsonl")) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out[-limit:][::-1]


def enhance_state() -> dict:
    if DEV:
        return _dev_enhance()
    cur = None
    if _active(ENHANCE_UNIT):
        try:
            cur = json.load(open(os.path.join(HOME, "enhance.json")))
        except (OSError, ValueError):
            cur = {"state": "enhancing", "progress": 0}
    waiting = [{"id": i, "title": it.get("title") or os.path.basename(it.get("src", "")), "folder_label": it.get("folder_label", "")}
               for i, it in _queue() if not (cur and it.get("src") == cur.get("src"))]
    return {"current": cur, "waiting": waiting, "recent": _enhance_history()}


def end_reason(journal: str) -> str:
    """Why the clean-up's last run ended without a word, from its journal (pure; unit tested): the system's own
    reason (out of memory, its sandbox couldn't be set up) or the worker's last error line."""
    lines = [ln.strip() for ln in journal.splitlines() if ln.strip()]
    for ln in reversed(lines):
        low = ln.lower()
        if "oom" in low or "out of memory" in low:
            return "the NAS ran out of memory"
        if "failed at step" in low or "namespac" in low:
            return "its sandbox couldn't be set up (" + ln.split(": ", 1)[-1][:160] + ")"
    for ln in reversed(lines):
        if re.search(r"\w*(Error|Exception)\b|error", ln):
            return ln[-200:]
    noise = ("Deactivated successfully", "Consumed ", "Started ", "Stopped ", "Stopping ", "Main process exited")
    rest = [ln for ln in lines if not any(n in ln for n in noise)]
    return rest[-1][-200:] if rest else ""


def last_end() -> str:
    r = subprocess.run(["journalctl", "-u", ENHANCE_UNIT, "-n", "30", "-o", "cat", "--no-pager"],
                       capture_output=True, text=True)
    return end_reason(r.stdout or "")


def pump() -> None:
    """Start the next clean-up if nothing is being cleaned up and no tape is being recorded (a tape gets the
    computer first; a clean-up that's already going gives way by itself - it runs with a low priority)."""
    if DEV or _active(ENHANCE_UNIT) or _active(UNIT):
        return
    for qid, it in _queue():
        path = os.path.join(_qdir(), qid + ".json")
        src = it.get("src") or ""
        tries = int(it.get("tries", 0)) + 1
        tidy_home()
        if src:
            _rm(half_made(src))                 # (a clean-up of it that stopped halfway; it starts again from scratch)
        if tries > MAX_TRIES or not os.path.isfile(src) or os.path.islink(src):
            try:
                with open(os.path.join(HOME, "enhance-history.jsonl"), "a") as f:
                    f.write(json.dumps({"title": it.get("title"), "state": "failed", "finished": time.time(),
                                        "folder_label": it.get("folder_label", ""),
                                        "error": "the video isn't there any more" if tries <= MAX_TRIES else
                                        "the clean-up stopped unexpectedly several times"
                                        + (f": {it['why']}" if it.get("why") else "")}) + "\n")
                os.unlink(path)
            except OSError:
                pass
            continue
        if tries > 1:
            why = last_end()
            if why:
                it["why"] = why
        it["tries"] = tries
        if speech_installed():
            it["asr_url"] = ASR_URL
        _start(ENHANCE_UNIT, "enhance", it, [HOME, os.path.dirname(src)], path=path)
        return


ASR_URL = "http://127.0.0.1:9007"           # the Speech to text app (catalog/whisper.json), on the NAS only


def speech_installed() -> bool:
    try:
        from . import apps
        return apps._install_meta("whisper") is not None
    except Exception:  # noqa: BLE001
        return False


# ---------- keeping the Speech to text app offline ----------
# Installed, it needs the internet once: for its model, which it fetches the first time it's asked to listen. So
# Cairnstone asks it to listen to a second of sound straight away (while the NAS is online), and once that has
# worked tells it never to go online again (and not to report usage) - from then on it only ever uses its stored copy.

OFFLINE_ENV = ("HF_HUB_OFFLINE=1", "HF_HUB_DISABLE_TELEMETRY=1")
_speech: dict = {"state": "", "error": "", "next": 0.0, "busy": False}


def pin_offline(text: str) -> str | None:
    """The app's compose.yaml, told to only ever use its stored model (None: it already is, or no place to say so)."""
    if all(e in text for e in OFFLINE_ENV):
        return None
    m = re.search(r"^([ \t]*)- ASR_MODEL=.*$", text, re.M)
    if not m:
        return None
    add = "".join(f"\n{m.group(1)}- {e}" for e in OFFLINE_ENV if e not in text)
    return text[:m.end()] + add + text[m.end():]


def _speech_dir() -> str:
    from . import apps
    return apps._app_dir("whisper") if speech_installed() else ""


def speech_status() -> dict:
    if DEV:
        return {"installed": False, "offline": False, "state": "", "error": ""}
    d = _speech_dir()
    if not d:
        return {"installed": False, "offline": False, "state": "", "error": ""}
    try:
        text = open(os.path.join(d, "compose.yaml")).read()
    except OSError:
        text = ""
    offline = "HF_HUB_OFFLINE=1" in text
    model, stored, gpu = speech_model(text, d)
    return {"installed": True, "offline": offline, "state": "ready" if offline else _speech["state"] or "preparing",
            "error": "" if offline else _speech["error"], "model": model, "model_stored": stored, "gpu": gpu}


def speech_model(compose: str, app_dir: str) -> tuple[str, bool, bool]:
    """(the model the app is set to use, whether that model is really stored on the NAS, on the graphics card?)"""
    m = re.search(r"^[ \t]*- ASR_MODEL=([\w.-]+)\s*$", compose, re.M)
    model = m.group(1) if m else ""
    names: list[str] = []
    # (where the app keeps it: cache/whisper (its own folder) or cache/huggingface/hub - both "models--<who>--<name>")
    for sub in (("whisper",), ("huggingface", "hub"), ("whisper", "huggingface", "hub")):
        try:
            names += os.listdir(os.path.join(app_dir, "cache", *sub))
        except OSError:
            pass
    stored = bool(model) and any(n.startswith("models--") and n.lower().endswith("-" + model.lower()) for n in names)
    return model, stored, "nvidia" in compose



def prepare_speech() -> None:
    """Get the model while online, then pin the app to it (see above). Tries again every few minutes until it works."""
    if DEV or _speech["busy"] or time.time() < _speech["next"]:
        return
    d = _speech_dir()
    path = os.path.join(d, "compose.yaml") if d else ""
    if not path or not os.path.isfile(path):
        return
    text = open(path).read()
    if all(e in text for e in OFFLINE_ENV):
        return
    _speech.update(busy=True, state="preparing")
    sample = os.path.join(HOME, "speech-check.mp3")
    try:
        os.makedirs(HOME, exist_ok=True)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=f=300:d=1",
                            "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k", sample], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[-200:] or "ffmpeg failed")
        from .capworker import transcribe
        transcribe(ASR_URL, sample, timeout=3600)       # (the first time: the model downloads - can take minutes)
        new = pin_offline(text)
        if new:
            from .util import write_atomic
            write_atomic(path, new)
            from . import apps
            subprocess.run(["docker", "compose", "-p", apps.project("whisper"), "up", "-d"], cwd=d, capture_output=True,
                           text=True, timeout=600, check=True)
        _speech.update(state="ready", error="")
    except Exception as e:  # noqa: BLE001 - not reachable yet (still starting, or no internet for the model): later
        err = getattr(e, "stderr", None) or str(e)
        _speech.update(state="waiting", error=str(err)[-300:], next=time.time() + 180)
    finally:
        _speech["busy"] = False
        try:
            os.unlink(sample)
        except OSError:
            pass


def _loop() -> None:
    n = 0
    while True:
        try:
            pump()
        except Exception as e:  # noqa: BLE001
            print("tape capture clean-up:", e)
        if n % 3 == 0 and not _speech["busy"]:
            threading.Thread(target=prepare_speech, name="speech-offline", daemon=True).start()
        n += 1
        time.sleep(20)


def start() -> None:
    """(main.py, at startup) Keep the clean-up queue moving - only when there's something in it."""
    global _loop_started
    if DEV or _loop_started:
        return
    _loop_started = True
    if not (_active(UNIT) or _active(ENHANCE_UNIT)):
        tidy_home()
    threading.Thread(target=_loop, name="capture-enhance", daemon=True).start()


class EnhanceBody(BaseModel):
    path: str = Field(..., max_length=4096)
    language: str = Field("", pattern=r"^([a-z]{2,3})?$")
    english: bool = False
    replace: bool = False           # True: the cleaned-up video takes its place (the original goes to Originals/)
    subs_only: bool = False         # True: only subtitles (<name>.srt next to it) - the video isn't touched
    nosearch: bool = False          # True: not found by "Search what was said"


def traverse_dirs(top: str, folder: str) -> list[str]:
    """The folders between a shared folder (top, included) and a video's folder (not included) that the clean-up
    account has to pass through to reach the video - those that don't already let everyone through."""
    top, folder = top.rstrip("/"), folder.rstrip("/")
    if folder == top or not folder.startswith(top + "/"):
        return []
    out, d = [], top
    for part in [""] + folder[len(top) + 1:].split("/")[:-1]:
        d = os.path.join(d, part) if part else d
        try:
            if not os.stat(d).st_mode & 0o001:
                out.append(d)
        except OSError:
            pass
    return out


@router.post("/enhance")
def post_enhance(body: EnhanceBody, user=Depends(require_admin)):
    """File Station: clean up a video that's already on the NAS. The result takes its place; the video itself is
    kept, untouched, in an Originals folder next to it."""
    from . import files
    from .capworker import VIDEO_EXT
    _share, full = files.resolve(user, body.path, write=True, entry=True)
    if not full.lower().endswith(VIDEO_EXT):
        raise HTTPException(400, "that isn't a video file")
    if os.path.islink(full) or not os.path.isfile(full):
        raise HTTPException(400, "that isn't a video file")
    if body.subs_only and not DEV and not speech_installed():
        raise HTTPException(400, "subtitles need the Speech to text (Whisper) app - Package Center > Containers")
    if os.path.basename(os.path.dirname(full)) == "Originals" and not body.subs_only:
        raise HTTPException(400, "that's a kept original - clean up the video in the folder above instead")
    if os.path.basename(full).startswith((".capturing - ", ".enhancing - ")):
        raise HTTPException(400, "that video is still being made")
    from . import shares as shares_mod
    if not shares_mod.acls_enforced(_share):
        raise HTTPException(409, f"{_share['name']} is encrypted and was unlocked before Cairnstone could let the clean-up "
                                 "in - lock it and unlock it once (Control Panel > Shared Folders), then try again")
    with _lock:
        if any(it.get("src") == full for _i, it in _queue()):
            return {"ok": True, "already": True}
        _ensure_account()
        if not DEV:
            folder = os.path.dirname(full)
            top = os.path.realpath(_share["path"])
            for d in traverse_dirs(os.path.dirname(top) if _share.get("name") == "home" else top, folder):
                run(["setfacl", "-m", f"u:{ACCOUNT}:x", d])    # (just passing through: no listing, no reading)
            run(["setfacl", "-m", f"u:{ACCOUNT}:rwx,d:u:{ACCOUNT}:rwx", folder])
            run(["setfacl", "-m", f"u:{ACCOUNT}:rw", full])
        os.makedirs(_qdir(), exist_ok=True)
        rel = body.path.strip("/")
        _write_json(os.path.join(_qdir(), f"{time.time_ns()}.json"),
                    {"src": full, "title": os.path.splitext(os.path.basename(full))[0], "source": "file", "crf": 20,
                     "folder_label": rel.rsplit("/", 1)[0] if "/" in rel else rel,
                     "share_dir": rel.rsplit("/", 1)[0] if "/" in rel else "", "added": time.time(),
                     "language": body.language, "english": body.english, "replace": body.replace,
                     "subs_only": body.subs_only, "nosearch": body.nosearch})
        if not DEV:
            run(["chown", "-R", f"{ACCOUNT}:{ACCOUNT}", _qdir()])
    threading.Thread(target=pump, daemon=True).start()
    return {"ok": True}


def forget_history(finished: float | None = None) -> int:
    """Take one finished clean-up (by when it finished) or all of them off the list - and so out of "Search what was
    said". The videos and their subtitles stay as they are. Rewritten in place: the file keeps its owner (the
    clean-up's account adds to it)."""
    path = os.path.join(HOME, "enhance-history.jsonl")
    with _lock:
        try:
            f = open(path, "r+")
        except OSError:
            return 0
        with f:
            lines = f.read().splitlines()
            keep = []
            for line in lines:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if finished is not None and abs(float(x.get("finished") or 0) - finished) > 0.0005:
                    keep.append(line)
            f.seek(0)
            f.truncate()
            f.write("".join(k + "\n" for k in keep))
    return len(lines) - len(keep)


@router.delete("/enhance/history")
def delete_history(_=Depends(require_admin)):
    return {"ok": True, "removed": 0 if DEV else forget_history()}


@router.delete("/enhance/history/{finished}")
def delete_history_one(finished: float, _=Depends(require_admin)):
    if DEV:
        return {"ok": True}
    if not forget_history(finished):
        raise HTTPException(404, "not on the list")
    return {"ok": True}


@router.delete("/enhance/{qid}")
def delete_enhance(qid: str, _=Depends(require_admin)):
    """Take a video off the clean-up list; 'current' stops the one being cleaned up (nothing changes to it)."""
    if qid == "current":
        if DEV:
            _dev["enhance"] = None
        else:
            _stop(ENHANCE_UNIT, "TERM")
        return {"ok": True}
    if not re.fullmatch(r"\d{1,25}(-\d{1,3})?", qid):
        raise HTTPException(400, "bad id")
    cur = enhance_state()["current"] or {}
    p = os.path.join(_qdir(), qid + ".json")
    try:
        it = json.load(open(p))
    except (OSError, ValueError):
        raise HTTPException(404, "not on the list")
    if cur.get("src") and it.get("src") == cur.get("src"):
        raise HTTPException(409, "that one is being cleaned up now - stop it instead")
    os.unlink(p)
    return {"ok": True}


# ---------- "which tape has ...?": searching what was said ----------

def _subtitled() -> list[dict]:
    """Every cleaned-up video that got subtitles (newest first, each video once)."""
    if DEV:
        return _dev_said()
    seen, out = set(), []
    try:
        lines = open(os.path.join(HOME, "enhance-history.jsonl")).read().splitlines()
    except OSError:
        return []
    for line in reversed(lines[-5000:]):
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if x.get("state") == "done" and x.get("subs") and not x.get("nosearch") and x["subs"] not in seen:
            seen.add(x["subs"])
            out.append(x)
    return out


def search_said(q: str, limit: int = 60) -> list[dict]:
    from .capworker import parse_srt
    words = [w for w in re.findall(r"\w+", q.lower()) if w]
    if not words:
        return []
    out = []
    for x in _subtitled():
        hits: list = []
        for p in (x["subs"], x.get("subs_en")):              # (a Russian tape is found by its English words too)
            try:
                if not p or not p.endswith(".srt") or os.path.islink(p) or os.path.getsize(p) > 20_000_000:
                    continue
                cues = parse_srt(open(p, encoding="utf-8", errors="replace").read())
            except OSError:
                continue                                    # (moved or deleted since)
            for a, _b, text in cues:
                low = text.lower()
                if all(w in low for w in words) and not any(abs(a - h["t"]) < 1 for h in hits):
                    hits.append({"title": x.get("title") or "", "path": x.get("path") or "", "t": a, "text": text,
                                 "folder_label": x.get("folder_label", "")})
        for hit in sorted(hits, key=lambda h: h["t"]):
            out.append(hit)
            if len(out) >= limit:
                return out
    return out


@router.get("/said")
def get_said(q: str = "", _=Depends(require_admin)):
    return {"results": search_said(q[:200])}


# ---------- development: a pretend stick ----------

def _dev_said() -> list[dict]:
    p = os.path.join(HOME, "dev-said.srt")
    if not os.path.exists(p):
        os.makedirs(HOME, exist_ok=True)
        from .capworker import write_srt
        open(p, "w").write(write_srt([(62.0, 65.5, "Okay everybody, say happy birthday!"), (65.5, 69.0, "Happy birthday!"),
                                      (1312.4, 1318.0, "Grandpa, tell them about the fishing trip on the lake."),
                                      (1318.5, 1325.0, "Well, it was nineteen sixty-two, and the boat had a hole in it...")]))
    return [{"title": "Birthday 1991", "state": "done", "subs": p, "path": "Photos/Home Videos/Wedding 1989.mp4",
             "folder_label": "video / Home Videos"}]


def _dev_enhance() -> dict:
    q = [{"id": i, "title": it.get("title", ""), "folder_label": it.get("folder_label", "")} for i, it in _queue()]
    cur = None
    if q:
        cur = {"state": "enhancing", "title": q[0]["title"], "progress": min(99, int((time.time() % 600) / 6)), "step": "cleaning",
               "folder_label": q[0]["folder_label"]}
        q = q[1:]
    return {"current": cur, "waiting": q,
            "recent": [{"title": "Birthday 1991", "state": "done", "finished": time.time() - 3600, "smooth": True, "steady": True,
                        "chapters": 14, "said": 812, "folder_label": "video / Home Videos", "path": "Photos/Home Videos/Wedding 1989.mp4"}]}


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
