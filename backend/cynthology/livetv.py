"""Live TV: antenna TV through HDHomeRun network tuners, and free streaming channels, watched in Jellyfin.

Jellyfin is the player (on TVs, phones, the browser): it shows the guide, plays the channels and records. This
module does the part around it that is otherwise fiddly:

- finds HDHomeRun tuners on the local network (their UDP discovery on port 65001, then the tuner's own
  discover.json), or takes one by address;
- shows each tuner's channels (lineup.json) - including which ones are encrypted (ATSC 3.0 stations under A3SA
  DRM: only certified apps can play those, Jellyfin can't, so they are marked instead of silently failing) - what
  each tuner is doing right now with its signal (status.json), and runs a channel scan (lineup.post);
- free streaming channels: an M3U playlist and its XMLTV guide, added to Jellyfin as a second tuner;
- sets Jellyfin up: the tuners, the guide for the playlists, and a "tv-recordings" shared folder it records into
  (added to the Jellyfin app's folders; Jellyfin restarts once for that);
- what is recording now and next (for this page and the TV wall display).

Talking to a tuner: plain HTTP to its address, which must be on the local network (private / link-local
addresses only), never following redirects, with size limits. Talking to Jellyfin: its API key, as for the wall
display (the same key works; the wall's is used when this page has none).
"""
import ipaddress
import json
import os
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/livetv", tags=["livetv"])
CONF = os.path.join(STATE_DIR, "livetv.json")
DEFAULTS = {"tuners": [], "playlists": [], "jellyfin_url": "", "jellyfin_key": "", "share": "tv-recordings", "wall": True}
REC_INSIDE = "/media/recordings"      # where the recordings folder appears inside the Jellyfin container
DISCOVER_PORT = 65001
ALLOW_LOOPBACK = False                # (tests: a pretend tuner on 127.0.0.1)
_lock = threading.Lock()
_cache: dict = {}


def load() -> dict:
    try:
        with open(CONF) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return {**DEFAULTS, "tuners": [], "playlists": []}


def _save(cfg: dict) -> None:
    tmp = CONF + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, CONF)
    _cache.clear()


# ---------- HDHomeRun: discovery (UDP) ----------
# The packet format of libhdhomerun: type (2 bytes), length (2), tags (tag, length, value), then a CRC-32 of all
# that, little-endian. A discover request asks "any tuner, any id"; the reply carries the device id and its web
# address (tag 0x2A).
T_DISCOVER_REQ, T_DISCOVER_RPY = 0x0002, 0x0003
TAG_DEVICE_TYPE, TAG_DEVICE_ID, TAG_TUNER_COUNT, TAG_BASE_URL = 0x01, 0x02, 0x10, 0x2A
TYPE_TUNER, WILDCARD = 0x00000001, 0xFFFFFFFF


def _tag(tag: int, value: bytes) -> bytes:
    n = len(value)
    return bytes([tag]) + (bytes([n]) if n < 128 else bytes([(n & 0x7F) | 0x80, n >> 7])) + value


def packet(ptype: int, payload: bytes) -> bytes:
    body = struct.pack(">HH", ptype, len(payload)) + payload
    return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)


def discover_request() -> bytes:
    return packet(T_DISCOVER_REQ, _tag(TAG_DEVICE_TYPE, struct.pack(">I", TYPE_TUNER)) + _tag(TAG_DEVICE_ID, struct.pack(">I", WILDCARD)))


def parse_reply(data: bytes) -> dict | None:
    """A discover reply -> {"id", "tuners", "url"}; None for anything else (or a bad checksum)."""
    if len(data) < 8:
        return None
    body, crc = data[:-4], struct.unpack("<I", data[-4:])[0]
    if zlib.crc32(body) & 0xFFFFFFFF != crc:
        return None
    ptype, n = struct.unpack(">HH", body[:4])
    if ptype != T_DISCOVER_RPY or n != len(body) - 4:
        return None
    out: dict = {}
    i, p = 0, body[4:]
    while i + 2 <= len(p):
        tag, ln = p[i], p[i + 1]
        i += 2
        if ln & 0x80:
            if i >= len(p):
                return None
            ln = (ln & 0x7F) | (p[i] << 7)
            i += 1
        val = p[i:i + ln]
        if len(val) != ln:
            return None
        i += ln
        if tag == TAG_DEVICE_ID and ln == 4:
            out["id"] = f"{struct.unpack('>I', val)[0]:08X}"
        elif tag == TAG_TUNER_COUNT and ln == 1:
            out["tuners"] = val[0]
        elif tag == TAG_BASE_URL:
            out["url"] = val.decode("ascii", "replace")
        elif tag == TAG_DEVICE_TYPE and ln == 4 and struct.unpack(">I", val)[0] != TYPE_TUNER:
            return None          # (an HDHomeRun storage box, not a tuner)
    return out if out.get("id") else None


def _broadcasts() -> list[str]:
    out = []
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            if a.family == socket.AF_INET and a.broadcast and not a.address.startswith("127."):
                out.append(a.broadcast)
    return sorted(set(out)) or ["255.255.255.255"]


def discover(wait: float = 1.5) -> list[dict]:
    """Tuners answering on the local network, each confirmed with its discover.json."""
    if DEV:
        return [_dev_info()]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    found: dict[str, dict] = {}
    try:
        s.bind(("", 0))
        for b in _broadcasts():
            try:
                s.sendto(discover_request(), (b, DISCOVER_PORT))
            except OSError:
                pass
        end = time.time() + wait
        while (left := end - time.time()) > 0:
            s.settimeout(left)
            try:
                data, (ip, _) = s.recvfrom(2048)
            except (socket.timeout, OSError):
                break
            r = parse_reply(data)
            if r:
                found.setdefault(r["id"], {**r, "url": r.get("url") or f"http://{ip}", "ip": ip})
    finally:
        s.close()
    out = []
    for r in found.values():
        try:
            out.append(device_info(r["url"]))
        except (ValueError, OSError):
            continue
    return out


# ---------- HDHomeRun: its web API ----------

class _Refuse(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        raise urllib.error.URLError("redirected - not following")


_OPENER = urllib.request.build_opener(_Refuse)


def tuner_url(text: str) -> str:
    """'192.168.1.50' or 'http://192.168.1.50:80/' -> 'http://192.168.1.50:80'; only local-network addresses."""
    text = (text or "").strip()
    if not text:
        raise ValueError("enter the tuner's address")
    if "://" not in text:
        text = "http://" + text
    u = urllib.parse.urlparse(text)
    if u.scheme != "http" or not u.hostname or u.username or u.password:
        raise ValueError("a tuner's address looks like 192.168.1.50")
    try:
        port = u.port
    except ValueError:
        raise ValueError("that port isn't a number")
    host = u.hostname
    try:
        infos = socket.getaddrinfo(host, port or 80, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ValueError(f"can't find {host} on the network")
    for *_, sa in infos:
        ip = ipaddress.ip_address(sa[0].split("%")[0])
        local = (ip.is_private or ip.is_link_local) and not ip.is_loopback and not ip.is_unspecified
        if not (local or (ALLOW_LOOPBACK and ip.is_loopback)):
            raise ValueError("only tuners on the local network")
    netloc = f"[{host}]" if ":" in host else host
    return f"http://{netloc}" + (f":{port}" if port else "")


def _get(url: str, limit: int = 2_000_000, method: str = "GET", timeout: float = 5):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": "Cynthology"})
    with _OPENER.open(req, timeout=timeout) as r:
        body = r.read(limit + 1)
    if len(body) > limit:
        raise ValueError("the tuner answered with too much")
    return json.loads(body) if body.strip() else None


def device_info(url: str) -> dict:
    if DEV:
        return _dev_info()
    base = tuner_url(url)
    d = _get(base + "/discover.json", 100_000)
    if not isinstance(d, dict) or not d.get("DeviceID"):
        raise ValueError("that address doesn't answer like an HDHomeRun tuner")
    model = str(d.get("ModelNumber", ""))[:40]
    return {"id": re.sub(r"[^0-9A-Fa-f]", "", str(d["DeviceID"]))[:8].upper(),
            "name": str(d.get("FriendlyName") or "HDHomeRun")[:60], "model": model,
            "firmware": str(d.get("FirmwareVersion", ""))[:40], "tuners": int(d.get("TunerCount") or 0),
            "url": base, "atsc3": "4K" in model.upper() or "ATSC3" in str(d.get("FirmwareName", "")).upper()}


def parse_lineup(rows) -> list[dict]:
    out = []
    for c in rows if isinstance(rows, list) else []:
        if not isinstance(c, dict) or not c.get("GuideNumber"):
            continue
        out.append({"number": str(c["GuideNumber"])[:12], "name": str(c.get("GuideName", ""))[:60],
                    "hd": bool(c.get("HD")), "video": str(c.get("VideoCodec", ""))[:12], "audio": str(c.get("AudioCodec", ""))[:12],
                    "drm": bool(c.get("DRM")), "favorite": bool(c.get("Favorite")),
                    "atsc3": bool(c.get("ATSC3")) or str(c.get("VideoCodec", "")).upper() in ("HEVC", "H265")})

    def key(c):
        parts = re.split(r"[.\-]", c["number"])
        return [int(p) if p.isdigit() else 0 for p in parts]
    return sorted(out, key=key)


def lineup(url: str) -> list[dict]:
    if DEV:
        return parse_lineup(_DEV_LINEUP)
    return parse_lineup(_get(tuner_url(url) + "/lineup.json", 4_000_000))


def parse_status(rows) -> list[dict]:
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not str(r.get("Resource", "")).startswith("tuner"):
            continue
        busy = bool(r.get("VctNumber") or r.get("Frequency"))
        out.append({"tuner": str(r["Resource"])[:10], "busy": busy,
                    "channel": f"{r.get('VctNumber', '')} {r.get('VctName', '')}".strip()[:60] if busy else "",
                    "strength": r.get("SignalStrengthPercent"), "quality": r.get("SignalQualityPercent"),
                    "symbols": r.get("SymbolQualityPercent"), "client": str(r.get("TargetIP", ""))[:45]})
    return out


def status(url: str) -> list[dict]:
    if DEV:
        return parse_status(_DEV_STATUS)
    return parse_status(_get(tuner_url(url) + "/status.json", 200_000, timeout=3))


def scan_state(url: str) -> dict:
    if DEV:
        return {"scanning": False, "progress": 0, "found": 0, "possible": True, "source": "Antenna", "sources": ["Antenna", "Cable"]}
    d = _get(tuner_url(url) + "/lineup_status.json", 100_000, timeout=3) or {}
    return {"scanning": bool(d.get("ScanInProgress")), "progress": int(d.get("Progress") or 0), "found": int(d.get("Found") or 0),
            "possible": bool(d.get("ScanPossible", 1)), "source": str(d.get("Source", ""))[:20],
            "sources": [str(s)[:20] for s in d.get("SourceList") or []][:5]}


def start_scan(url: str, source: str) -> None:
    if DEV:
        return
    st = scan_state(url)
    if st["sources"] and source not in st["sources"]:
        raise ValueError("choose one of the tuner's sources")
    _get(tuner_url(url) + "/lineup.post?scan=start&source=" + urllib.parse.quote(source), 100_000, method="POST")


# ---------- Jellyfin ----------

def _jf_conf(cfg: dict) -> tuple[str, str]:
    from . import wall
    w = wall.load()
    url = (cfg.get("jellyfin_url") or w.get("jellyfin_url") or "http://127.0.0.1:8096").rstrip("/")
    return url, cfg.get("jellyfin_key") or w.get("jellyfin_key") or ""


def _jf(cfg: dict, path: str, body=None, method: str | None = None, limit: int = 4_000_000):
    url, key = _jf_conf(cfg)
    if not key:
        raise ValueError("no Jellyfin API key yet")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url + path, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Authorization": f'MediaBrowser Token="{key}"', "Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=10) as r:      # (https: certificate checked as usual)
            out = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise ValueError("Jellyfin refused the API key" if e.code in (401, 403) else f"Jellyfin answered {e.code}")
    if len(out) > limit:
        raise ValueError("Jellyfin answered with too much")
    return json.loads(out) if out.strip() else None


def _same_tuner(a: str, b: str) -> bool:
    pa, pb = urllib.parse.urlparse(a if "://" in a else "http://" + a), urllib.parse.urlparse(b if "://" in b else "http://" + b)
    return (pa.hostname or "").lower() == (pb.hostname or "").lower() and (pa.port or 80) == (pb.port or 80)


def jellyfin_state(cfg: dict) -> dict:
    """What Jellyfin has of all this: which tuners and guides, where it records, hardware transcoding."""
    if DEV:
        return dict(_dev_jf, connected=True)
    lt = _jf(cfg, "/System/Configuration/livetv") or {}
    try:
        enc = _jf(cfg, "/System/Configuration/encoding") or {}
    except ValueError:
        enc = {}
    hosts = lt.get("TunerHosts") or []
    prov = lt.get("ListingProviders") or []
    return {"connected": True,
            "tuners": [{"id": t.get("Id"), "type": t.get("Type"), "url": t.get("Url"), "name": t.get("FriendlyName") or ""} for t in hosts],
            "guides": [{"id": p.get("Id"), "type": p.get("Type"), "path": p.get("Path") or "", "lineup": p.get("ListingsId") or ""} for p in prov],
            "recording_path": lt.get("RecordingPath") or "",
            "hw": (enc.get("HardwareAccelerationType") or "none").lower()}


def _has_tuner(js: dict, kind: str, url: str) -> bool:
    return any(t["type"] == kind and t["url"] and (_same_tuner(t["url"], url) if kind == "hdhomerun" else t["url"] == url) for t in js["tuners"])


def _apply_jellyfin(cfg: dict) -> list[str]:
    """Add what's missing to Jellyfin (never removes anything there). Returns what was done."""
    done = []
    js = jellyfin_state(cfg)
    if DEV:
        for t in cfg["tuners"]:
            if not _has_tuner(js, "hdhomerun", t["url"]):
                _dev_jf["tuners"].append({"id": t["id"], "type": "hdhomerun", "url": t["url"], "name": t["name"]})
                done.append(f"added the tuner {t['name']}")
        for p in cfg["playlists"]:
            if not _has_tuner(js, "m3u", p["m3u"]):
                _dev_jf["tuners"].append({"id": "pl" + str(len(_dev_jf["tuners"])), "type": "m3u", "url": p["m3u"], "name": p["name"]})
                done.append(f"added the channels {p['name']}")
            if p.get("xmltv") and not any(g["path"] == p["xmltv"] for g in _dev_jf["guides"]):
                _dev_jf["guides"].append({"id": "g" + str(len(_dev_jf["guides"])), "type": "xmltv", "path": p["xmltv"], "lineup": ""})
                done.append(f"added the guide for {p['name']}")
        if _dev_jf["recording_path"] != REC_INSIDE:
            _dev_jf["recording_path"] = REC_INSIDE
            done.append("recordings go to the tv-recordings folder")
        return done
    for t in cfg["tuners"]:
        if not _has_tuner(js, "hdhomerun", t["url"]):
            _jf(cfg, "/LiveTv/TunerHosts", {"Type": "hdhomerun", "Url": t["url"], "FriendlyName": t["name"],
                                            "ImportFavoritesOnly": False, "AllowHWTranscoding": False, "TunerCount": t.get("tuners") or 0})
            done.append(f"added the tuner {t['name']}")
    for p in cfg["playlists"]:
        tid = next((t["id"] for t in js["tuners"] if t["type"] == "m3u" and t["url"] == p["m3u"]), None)
        if not tid:
            r = _jf(cfg, "/LiveTv/TunerHosts", {"Type": "m3u", "Url": p["m3u"], "FriendlyName": p["name"], "ImportFavoritesOnly": False}) or {}
            tid = r.get("Id")
            done.append(f"added the channels {p['name']}")
        if p.get("xmltv") and not any(g["type"] == "xmltv" and g["path"] == p["xmltv"] for g in js["guides"]):
            info = {"Type": "xmltv", "Path": p["xmltv"], "EnableAllTuners": not tid, "EnabledTuners": [tid] if tid else []}
            _jf(cfg, "/LiveTv/ListingProviders?validateListings=false&validateLogin=false", info)
            done.append(f"added the guide for {p['name']}")
    lt = _jf(cfg, "/System/Configuration/livetv") or {}
    if lt.get("RecordingPath") != REC_INSIDE:
        lt["RecordingPath"] = REC_INSIDE
        _jf(cfg, "/System/Configuration/livetv", lt)
        done.append("recordings go to the tv-recordings folder")
    return done


def _remove_from_jellyfin(cfg: dict, kind: str, url: str) -> None:
    if DEV:
        _dev_jf["tuners"] = [t for t in _dev_jf["tuners"] if not (t["type"] == kind and t["url"] == url)]
        return
    for t in jellyfin_state(cfg)["tuners"]:
        if t["type"] == kind and t["id"] and (_same_tuner(t["url"] or "", url) if kind == "hdhomerun" else t["url"] == url):
            _jf(cfg, "/LiveTv/TunerHosts?id=" + urllib.parse.quote(t["id"]), method="DELETE")


# ---------- the recordings folder inside the Jellyfin app ----------

_VOL_LINE = re.compile(r"^([ \t]*)-[ \t]*['\"]?(/[^:'\"\n]+):(/[^:'\"\n]+?)(?::r[ow])?['\"]?[ \t]*$", re.M)


def add_recordings_volume(text: str, host: str) -> str | None:
    """Jellyfin's compose.yaml with the recordings folder added (writable), or None when it's already there.
    The new line goes after the last folder line, with the same indentation."""
    if not re.fullmatch(r"/[A-Za-z0-9._/ -]+", host):
        raise ValueError("unexpected folder path")
    lines = list(_VOL_LINE.finditer(text))
    for m in lines:
        if m.group(3).rstrip("/") == REC_INSIDE:
            return None
    if not lines:
        raise ValueError("can't find the app's folders in its compose file - add the folder in Container Manager")
    last = lines[-1]
    return text[:last.end()] + f"\n{last.group(1)}- {host}:{REC_INSIDE}" + text[last.end():]


def _jellyfin_dir() -> str:
    from . import apps
    if DEV:
        return ""
    d = apps._app_dir("jellyfin")
    return d if d and os.path.isfile(os.path.join(d, "compose.yaml")) else ""


def recordings_mounted() -> bool | None:
    """True / False; None when Jellyfin isn't a Cynthology app (installed another way)."""
    if DEV:
        return _dev_jf.get("mounted", False)
    d = _jellyfin_dir()
    if not d:
        return None
    try:
        text = open(os.path.join(d, "compose.yaml")).read()
    except OSError:
        return None
    return any(m.group(3).rstrip("/") == REC_INSIDE for m in _VOL_LINE.finditer(text))


def _mount_recordings(cfg: dict) -> str | None:
    """Give the Jellyfin app the recordings folder; returns the restart job, or None when nothing to do."""
    from . import apps
    from . import containers as ct
    from . import shares as shares_mod
    from .util import write_atomic
    if DEV:
        _dev_jf["mounted"] = True
        return None
    d = _jellyfin_dir()
    if not d:
        return None
    host = shares_mod.ensure_share(cfg["share"], [], "TV recordings (Live TV, recorded by Jellyfin)")
    path = os.path.join(d, "compose.yaml")
    new = add_recordings_volume(open(path).read(), host)
    if new is None:
        return None
    write_atomic(path, new)
    return ct.start_job("Live TV: give Jellyfin the recordings folder", ["docker", "compose", "-p", apps.project("jellyfin"), "up", "-d"], cwd=d)


# ---------- recording now / next ----------

def _ticks(s: str | None) -> float | None:
    """Jellyfin's dates ('2026-12-08T20:00:00.0000000Z', UTC) -> a timestamp."""
    if not s:
        return None
    from datetime import datetime, timezone
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?", s.strip())
    if not m:
        return None
    try:
        d = datetime.fromisoformat(m.group(1) + (m.group(3) if m.group(3) and m.group(3) != "Z" else "+00:00"))
    except ValueError:
        return None
    return d.astimezone(timezone.utc).timestamp() + (int((m.group(2) or "0")[:6].ljust(6, "0")) / 1e6)


def parse_timers(rows: list, now: float) -> dict:
    rec, nxt = [], []
    for t in rows if isinstance(rows, list) else []:
        if not isinstance(t, dict):
            continue
        start, end = _ticks(t.get("StartDate")), _ticks(t.get("EndDate"))
        if start is None or end is None or end < now:
            continue
        item = {"title": str(t.get("Name") or (t.get("ProgramInfo") or {}).get("Name") or "")[:100],
                "channel": str(t.get("ChannelName") or "")[:60], "start": int(start), "end": int(end)}
        (rec if start <= now or t.get("Status") == "InProgress" else nxt).append(item)
    nxt.sort(key=lambda x: x["start"])
    return {"recording": rec, "next": nxt[:5]}


def schedule(cfg: dict | None = None) -> dict:
    """What Jellyfin is recording now and will record next (cached for a minute)."""
    cfg = cfg or load()
    hit = _cache.get("schedule")
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    now = time.time()
    if DEV:
        out = {"recording": [{"title": "Evening News", "channel": "4.1 WTVJ", "start": int(now - 600), "end": int(now + 1200)}],
               "next": [{"title": "Jeopardy!", "channel": "10.1 WPLG", "start": int(now + 3600), "end": int(now + 5400)}]}
    else:
        out = parse_timers((_jf(cfg, "/LiveTv/Timers") or {}).get("Items") or [], now)
    _cache["schedule"] = (time.time(), out)
    return out


def wall_info() -> dict | None:
    """For the TV wall display: recordings now and next, and how many tuners are busy. None when Live TV isn't
    set up (or switched off for the wall)."""
    cfg = load()
    if not cfg["wall"] or not (cfg["tuners"] or cfg["playlists"]):
        return None
    out: dict = {"recording": [], "next": []}
    try:
        out.update(schedule(cfg))
    except (ValueError, OSError):
        pass
    busy = total = 0
    for t in cfg["tuners"]:
        try:
            st = status(t["url"])
            busy += sum(1 for s in st if s["busy"])
            total += len(st)
        except (ValueError, OSError):
            total += t.get("tuners") or 0
    out["tuners_busy"], out["tuners_total"] = busy, total
    return out


# ---------- API ----------

def _tuner_view(t: dict) -> dict:
    v = {**t, "online": False, "channels": 0, "encrypted": 0, "hd": 0, "status": [], "scan": None}
    try:
        info = device_info(t["url"])
        v.update(online=True, firmware=info["firmware"], tuners=info["tuners"], model=info["model"], atsc3=info["atsc3"])
        ch = lineup(t["url"])
        v.update(channels=len(ch), encrypted=sum(c["drm"] for c in ch), hd=sum(c["hd"] for c in ch))
        try:
            v["status"] = status(t["url"])
        except (ValueError, OSError):
            pass
        try:
            v["scan"] = scan_state(t["url"])
        except (ValueError, OSError):
            pass
    except (ValueError, OSError) as e:
        v["error"] = str(e)[:200] if isinstance(e, ValueError) else "not answering"
    return v


@router.get("")
def get_livetv(_=Depends(require_admin)):
    from . import apps, hardware
    cfg = load()
    url, key = _jf_conf(cfg)
    jf: dict = {"connected": False}
    if key or DEV:
        try:
            jf = jellyfin_state(cfg)
        except (ValueError, OSError) as e:
            jf = {"connected": False, "error": str(e)[:200] if isinstance(e, ValueError) else "Jellyfin isn't answering"}
    if jf.get("connected"):
        jf["has"] = {"tuners": [t["id"] for t in cfg["tuners"] if _has_tuner(jf, "hdhomerun", t["url"])],
                     "playlists": [p["m3u"] for p in cfg["playlists"] if _has_tuner(jf, "m3u", p["m3u"])]}
        jf["records_here"] = jf.get("recording_path") == REC_INSIDE
        jf["antenna_guide"] = any(g["type"] != "xmltv" for g in jf.get("guides", [])) or \
            any(g["type"] == "xmltv" and g["path"] not in {p.get("xmltv") for p in cfg["playlists"]} for g in jf.get("guides", []))
    try:
        accel = hardware.video_accel()
    except Exception:  # noqa: BLE001
        accel = {"kind": None, "name": ""}
    sched = {"recording": [], "next": []}
    if jf.get("connected") and (cfg["tuners"] or cfg["playlists"]):
        try:
            sched = schedule(cfg)
        except (ValueError, OSError):
            pass
    return {"tuners": [_tuner_view(t) for t in cfg["tuners"]], "playlists": cfg["playlists"],
            "jellyfin": {**jf, "url": url, "has_key": bool(key), "own_key": bool(cfg["jellyfin_key"]),
                         "installed": DEV or apps._install_meta("jellyfin") is not None, "recordings_mounted": recordings_mounted()},
            "gpu": {"kind": accel.get("kind"), "name": accel.get("name", "")}, "share": cfg["share"], "wall": cfg["wall"], "jellyfin_url_own": cfg["jellyfin_url"],
            "schedule": sched}


@router.post("/discover")
def post_discover(_=Depends(require_admin)):
    have = {t["id"] for t in load()["tuners"]}
    return {"found": [{**d, "added": d["id"] in have} for d in discover()]}


class TunerBody(BaseModel):
    url: str = Field(..., max_length=200)


@router.post("/tuners")
def add_tuner(body: TunerBody, _=Depends(require_admin)):
    try:
        info = device_info(body.url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError:
        raise HTTPException(400, "nothing answered at that address - is the tuner switched on and on this network?")
    with _lock:
        cfg = load()
        cfg["tuners"] = [t for t in cfg["tuners"] if t["id"] != info["id"]]
        cfg["tuners"].append({k: info[k] for k in ("id", "name", "model", "url", "tuners")})
        _save(cfg)
    return {"ok": True, "tuner": info}


def _find(cfg: dict, tid: str) -> dict:
    t = next((t for t in cfg["tuners"] if t["id"] == tid), None)
    if not t:
        raise HTTPException(404, "no such tuner")
    return t


@router.delete("/tuners/{tid}")
def del_tuner(tid: str, _=Depends(require_admin)):
    with _lock:
        cfg = load()
        t = _find(cfg, tid)
        cfg["tuners"].remove(t)
        _save(cfg)
    try:
        _remove_from_jellyfin(cfg, "hdhomerun", t["url"])
    except (ValueError, OSError):
        pass
    return {"ok": True}


@router.get("/tuners/{tid}/channels")
def get_channels(tid: str, _=Depends(require_admin)):
    t = _find(load(), tid)
    try:
        return {"channels": lineup(t["url"])}
    except (ValueError, OSError):
        raise HTTPException(502, "the tuner isn't answering")


class ScanBody(BaseModel):
    source: str = Field("Antenna", max_length=20)


@router.post("/tuners/{tid}/scan")
def post_scan(tid: str, body: ScanBody, _=Depends(require_admin)):
    t = _find(load(), tid)
    try:
        start_scan(t["url"], body.source)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError:
        raise HTTPException(502, "the tuner isn't answering")
    return {"ok": True}


@router.get("/tuners/{tid}/scan")
def get_scan(tid: str, _=Depends(require_admin)):
    t = _find(load(), tid)
    try:
        return scan_state(t["url"])
    except (ValueError, OSError):
        raise HTTPException(502, "the tuner isn't answering")


class Playlist(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    m3u: str = Field(..., max_length=1000)
    xmltv: str = Field("", max_length=1000)


class Settings(BaseModel):
    jellyfin_url: str = Field("", max_length=300)
    jellyfin_key: str | None = Field(None, max_length=200)     # None: keep the stored key
    playlists: list[Playlist] = Field(default_factory=list, max_length=20)
    wall: bool = True


def _web_url(u: str, what: str) -> str:
    u = u.strip()
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname or any(c in u for c in "\r\n\t "):
        raise HTTPException(400, f"the {what} address must start with http:// or https://")
    return u


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    with _lock:
        cfg = load()
        old_pl = {p["m3u"] for p in cfg["playlists"]}
        new = {**cfg, "wall": body.wall, "jellyfin_url": _web_url(body.jellyfin_url, "Jellyfin") if body.jellyfin_url.strip() else ""}
        if body.jellyfin_key is not None:
            new["jellyfin_key"] = body.jellyfin_key.strip()
        pls = []
        for p in body.playlists:
            m3u = _web_url(p.m3u, "playlist")
            if m3u in {x["m3u"] for x in pls}:
                raise HTTPException(400, "the same playlist is in the list twice")
            pls.append({"name": p.name.strip(), "m3u": m3u, "xmltv": _web_url(p.xmltv, "guide") if p.xmltv.strip() else ""})
        new["playlists"] = pls
        _save(new)
    gone = old_pl - {p["m3u"] for p in pls}
    for u in gone:          # (a playlist taken off the list here comes off Jellyfin too)
        try:
            _remove_from_jellyfin(new, "m3u", u)
        except (ValueError, OSError):
            pass
    return {"ok": True}


@router.post("/setup")
def post_setup(_=Depends(require_admin)):
    """Set Jellyfin up for what's here: tuners, playlists and their guides, recordings into the tv-recordings
    folder (that last one restarts Jellyfin once, the first time)."""
    cfg = load()
    if not (cfg["tuners"] or cfg["playlists"]):
        raise HTTPException(400, "add a tuner or a playlist first")
    try:
        done = _apply_jellyfin(cfg)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError:
        raise HTTPException(502, "Jellyfin isn't answering - is it running?")
    job = None
    try:
        job = _mount_recordings(cfg)
    except ValueError as e:
        done.append(f"recordings folder: {e}")
    if job:
        done.append("Jellyfin restarts once to get the recordings folder")
    _cache.clear()
    return {"ok": True, "done": done, "job": job}


# ---------- pretend tuner (development) ----------

def _dev_info() -> dict:
    return {"id": "1080ABCD", "name": "HDHomeRun FLEX 4K", "model": "HDFX-4K", "firmware": "20250623", "tuners": 4,
            "url": "http://192.168.1.50", "atsc3": True}


_DEV_LINEUP = [
    {"GuideNumber": "2.1", "GuideName": "WFOR-HD", "VideoCodec": "MPEG2", "AudioCodec": "AC3", "HD": 1},
    {"GuideNumber": "4.1", "GuideName": "WTVJ-HD", "VideoCodec": "MPEG2", "AudioCodec": "AC3", "HD": 1},
    {"GuideNumber": "4.2", "GuideName": "COZI", "VideoCodec": "MPEG2", "AudioCodec": "AC3"},
    {"GuideNumber": "6.1", "GuideName": "WSVN", "VideoCodec": "MPEG2", "AudioCodec": "AC3", "HD": 1},
    {"GuideNumber": "7.1", "GuideName": "WSVN-HD", "VideoCodec": "HEVC", "AudioCodec": "AC4", "HD": 1, "DRM": 1, "ATSC3": 1},
    {"GuideNumber": "10.1", "GuideName": "WPLG-HD", "VideoCodec": "MPEG2", "AudioCodec": "AC3", "HD": 1},
    {"GuideNumber": "10.2", "GuideName": "MeTV", "VideoCodec": "MPEG2", "AudioCodec": "AC3"},
    {"GuideNumber": "10.3", "GuideName": "H&I", "VideoCodec": "MPEG2", "AudioCodec": "AC3"},
    {"GuideNumber": "17.1", "GuideName": "WLRN-HD", "VideoCodec": "MPEG2", "AudioCodec": "AC3", "HD": 1},
    {"GuideNumber": "33.1", "GuideName": "WFOR-3.0", "VideoCodec": "HEVC", "AudioCodec": "AC4", "HD": 1, "DRM": 1, "ATSC3": 1},
]
_DEV_STATUS = [
    {"Resource": "tuner0", "VctNumber": "4.1", "VctName": "WTVJ-HD", "Frequency": 557000000, "SignalStrengthPercent": 86,
     "SignalQualityPercent": 100, "SymbolQualityPercent": 100, "TargetIP": "192.168.1.10"},
    {"Resource": "tuner1"}, {"Resource": "tuner2"}, {"Resource": "tuner3"},
]
_dev_jf: dict = {"tuners": [], "guides": [], "recording_path": "", "hw": "qsv", "mounted": False}
