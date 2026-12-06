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
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import psutil
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/wall", tags=["wall"])
CONF = os.path.join(STATE_DIR, "wall.json")
DEFAULTS = {"enabled": False, "port": 8090, "token": "", "lan_only": True, "show_users": False, "title": "",
            "jellyfin_url": "http://127.0.0.1:8096", "jellyfin_key": ""}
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
        out.append({"title": title, "sub": sub, "kind": it.get("Type", ""), "device": s.get("DeviceName") or s.get("Client") or "",
                    "user": s.get("UserName", "") if show_users else "", "paused": bool(ps.get("IsPaused")),
                    "transcoding": ps.get("PlayMethod") == "Transcode", "progress": round(pos * 100 / run, 1) if run else None})
    return out


def _jellyfin(cfg: dict) -> list[dict] | None:
    if DEV:
        return parse_jellyfin([{"DeviceName": "Living room TV", "UserName": "alice", "PlayState": {"PositionTicks": 3.1e10, "PlayMethod": "DirectPlay"},
                                "NowPlayingItem": {"Name": "The Long Walk", "Type": "Movie", "ProductionYear": 2024, "RunTimeTicks": 7.2e10}}], cfg["show_users"])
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
    v = {"name": cfg.get("title") or socket.gethostname(), "time": int(time.time()), "health": _safe(_health, {"status": "unknown", "issues": []}),
         "load": _safe(_load_now, {}), "volumes": _safe(_volumes, []), "jellyfin": _safe(lambda: _jellyfin(cfg)),
         "downloads": _safe(_downloads, []), "jobs": _safe(_jobs, []), "backups": _safe(_backups, []),
         "devices": devices, "counts": conns.get("counts", {}), "security": _safe(lambda: _security(cfg["show_users"], conns), {"flags": [], "verdict": "ok"})}
    with _lock:
        _cache.update(t=time.time(), v=v)
    return v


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


def _public(cfg: dict) -> dict:
    return {**{k: v for k, v in cfg.items() if k not in ("jellyfin_key", "token")}, "has_jellyfin_key": bool(cfg["jellyfin_key"]),
            "path": f"/?k={cfg['token']}" if cfg["token"] else ""}


@router.get("")
def get_wall(_=Depends(require_admin)):
    return _public(load())


@router.put("")
def put_wall(body: Wall, _=Depends(require_admin)):
    cfg = load()
    new = body.model_dump()
    if new["jellyfin_key"] is None:
        new["jellyfin_key"] = cfg["jellyfin_key"]
    u = urllib.parse.urlparse(new["jellyfin_url"].strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise HTTPException(400, "the Jellyfin address must start with http:// or https://")
    new["jellyfin_url"] = new["jellyfin_url"].strip()
    if new["enabled"] and not (cfg["enabled"] and cfg["port"] == new["port"]) and not port_free(new["port"]):
        raise HTTPException(400, f"port {new['port']} is already used by something else on the NAS - choose another")
    new["token"] = cfg["token"] or secrets.token_urlsafe(18)
    _save(new)
    _cache["v"] = None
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
