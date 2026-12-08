"""Wall display: a read-only status page for a TV or a spare screen, on its own port (8090 by default).

What it shows: health, space per volume, CPU / memory / temperature / network right now, what Jellyfin is
playing, Download Station downloads, File Station copy / move / extract jobs, backup results, and which
devices are connected (with a quick "does this look normal" check: new devices, outside addresses, failed
sign-ins, ransomware shield).

It answers only with the secret link (http://nas:8090/?k=...) and, by default, only to addresses on the local
network. Nothing on it can change anything. User names are hidden unless switched on (a TV in a hallway).
The page is served by the web service itself (on a second port), so it sees the same running jobs.
"""
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import psutil
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/wall", tags=["wall"])
CONF = os.path.join(STATE_DIR, "wall.json")
DEFAULTS = {"enabled": False, "port": 8090, "token": "", "lan_only": True, "show_users": False, "title": "",
            "jellyfin_url": "http://127.0.0.1:8096", "jellyfin_key": "",
            "posters": True, "frames": False, "frames_max_rating": "", "frames_hide_users": [],
            "recent": True, "cameras": False, "camera_ids": [], "photo_frame": False, "photo_albums": [], "photo_owner": "",
            "on_this_day": True, "takeover": True, "dim": False, "dim_from": "23:00", "dim_to": "07:00", "graphs": True}
PAGE = os.path.abspath(os.path.join(os.environ.get("CYN_WEB", os.path.join(os.path.dirname(__file__), "..", "..", "frontend")), "wall.html"))
_lock = threading.Lock()
_server = None
_cache: dict = {"t": 0.0, "v": None}
_net: dict = {}


def load() -> dict:
    try:
        with open(CONF) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def _save(cfg: dict) -> None:
    tmp = CONF + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, CONF)


# ---------- what the page shows ----------

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one missing piece must not blank the whole screen
        return default


def _load_now() -> dict:
    from .metrics import LAST, _temp
    now = time.time()
    if LAST and now - LAST.get("t", 0) < 30:          # (the Resource Monitor's newest sample: steady figures)
        return {k: LAST.get(k) for k in ("cpu", "mem", "temp", "rx", "tx")} | {"uptime": int(now - psutil.boot_time())}
    n = psutil.net_io_counters()
    last = _net.get("v")
    _net["v"] = (now, n.bytes_recv, n.bytes_sent)
    rx = tx = None
    if last and now - last[0] > 0.5:
        rx, tx = max(0, (n.bytes_recv - last[1]) / (now - last[0])), max(0, (n.bytes_sent - last[2]) / (now - last[0]))
    return {"cpu": psutil.cpu_percent(interval=None), "mem": psutil.virtual_memory().percent, "temp": _temp(),
            "rx": rx, "tx": tx, "uptime": int(now - psutil.boot_time())}


def _volumes() -> list[dict]:
    from .storage import load_pools
    out = []
    for p in load_pools():
        try:
            v = os.statvfs(p["mount"])
        except OSError:
            continue
        used = (v.f_blocks - v.f_bfree) * v.f_frsize
        size = used + v.f_bavail * v.f_frsize
        out.append({"name": p.get("name") or p["mount"], "used": used, "size": size})
    if DEV and not out:
        out = [{"name": "Volume 1", "used": 9.4e12, "size": 16e12}, {"name": "Volume 2", "used": 2.2e12, "size": 4e12}]
    return out


def _health() -> dict:
    from .health import STATE_FILE
    try:
        with open(STATE_FILE) as f:
            issues = list(json.load(f).values())        # (the last health check's findings - no new check per refresh)
    except (OSError, ValueError, AttributeError):
        issues = []
    issues = [i for i in issues if isinstance(i, dict)]
    worst = "critical" if any(i.get("level") == "critical" for i in issues) else "warning" if issues else "healthy"
    return {"status": worst, "issues": [{"level": i.get("level"), "title": i.get("title", "")} for i in issues][:6]}


def parse_jellyfin(sessions: list, show_users: bool) -> list[dict]:
    """Jellyfin /Sessions -> what is playing (pure; unit tested)."""
    out = []
    for s in sessions or []:
        it = s.get("NowPlayingItem")
        if not it:
            continue
        ps = s.get("PlayState") or {}
        title = it.get("Name") or ""
        sub = ""
        if it.get("Type") == "Episode":
            sub = f"{it.get('SeriesName', '')} · S{it.get('ParentIndexNumber') or 0}E{it.get('IndexNumber') or 0}"
        elif it.get("Type") == "Audio":
            sub = " · ".join(x for x in (", ".join(it.get("Artists") or []), it.get("Album") or "") if x)
        elif it.get("ProductionYear"):
            sub = str(it["ProductionYear"])
        run, pos = it.get("RunTimeTicks") or 0, ps.get("PositionTicks") or 0
        poster = (it.get("SeriesId") if it.get("Type") == "Episode" and it.get("SeriesId") else
                  it.get("AlbumId") if it.get("Type") == "Audio" and it.get("AlbumId") and not it.get("ImageTags", {}).get("Primary") else it.get("Id"))
        out.append({"title": title, "sub": sub, "kind": it.get("Type", ""), "device": s.get("DeviceName") or s.get("Client") or "",
                    "user": s.get("UserName", "") if show_users else "", "paused": bool(ps.get("IsPaused")),
                    "transcoding": ps.get("PlayMethod") == "Transcode", "progress": round(pos * 100 / run, 1) if run else None,
                    "_id": str(it.get("Id") or ""), "_poster": str(poster or ""), "_user": s.get("UserName", ""),
                    "_rating": str(it.get("OfficialRating") or ""), "_pos": pos / 1e7, "_path": str(it.get("Path") or "")})
    return out


def _jellyfin(cfg: dict) -> list[dict] | None:
    if DEV:
        return parse_jellyfin([{"DeviceName": "Living room TV", "UserName": "alice", "PlayState": {"PositionTicks": 3.1e10, "PlayMethod": "DirectPlay"},
                                "NowPlayingItem": {"Id": "dev1", "Name": "The Long Walk", "Type": "Movie", "ProductionYear": 2024, "RunTimeTicks": 7.2e10,
                                                    "OfficialRating": "PG-13"}}], cfg["show_users"])
    if not cfg.get("jellyfin_key"):
        return None
    req = urllib.request.Request(cfg["jellyfin_url"].rstrip("/") + "/Sessions?activeWithinSeconds=120",
                                 headers={"Authorization": f'MediaBrowser Token="{cfg["jellyfin_key"]}"'})
    with _NO_REDIRECT.open(req, timeout=4) as r:             # (https: certificate checked as usual)
        body = r.read(2_000_000 + 1)
    if len(body) > 2_000_000:
        raise ValueError("Jellyfin answered with too much")
    return parse_jellyfin(json.loads(body), cfg["show_users"])


class _Refuse(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        raise urllib.error.URLError("Jellyfin redirected - not following (the API key would go along)")


_NO_REDIRECT = urllib.request.build_opener(_Refuse)


# ---------- poster art and stills for "Now playing" ----------
# Fetched only when a screen asks for them, kept in memory only (never written to disk), dropped once the
# title is no longer playing. A still is one frame from the file at the viewer's position, made by the same
# unprivileged worker as File Station thumbnails, at most every 30 seconds per title.

RATING_LEVELS = {"G": 0, "TV-Y": 0, "TV-Y7": 0, "TV-Y7-FV": 0, "TV-G": 0, "U": 0, "PG": 1, "TV-PG": 1,
                 "PG-13": 2, "TV-14": 2, "12A": 2, "R": 3, "TV-MA": 3, "NC-17": 4, "X": 4, "XXX": 4, "NR": 9, "UNRATED": 9}
LIMITS = {"": 99, "pg13": 2, "pg": 1, "g": 0}       # (the setting: show stills up to this level)
FRAME_EVERY = 30
_KEY = secrets.token_bytes(16)                         # (slot names: stable while the service runs, unguessable)
_slots: dict[str, dict] = {}                           # slot -> what it stands for (titles playing now)
_imgs: dict[str, tuple[float, bytes, str]] = {}        # cache key -> (made, bytes, content type)
_img_lock = threading.Lock()


def rating_level(r: str) -> int:
    """'PG-13' -> 2, 'DE-16' -> 3, unknown -> 9 (treated as above any limit)."""
    r = (r or "").strip().upper()
    if r in RATING_LEVELS:
        return RATING_LEVELS[r]
    tail = r.rsplit("-", 1)[-1].rstrip("+")
    if tail.isdigit():
        age = int(tail)
        return 0 if age <= 6 else 1 if age <= 10 else 2 if age <= 14 else 3 if age <= 17 else 4
    return 9


def frame_allowed(item: dict, cfg: dict) -> bool:
    if not cfg.get("frames") or not item.get("_id"):
        return False
    if item.get("kind") not in ("Movie", "Episode", "Video", "MusicVideo"):
        return False
    hide = {u.strip().lower() for u in cfg.get("frames_hide_users") or [] if u.strip()}
    if item.get("_user", "").lower() in hide:
        return False
    limit = LIMITS.get(cfg.get("frames_max_rating") or "", 99)
    return limit == 99 or rating_level(item.get("_rating", "")) <= limit


def _slot(kind: str, ident: str) -> str:
    return hmac.new(_KEY, f"{kind}:{ident}".encode(), "sha256").hexdigest()[:20]


def add_media(items: list[dict] | None, cfg: dict, slots: dict | None = None) -> list[dict] | None:
    """Give each playing title its poster / still address, and drop the internal fields.
    slots: collect the pictures here (the snapshot commits them all at once); None: commit now."""
    commit = slots is None
    slots = {} if slots is None else slots
    if items is None:
        if commit:
            _commit(slots)
        return None
    out = []
    now = time.time()
    for it in items:
        pub = {k: v for k, v in it.items() if not k.startswith("_")}
        if cfg.get("posters") and it.get("_poster"):
            sl = _slot("poster", it["_poster"])
            slots[sl] = {"kind": "poster", "item": it["_poster"]}
            pub["poster"] = f"art/{sl}"
        if frame_allowed(it, cfg):
            sl = _slot("frame", it["_id"] + "|" + it.get("_user", ""))
            slots[sl] = {"kind": "frame", "item": it["_id"], "pos": it.get("_pos") or 0, "path": it.get("_path", "")}
            pub["frame"] = f"art/{sl}?b={int(now // FRAME_EVERY)}"
        out.append(pub)
    if commit:
        _commit(slots)
    return out


def _commit(slots: dict) -> None:
    """The pictures the page may ask for now; anything else is forgotten."""
    with _img_lock:
        _slots.clear()
        _slots.update(slots)
        for key in [k for k in _imgs if k.split("@")[0] not in slots]:     # (not showing any more: forget it)
            _imgs.pop(key, None)


def _jf_get(cfg: dict, path: str, limit: int) -> tuple[bytes, str]:
    req = urllib.request.Request(cfg["jellyfin_url"].rstrip("/") + path,
                                 headers={"Authorization": f'MediaBrowser Token="{cfg["jellyfin_key"]}"'})
    with _NO_REDIRECT.open(req, timeout=6) as r:
        body = r.read(limit + 1)
        ctype = r.headers.get("Content-Type", "")
    if len(body) > limit:
        raise ValueError("too big")
    return body, ctype


def _poster(cfg: dict, item: str) -> tuple[bytes, str]:
    if DEV:
        return _dev_picture(200, 300, "#2b4a6f"), "image/png"
    body, ctype = _jf_get(cfg, f"/Items/{urllib.parse.quote(item, safe='')}/Images/Primary?maxWidth=300&quality=85", 3_000_000)
    if ctype.split(";")[0].strip() not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        raise ValueError("not a picture")
    return body, ctype.split(";")[0].strip()


def _host_path(container_path: str) -> str | None:
    """Jellyfin's path for a file (inside its container) -> the same file on the NAS, from the app's volumes."""
    from . import apps
    d = apps._app_dir("jellyfin")
    try:
        text = open(os.path.join(d, "compose.yaml")).read() if d else ""
    except OSError:
        return None
    best = None
    for m in re.finditer(r"^\s*-\s*['\"]?(/[^:'\"\n]+):(/[^:'\"\n]+?)(?::r[ow])?['\"]?\s*$", text, re.M):
        host, inside = m.group(1).rstrip("/"), m.group(2).rstrip("/")
        if (container_path == inside or container_path.startswith(inside + "/")) and (not best or len(inside) > len(best[1])):
            best = (host, inside)
    if not best:
        return None
    rel = container_path[len(best[1]):].lstrip("/")
    if ".." in rel.split("/"):
        return None
    return os.path.join(best[0], rel) if rel else None


def _frame(cfg: dict, sl: dict) -> tuple[bytes, str]:
    if DEV:
        return _dev_picture(320, 180, "#3a2f1f"), "image/png"
    path = sl.get("path")
    if not path:        # (older Jellyfin: ask for the file's path)
        body, _ = _jf_get(cfg, f"/Items?ids={urllib.parse.quote(sl['item'], safe='')}&fields=Path", 1_000_000)
        found = (json.loads(body).get("Items") or [{}])[0]
        path = found.get("Path") or ""
    full = _host_path(path) if path.startswith("/") else None
    if not full:
        raise ValueError("can't find the file on the NAS")
    from . import preview, safepath
    from .storage import load_pools
    root = next((p["mount"] for p in load_pools() if full.startswith(p["mount"].rstrip("/") + "/")), None)
    if not root:
        raise ValueError("only files on the storage volumes")
    fd = safepath.open_file(root, full)                     # (no symbolic links followed on the way)
    try:
        backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [sys.executable, "-m", "cynthology.thumbworker", "video", "320", str(fd), "%.1f" % float(sl.get("pos") or 0)]
        cmd = ["setpriv", "--reuid=cyn-thumb", "--regid=cyn-thumb", "--clear-groups", "--no-new-privs",
               "--inh-caps=-all", "--bounding-set=-all", "--"] + cmd
        if not preview._sem.acquire(timeout=10):
            raise ValueError("busy")
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=40, cwd=backend, preexec_fn=preview._limits, pass_fds=(fd,),
                               env={"PATH": "/usr/bin:/bin", "PYTHONPATH": backend, "HOME": "/nonexistent"})
        finally:
            preview._sem.release()
    finally:
        os.close(fd)
    if r.returncode != 0 or not r.stdout:
        raise ValueError("no frame")
    return r.stdout, "image/webp"


def _dev_picture(w: int, h: int, color: str) -> bytes:
    """A plain striped PNG (development mode only; no Pillow needed)."""
    import struct
    import zlib
    rgb = bytes(int(color[k:k + 2], 16) for k in (1, 3, 5))
    light = bytes(min(255, c + 25) for c in rgb)
    rows = b"".join(b"\0" + b"".join(light if (x + y) % 24 < 6 else rgb for x in range(w)) for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def media(cfg: dict, slot: str) -> tuple[bytes, str]:
    """The picture behind a slot of the current snapshot (404 for anything not playing now)."""
    with _img_lock:
        sl = _slots.get(slot)
    if not sl:
        raise HTTPException(404, "not playing")
    every = {"frame": FRAME_EVERY, "camera": CAMERA_EVERY}.get(sl["kind"])
    key = slot + ("@" + str(int(time.time() // every)) if every else "")
    with _img_lock:
        hit = _imgs.get(key)
    if hit:
        return hit[1], hit[2]
    try:
        if sl["kind"] == "poster":
            data, ctype = _poster(cfg, sl["item"])
        elif sl["kind"] == "frame":
            data, ctype = _frame(cfg, sl)
        elif sl["kind"] == "camera":
            data, ctype = _camera(sl["item"])
        else:
            data, ctype = _photo(sl["item"], sl.get("owner", ""))
    except Exception:  # noqa: BLE001 - no picture: the page just leaves it out
        raise HTTPException(404, "no picture")
    with _img_lock:
        if slot in _slots:                                    # (still playing: keep it for the next screen)
            for k in [k for k in _imgs if k.split("@")[0] == slot]:
                _imgs.pop(k, None)
            _imgs[key] = (time.time(), data, ctype)
    return data, ctype


# ---------- cameras, photo frame, recently added ----------

CAMERA_EVERY = 5
_slow: dict[str, tuple[float, object]] = {}            # name -> (when, value): figures that change slowly


def _cached(name: str, ttl: float, fn, default=None):
    hit = _slow.get(name)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = _safe(fn, default)
    _slow[name] = (time.time(), v)
    return v


def _camera(cid: str) -> tuple[bytes, str]:
    if DEV:
        return _dev_picture(640, 360, "#1c2430"), "image/png"
    from . import surveillance
    data = surveillance.read_live(cid)
    if not data:
        raise ValueError("no picture")
    return data, "image/jpeg"


def cameras(cfg: dict, slots: dict) -> list[dict]:
    if not cfg.get("cameras"):
        return []
    if DEV:
        cams = [{"id": "devcam01", "name": "Front door"}, {"id": "devcam02", "name": "Garage"}]
    else:
        from . import surveillance
        cams = surveillance.wall_cameras(cfg.get("camera_ids") or [])
    out = []
    b = int(time.time() // CAMERA_EVERY)
    for c in cams[:4]:
        sl = _slot("camera", c["id"])
        slots[sl] = {"kind": "camera", "item": c["id"]}
        out.append({"name": c["name"], "pic": f"art/{sl}?b={b}"})
    return out


def _photo(iid: int, owner: str) -> tuple[bytes, str]:
    if DEV:
        return _dev_picture(480, 320, ["#4b3b2a", "#2a4b3b", "#3b2a4b"][iid % 3]), "image/png"
    from . import photos
    return photos.wall_thumb(iid, owner), "image/webp"


def photo_frame(cfg: dict, slots: dict) -> list[dict]:
    """A changing set of up to 30 pictures (the page shows one at a time while nothing is playing)."""
    if not cfg.get("photo_frame"):
        return []
    if DEV:
        items = [(1, "2019-12-06 10:00:00"), (2, "2021-12-06 15:30:00"), (3, "2023-07-14 09:12:00")]
    else:
        from . import photos
        items = _cached("photos", 600, lambda: photos.wall_items([int(a) for a in cfg.get("photo_albums") or []],
                                                                 cfg.get("photo_owner", ""), cfg.get("on_this_day", True)), [])
    if not items:
        return []
    import random
    rnd = random.Random(int(time.time() // 3600))          # (a different selection every hour, the same for every screen)
    pick = rnd.sample(items, min(30, len(items)))
    out = []
    today = time.strftime("%m-%d")
    for iid, taken in pick:
        sl = _slot("photo", str(iid))
        slots[sl] = {"kind": "photo", "item": iid, "owner": cfg.get("photo_owner", "")}
        year = (taken or "")[:4]
        when = f"{int(time.strftime('%Y')) - int(year)} years ago today" if year.isdigit() and (taken or "")[5:10] == today and year < time.strftime("%Y") else (taken or "")[:10]
        out.append({"pic": f"art/{sl}", "when": when.replace("1 years", "1 year")})
    return out


def parse_recent(items: list, limit: int = 8) -> list[dict]:
    """Jellyfin's newest items -> one entry per film or series (pure; unit tested)."""
    out, seen = [], set()
    for it in items or []:
        if it.get("Type") == "Episode":
            key, title, poster = "s:" + str(it.get("SeriesId") or it.get("SeriesName")), it.get("SeriesName") or "", it.get("SeriesId") or it.get("Id")
            sub = "new episode"
        else:
            key, title, poster = "i:" + str(it.get("Id")), it.get("Name") or "", it.get("Id")
            sub = str(it.get("ProductionYear") or "")
        if not title or key in seen:
            continue
        seen.add(key)
        out.append({"title": title, "sub": sub, "_poster": str(poster or "")})
        if len(out) >= limit:
            break
    return out


def _recent_from_jellyfin(cfg: dict) -> list[dict]:
    if DEV:
        return parse_recent([{"Id": "r1", "Name": "Night Train", "Type": "Movie", "ProductionYear": 2025},
                             {"Id": "e1", "SeriesId": "s1", "SeriesName": "Harbour Lights", "Type": "Episode"},
                             {"Id": "e2", "SeriesId": "s1", "SeriesName": "Harbour Lights", "Type": "Episode"},
                             {"Id": "r2", "Name": "The Quiet Field", "Type": "Movie", "ProductionYear": 2024},
                             {"Id": "r3", "Name": "Paper Boats", "Type": "Movie", "ProductionYear": 2023}])
    if not cfg.get("jellyfin_key"):
        return []
    body, _ = _jf_get(cfg, "/Items?SortBy=DateCreated&SortOrder=Descending&IncludeItemTypes=Movie,Episode&Recursive=true"
                           "&Limit=40&Fields=ProductionYear&EnableImages=false", 2_000_000)
    return parse_recent(json.loads(body).get("Items") or [])


def recent(cfg: dict, slots: dict) -> list[dict]:
    if not cfg.get("recent"):
        return []
    out = []
    for it in _cached("recent", 600, lambda: _recent_from_jellyfin(cfg), []) or []:
        pub = {k: v for k, v in it.items() if not k.startswith("_")}
        if it.get("_poster"):
            sl = _slot("poster", it["_poster"])
            slots[sl] = {"kind": "poster", "item": it["_poster"]}
            pub["poster"] = f"art/{sl}"
        out.append(pub)
    return out


# ---------- graphs, power, outlook ----------

def _graphs() -> dict:
    """The last 24 hours, about 48 points per figure (for the tiles' small graphs)."""
    from . import metrics
    if DEV:
        import math
        return {f: [round(30 + 20 * math.sin(i / 6 + n), 1) for i in range(48)] for n, f in enumerate(("cpu", "mem", "temp", "rx", "tx"))}
    db = metrics.connect()
    try:
        q = metrics.query(db, "24h", int(time.time()))
    finally:
        db.close()
    out = {}
    for f in ("cpu", "mem", "temp", "rx", "tx"):
        pts = q.get(f) or []
        step = max(1, len(pts) // 48)
        out[f] = [None if not any(x is not None for x in pts[i:i + step]) else
                  round(sum(x for x in pts[i:i + step] if x is not None) / sum(x is not None for x in pts[i:i + step]), 2)
                  for i in range(0, len(pts), step)][-48:]
    return out


def _power() -> dict | None:
    from . import energy, ups
    out = {}
    if DEV:
        out = {"watts": 46.2, "cost_month": 9.84, "currency": "$"}
    else:
        cfg = energy.load()
        with energy._lock:
            db = energy.connect()
            try:
                sm = energy.summary(db, cfg, time.time())
            finally:
                db.close()
        if sm.get("now") and time.time() - (sm["now"].get("time") or 0) < 600:
            out = {"watts": sm["now"]["watts"], "cost_month": sm["cost_month"] if cfg.get("price") else None, "currency": cfg.get("currency", "$")}
    u = ups.status() if not DEV else {"enabled": True, "connected": True, "charge": 100, "runtime": 2400, "on_battery": False, "status": "On mains power"}
    if u.get("enabled"):
        out["ups"] = {"connected": bool(u.get("connected")), "charge": u.get("charge"), "runtime": u.get("runtime"),
                      "on_battery": bool(u.get("on_battery")), "low": bool(u.get("low_battery")), "status": u.get("status", "")}
    return out or None


def _outlook() -> dict:
    """Volume name -> days until full (only volumes that are filling up)."""
    from . import forecast
    if DEV:
        return {"Volume 1": 163, "Volume 2": None}
    return {v["name"]: v.get("days_left") for v in forecast.volume_forecasts()}


def _downloads() -> list[dict]:
    from . import downloads
    if DEV:
        return [{"name": "debian-13.2-amd64-netinst.iso", "progress": 63.0, "speed": 4.2e6, "eta": 95}]
    if not downloads.installed():
        return []
    out = []
    for d in downloads.rpc("aria2.tellActive", ["gid", "totalLength", "completedLength", "downloadSpeed", "files", "bittorrent"]):
        total, done, speed = int(d.get("totalLength") or 0), int(d.get("completedLength") or 0), int(d.get("downloadSpeed") or 0)
        name = ((d.get("bittorrent") or {}).get("info") or {}).get("name") or \
            os.path.basename(((d.get("files") or [{}])[0]).get("path") or "") or "download"
        out.append({"name": name, "progress": round(done * 100 / total, 1) if total else None, "speed": speed,
                    "eta": int((total - done) / speed) if speed and total else None})
    return out[:6]


def _jobs() -> list[dict]:
    from .archive import JOBS
    out = []
    for j in list(JOBS.values()):
        if j.get("state") in ("done", "failed", "stopped"):
            continue
        verb = {"extract": "Extracting", "compress": "Compressing"}.get(j.get("kind"), "Moving" if j.get("move") else "Copying")
        out.append({"what": verb, "name": j.get("name") or j.get("label") or "", "progress": j.get("percent")})
    return out[:6]


def _backups() -> list[dict]:
    from . import backup
    out = []
    for t in backup.load_tasks():
        s = backup.read_status(t["id"])
        out.append({"name": t.get("name", ""), "state": s.get("state", "never"), "when": s.get("finished") or s.get("started")})
    if DEV and not out:
        now = time.time()
        out = [{"name": "Photos to USB drive", "state": "success", "when": now - 3 * 3600},
               {"name": "Documents offsite", "state": "success", "when": now - 9 * 3600},
               {"name": "VMware nightly", "state": "warning", "when": now - 14 * 3600}]
    return out[:8]


def _security(show_users: bool, conns: dict) -> dict:
    from . import logcenter, shield
    day = time.time() - 86400
    ev = [e for e in logcenter._auth_events() if e.get("time", 0) >= day]
    failed = [e for e in ev if e.get("event") in ("failed", "2fa-failed", "blocked", "locked")]
    by_ip: dict[str, int] = {}
    for e in failed:
        by_ip[e.get("ip", "")] = by_ip.get(e.get("ip", ""), 0) + 1
    flags = list(conns.get("flags", []))
    noisy = [ip for ip, n in by_ip.items() if n >= 5]
    if noisy:
        flags.append({"level": "warning", "text": f"many failed sign-ins from {', '.join(noisy[:3])}"})
    if any(i.get("status") == "open" for i in shield.incidents()):
        flags.insert(0, {"level": "critical", "text": "ransomware shield stopped a writer - open Protection to look"})
    return {"failed_24h": len(failed), "signins_24h": sum(e.get("event") == "login" for e in ev), "flags": flags,
            "verdict": "alert" if any(f["level"] == "critical" for f in flags) else "check" if any(f["level"] == "warning" for f in flags) else "ok"}


def snapshot(cfg: dict) -> dict:
    with _lock:
        if _cache["v"] and time.time() - _cache["t"] < 4:      # (several screens, one look)
            return _cache["v"]
    import socket
    from . import connections
    conns = _safe(lambda: connections.current(), {"devices": [], "counts": {}, "flags": []})
    devices = [{"device": d["device"], "protocols": d["protocols"], "new": d["new"], "outside": d["outside"],
                **({"users": d["users"]} if cfg["show_users"] else {})} for d in conns["devices"]]
    slots: dict = {}
    vols = _safe(_volumes, [])
    days_left = _cached("outlook", 600, _outlook, {}) or {}
    for x in vols:
        x["full_in_days"] = days_left.get(x["name"])
    v = {"name": cfg.get("title") or socket.gethostname(), "time": int(time.time()), "health": _safe(_health, {"status": "unknown", "issues": []}),
         "load": _safe(_load_now, {}), "volumes": vols, "jellyfin": _safe(lambda: add_media(_jellyfin(cfg), cfg, slots)),
         "recent": _safe(lambda: recent(cfg, slots), []), "cameras": _safe(lambda: cameras(cfg, slots), []),
         "photos": _safe(lambda: photo_frame(cfg, slots), []),
         "graphs": _cached("graphs", 60, _graphs, {}) if cfg.get("graphs") else {}, "power": _cached("power", 30, _power),
         "livetv": _cached("livetv", 30, _livetv),
         "screen": {k: cfg.get(k) for k in ("takeover", "dim", "dim_from", "dim_to")},
         "downloads": _safe(_downloads, []), "jobs": _safe(_jobs, []), "backups": _safe(_backups, []),
         "devices": devices, "counts": conns.get("counts", {}), "security": _safe(lambda: _security(cfg["show_users"], conns), {"flags": [], "verdict": "ok"})}
    _commit(slots)
    with _lock:
        _cache.update(t=time.time(), v=v)
    return v


def _livetv():
    from . import livetv
    return livetv.wall_info()


# ---------- the page's own little server ----------

def allowed(ip: str, cfg: dict) -> bool:
    """Local network only (unless switched off): private, loopback, link-local and Tailscale addresses."""
    from .connections import is_local
    return not cfg.get("lan_only", True) or is_local(ip)


def _check(request: Request, k: str) -> dict:
    cfg = load()
    if not cfg["enabled"] or not cfg["token"] or not hmac.compare_digest(k.encode(), cfg["token"].encode()):
        raise HTTPException(404, "not found")
    if not allowed(request.client.host if request.client else "", cfg):
        raise HTTPException(403, "the wall display only answers on the local network")
    return cfg


wall_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:"}


@wall_app.get("/")
def wall_page(request: Request, k: str = ""):
    _check(request, k)
    return FileResponse(PAGE, media_type="text/html", headers=HEADERS)


@wall_app.get("/data")
def wall_data(request: Request, k: str = ""):
    cfg = _check(request, k)
    return JSONResponse(snapshot(cfg), headers=HEADERS)


@wall_app.get("/art/{slot}")
def wall_art(slot: str, request: Request, k: str = ""):
    cfg = _check(request, k)
    if not re.fullmatch(r"[0-9a-f]{20}", slot):
        raise HTTPException(404, "not found")
    data, ctype = media(cfg, slot)
    return Response(data, media_type=ctype, headers={**HEADERS, "Cache-Control": "private, max-age=600"})


def port_free(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


_booted = False


def boot() -> None:
    """At web service start (its startup hook runs once per port it serves - start the page only once)."""
    global _booted
    if not _booted:
        _booted = True
        start()


def start() -> None:
    """Start (or restart, after a change of port) the page's server in the web service."""
    global _server
    stop()
    cfg = load()
    if not cfg["enabled"] or os.environ.get("CYN_NO_WALL"):
        return
    import uvicorn
    class _Config(uvicorn.Config):
        def configure_logging(self) -> None:
            pass        # (uvicorn's logging setup is process-wide: it would switch off the web interface's own log)
    from uvicorn.protocols.http.h11_impl import H11Protocol
    lan_only = cfg["lan_only"]

    class _Quiet(H11Protocol):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.access_log = False      # (no access log: the link holds the key)

        def connection_made(self, transport):
            peer = (transport.get_extra_info("peername") or ("",))[0]
            if not allowed(str(peer), {"lan_only": lan_only}):
                transport.close()        # (outside the local network: not even a request is read)
                return
            super().connection_made(transport)
            # a connection that hasn't sent a whole request within 10 s is closed (no holding sockets open)
            self.loop.call_later(10, lambda: self.cycle is None and not self.transport.is_closing() and self.transport.close())
    server = uvicorn.Server(_Config(wall_app, host=os.environ.get("CYN_BIND", "0.0.0.0"), port=int(cfg["port"]),
                                    log_config=None, http=_Quiet, proxy_headers=False, limit_concurrency=64,
                                    timeout_keep_alive=15))
    th = threading.Thread(target=server.run, name="wall-display", daemon=True)
    _server = (server, th)
    th.start()


def stop() -> None:
    global _server
    if _server:
        server, th = _server
        server.should_exit = True
        th.join(10)                                               # (the port is free again once it has stopped)
        _server = None


# ---------- settings (admins, in the main web interface) ----------

class Wall(BaseModel):
    enabled: bool = False
    port: int = Field(8090, ge=1024, le=65535)
    lan_only: bool = True
    show_users: bool = False
    title: str = Field("", max_length=60)
    jellyfin_url: str = Field("http://127.0.0.1:8096", max_length=300)
    jellyfin_key: str | None = Field(None, max_length=200)     # None: keep the stored key
    posters: bool = True
    frames: bool = False
    frames_max_rating: str = Field("", pattern=r"^(|pg13|pg|g)$")
    frames_hide_users: list[str] = Field([], max_length=50)
    recent: bool = True
    cameras: bool = False
    camera_ids: list[str] = Field([], max_length=64)
    photo_frame: bool = False
    photo_albums: list[int] = Field([], max_length=50)
    on_this_day: bool = True
    takeover: bool = True
    dim: bool = False
    dim_from: str = Field("23:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    dim_to: str = Field("07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    graphs: bool = True


def _public(cfg: dict) -> dict:
    return {**{k: v for k, v in cfg.items() if k not in ("jellyfin_key", "token")}, "has_jellyfin_key": bool(cfg["jellyfin_key"]),
            "path": f"/?k={cfg['token']}" if cfg["token"] else ""}


@router.get("")
def get_wall(_=Depends(require_admin)):
    return _public(load())


@router.put("")
def put_wall(body: Wall, user=Depends(require_admin)):
    cfg = load()
    new = body.model_dump()
    new["camera_ids"] = sorted({c for c in new["camera_ids"] if re.fullmatch(r"[a-z0-9]{8}", c)})
    new["photo_albums"] = sorted(set(new["photo_albums"]))
    if new["photo_albums"] == sorted(cfg.get("photo_albums") or []):
        new["photo_owner"] = cfg.get("photo_owner", "")
    else:                       # (albums are personal: only the administrator saving may choose their own)
        owner = (user or {}).get("user", "")
        new["photo_owner"] = owner
        if new["photo_albums"]:
            from . import photos
            own = {a["id"] for a in photos.albums({"user": owner, "admin": True})}
            if not set(new["photo_albums"]) <= own:
                raise HTTPException(400, "choose from your own albums in Photos")
    if new["jellyfin_key"] is None:
        new["jellyfin_key"] = cfg["jellyfin_key"]
    u = urllib.parse.urlparse(new["jellyfin_url"].strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise HTTPException(400, "the Jellyfin address must start with http:// or https://")
    new["jellyfin_url"] = new["jellyfin_url"].strip()
    new["frames_hide_users"] = sorted({u.strip()[:100] for u in new["frames_hide_users"] if u.strip()}, key=str.lower)
    if new["enabled"] and not (cfg["enabled"] and cfg["port"] == new["port"]) and not port_free(new["port"]):
        raise HTTPException(400, f"port {new['port']} is already used by something else on the NAS - choose another")
    new["token"] = cfg["token"] or secrets.token_urlsafe(18)
    _save(new)
    _cache["v"] = None
    with _img_lock:
        _slots.clear()
        _imgs.clear()
    _slow.clear()
    start()
    return _public(new)


@router.post("/new-link")
def new_link(_=Depends(require_admin)):
    cfg = load()
    cfg["token"] = secrets.token_urlsafe(18)                     # (screens with the old link stop showing anything)
    _save(cfg)
    return _public(cfg)


@router.get("/preview")
def preview(_=Depends(require_admin)):
    return snapshot(load())
