"""Login Portal: how the sign-in page looks, the NAS's own domain name, and HSTS.

  title / message / background / show_host  - shown on the sign-in page (public, read-only)
  domain                                    - e.g. nas.example.com: preferred in sharing links
  external_port                             - HTTPS port people reach from outside (router forward), 0 = same
  hsts                                      - tell browsers to only ever use HTTPS for that domain
HSTS covers a whole host name (every port), so it is only sent when the page was opened by the
configured domain name and the certificate is a trusted one - never on IP addresses or with the
self-signed certificate.
"""
import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from . import settings
from .auth import current_user, require_admin
from .util import STATE_DIR

router = APIRouter(prefix="/api/portal", tags=["portal"])
BG = os.path.join(STATE_DIR, "portal-background.img")
BG_MAX = 6 * 1024 * 1024
BACKGROUNDS = ("default", "ocean", "dusk", "forest", "graphite", "aurora", "custom")
HOST_RE = re.compile(r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
HSTS_VALUE = "max-age=31536000"


def get() -> dict:
    p = settings.get("portal") or {}
    return {"title": p.get("title", ""), "message": p.get("message", ""), "background": p.get("background", "default"),
            "show_host": p.get("show_host", True), "domain": p.get("domain", ""), "external_port": int(p.get("external_port") or 0),
            "hsts": bool(p.get("hsts"))}


@router.get("")
def public():
    """What the sign-in page needs (no sign-in: nothing private in here)."""
    p = get()
    import socket
    # (the NAS's name for the browser tab - only where the page already shows the host: "show_host")
    return {k: p[k] for k in ("title", "message", "background", "show_host")} | {"has_background": os.path.exists(BG),
            "server_name": socket.gethostname().split(".")[0] if p["show_host"] else "",
            "lang": settings.get("default_lang") or "auto"}


@router.get("/background")
def background():
    from .account import _image_type
    try:
        with open(BG, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        raise HTTPException(404)
    return Response(data, media_type=_image_type(data) or "application/octet-stream",
                    headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


@router.get("/settings")
def get_settings(_=Depends(require_admin)):
    from . import tls
    return {**get(), "trusted_cert": tls.cert_info().get("kind") in ("letsencrypt", "uploaded"),
            "https_redirect": settings.get_all()["https_redirect"], "https_port": settings.get_all()["https_port"],
            "has_background": os.path.exists(BG)}


class Portal(BaseModel):
    title: str = ""
    message: str = ""
    background: str = "default"
    show_host: bool = True
    domain: str = ""
    external_port: int = 0
    hsts: bool = False


@router.put("/settings")
def put_settings(body: Portal, _=Depends(require_admin)):
    from . import tls
    title = re.sub(r"[\x00-\x1f\x7f]", "", body.title).strip()[:60]
    message = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", body.message).strip()[:400]
    if body.background not in BACKGROUNDS:
        raise HTTPException(400, "unknown background")
    if body.background == "custom" and not os.path.exists(BG):
        raise HTTPException(400, "upload a picture first")
    domain = body.domain.strip().lower().rstrip(".")
    if domain and not HOST_RE.fullmatch(domain):
        raise HTTPException(400, "domain: a full name like nas.example.com")
    if not 0 <= body.external_port <= 65535:
        raise HTTPException(400, "port: 1-65535 (0 = same as the HTTPS port)")
    if body.hsts:
        if not domain:
            raise HTTPException(400, "HSTS needs your domain name")
        if tls.cert_info().get("kind") not in ("letsencrypt", "uploaded"):
            raise HTTPException(400, "HSTS needs a trusted certificate for your domain (Control Panel > Security)")
    settings.update(portal={"title": title, "message": message, "background": body.background, "show_host": body.show_host,
                            "domain": domain, "external_port": body.external_port, "hsts": body.hsts})
    return get()


@router.put("/background")
async def put_background(request: Request, _=Depends(require_admin)):
    from .account import _image_type
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > BG_MAX:
            raise HTTPException(413, "picture too large (max. 6 MB)")
    if _image_type(data) is None:
        raise HTTPException(400, "not a JPEG, PNG or WebP picture")
    with open(BG + ".tmp", "wb") as f:
        f.write(data)
    os.replace(BG + ".tmp", BG)
    return {"ok": True}


@router.delete("/background")
def delete_background(_=Depends(require_admin)):
    try:
        os.remove(BG)
    except FileNotFoundError:
        pass
    p = get()
    if p["background"] == "custom":
        settings.update(portal={**(settings.get("portal") or {}), "background": "default"})
    return {"ok": True}


def hsts_header(request: Request) -> str | None:
    """HSTS for this response? Only over HTTPS, and only for the configured domain."""
    if request.url.scheme != "https":
        return None
    p = get()
    if p["hsts"] and p["domain"] and (request.url.hostname or "").lower() == p["domain"]:
        return HSTS_VALUE
    return None


# ---------- Applications: where every web app on this NAS is (Login Portal > Applications) ----------
go = APIRouter(tags=["portal"])
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


def app_url(a: dict, host: str) -> str | None:
    if not a.get("port"):
        return None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"                              # (IPv6 literal)
    return f"{a.get('scheme') or 'http'}://{host}:{a['port']}{a.get('path') or '/'}"


def installed_apps() -> list[dict]:
    from . import apps
    out = []
    for v in apps.list_apps({"admin": True}):
        if v.get("installed"):
            out.append({k: v.get(k) for k in ("id", "name", "port", "path", "scheme", "running", "status", "project")})
    return out


def installed_packages() -> list[dict]:
    """Packages (.spk, e.g. SynoCommunity's Jellyfin or qBittorrent) that have a web page."""
    from . import spk
    out = []
    try:
        pkgs = spk.installed_list()
    except Exception:  # noqa: BLE001
        return out
    for p in pkgs:
        u = p.get("url")
        if p.get("standin") or not u or not u.get("port"):
            continue
        alias = re.sub(r"[^a-z0-9-]+", "-", p["package"].lower()).strip("-")[:40]
        if not ID_RE.fullmatch(alias):
            continue
        out.append({"id": alias, "name": p["dname"], "port": int(u["port"]), "path": u.get("path") or "/",
                    "scheme": u.get("protocol") or "http", "running": bool(p.get("running")),
                    "status": "running" if p.get("running") else "stopped", "project": None, "kind": "package",
                    "package": p["package"]})
    return out


def all_apps() -> list[dict]:
    """One-click apps first; a package with the same short name doesn't hide the app's address."""
    apps = installed_apps()
    seen = {a["id"] for a in apps}
    return apps + [p for p in installed_packages() if p["id"] not in seen]


def _listening_ports(pid: int) -> list[int]:
    """TCP ports a process tree listens on (containers on the host network publish none to Docker)."""
    import psutil
    try:
        root = psutil.Process(pid)
        pids = {root.pid} | {c.pid for c in root.children(recursive=True)}
    except psutil.Error:
        return []
    ports = set()
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == "LISTEN" and c.pid in pids and c.laddr and not str(c.laddr.ip).startswith("127."):
                ports.add(c.laddr.port)
    except (psutil.Error, OSError):
        pass
    return sorted(ports)


def other_containers(projects: set[str]) -> list[dict]:
    """Containers with web ports that aren't one-click apps (Container Manager projects, docker run) -
    published ports, or for host-network containers the ports their processes listen on."""
    from . import containers as ct
    out = []
    try:
        rows = ct.jlines(ct.docker("ps", "--format", "{{json .}}", timeout=15))
    except Exception:  # noqa: BLE001 - (Docker not installed or not running)
        return out
    for c in rows:
        if ct._labels(c.get("Labels", "")).get("com.docker.compose.project") in projects:
            continue
        ports = sorted({p["host"] for p in ct._ports(c.get("Ports", "")) if p["proto"] == "tcp"})
        if not ports and c.get("Networks") == "host":
            try:
                pid = int(ct.docker("inspect", "-f", "{{.State.Pid}}", c.get("ID", ""), timeout=10).strip() or 0)
            except Exception:  # noqa: BLE001
                pid = 0
            ports = _listening_ports(pid) if pid else []
        if ports:
            out.append({"name": c.get("Names", ""), "image": c.get("Image", ""), "ports": ports[:8], "state": c.get("State", "")})
    return out


@router.get("/apps")
def applications(request: Request, _=Depends(require_admin)):
    host = request.url.hostname or "localhost"
    s = settings.get_all()
    apps = all_apps()
    for a in apps:
        a["url"] = app_url(a, host)
        a["alias"] = f"/go/{a['id']}"
    return {"nas": {"http_port": s["http_port"], "https_port": s["https_port"]},
            "apps": apps, "containers": other_containers({a["project"] for a in apps if a.get("project")})}


@router.get("/launchers")
def launchers(request: Request, user=Depends(current_user)):
    """Installed apps and packages for the main menu: each opens a small window (Open, Start/Stop, Info)."""
    host = request.url.hostname or "localhost"
    out = []
    for a in all_apps():
        out.append({"id": a["id"], "name": a["name"], "kind": a.get("kind") or "app", "url": app_url(a, host),
                    "running": bool(a.get("running")), "status": a.get("status") or "",
                    **({"project": a.get("project"), "package": a.get("package")} if user.get("admin") else {})})
    return {"admin": bool(user.get("admin")), "apps": out}


@go.get("/go/{app_id}")
def go_to(app_id: str, request: Request):
    """Short address for an app: http://nas:5000/go/jellyfin takes you to Jellyfin, wherever its port is."""
    from fastapi.responses import RedirectResponse
    if not ID_RE.fullmatch(app_id):
        raise HTTPException(404, "no such app")
    a = next((x for x in all_apps() if x["id"] == app_id), None)
    url = a and app_url(a, request.url.hostname or "localhost")
    if not url:
        raise HTTPException(404, "no such app on this NAS")
    return RedirectResponse(url, status_code=302)
