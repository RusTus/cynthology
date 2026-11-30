"""Office: open Word, Excel and PowerPoint (and OpenDocument) files from File Station in ONLYOFFICE Docs,
edit them in the browser - several people at once - and save them back into the shared folder.

ONLYOFFICE Docs is the one-click app "onlyoffice" (a container on 127.0.0.1:8088). The browser reaches it at
https://<nas>:5002 - nginx with the NAS's certificate, see setup() - which is deliberately another origin than
the web interface, so the editor's code (and anything in a document) can't touch a Cynthology sign-in.

The editor fetches and saves files through /api/office/internal/... over the Docker network (it can't use the
browser's address). Those two endpoints accept only requests from the container networks, carrying both the
editing session's random token and a JWT signed with the app's secret. Before every read and save, the
session's user is checked against the shared folder's permissions again, exactly like File Station does.
"""
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

import psutil
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import apps, files, safepath, settings
from .auth import require_admin
from .util import DEV, STATE_DIR, write_atomic, write_json

router = APIRouter(prefix="/api/office", tags=["office"])
APP_ID = "onlyoffice"
EDITOR_PORT = 5002
DS_LOCAL = "http://127.0.0.1:8088"
SESSIONS = os.path.join(STATE_DIR, "office-sessions.json")
SESSION_DAYS = 7
NGINX_SITE = os.path.join(STATE_DIR, "nginx-office.conf") if DEV else "/etc/nginx/sites-enabled/cynthology-office.conf"
TLS_CERT, TLS_KEY = "/etc/cynthology/tls/cert.pem", "/etc/cynthology/tls/key.pem"
EDITOR_PAGE_DIR = "/opt/cynthology/frontend/office"

DOC_TYPES = {"docx": "word", "odt": "word", "doc": "word", "rtf": "word",
             "xlsx": "cell", "ods": "cell", "xls": "cell", "csv": "cell",
             "pptx": "slide", "odp": "slide", "ppt": "slide"}
EDITABLE = {"docx", "xlsx", "pptx", "odt", "ods", "odp"}      # (older formats open read-only: saving would convert them)
MAX_SAVE = 2 << 30


# ---------- JWT (HS256) - what ONLYOFFICE uses to sign everything between it and us ----------

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def jwt_encode(payload: dict, secret: str) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


def jwt_decode(token: str, secret: str) -> dict:
    """The payload of a valid HS256 token signed with secret; ValueError otherwise."""
    try:
        head, body, sig = token.split(".")
        if json.loads(_unb64(head)).get("alg") != "HS256":
            raise ValueError("unexpected algorithm")
        want = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(want, _unb64(sig)):
            raise ValueError("bad signature")
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"invalid token: {e}")
    if not isinstance(payload, dict):
        raise ValueError("invalid token")
    if "exp" in payload and time.time() > float(payload["exp"]):
        raise ValueError("token expired")
    return payload


# ---------- state ----------

def _meta() -> dict | None:
    return apps._install_meta(APP_ID)


def _secret() -> str:
    m = _meta() or {}
    s = m.get("secret")
    if not isinstance(s, str) or len(s) < 8:
        raise HTTPException(503, "ONLYOFFICE Docs isn't installed")
    return s


def _compose_ok() -> bool:
    """Installed with what this integration needs (older installs only served Nextcloud)."""
    if DEV:
        return True
    try:
        text = open(os.path.join(apps._app_dir(APP_ID), "compose.yaml")).read()
    except OSError:
        return False
    return "host-gateway" in text and "ALLOW_PRIVATE_IP_ADDRESS=true" in text


def _running() -> bool:
    if DEV:
        return _meta() is not None
    return apps._compose_status().get(apps.project(APP_ID), "").startswith("running")


def _proxy_ok() -> bool:
    if DEV:
        return os.path.exists(NGINX_SITE)
    return os.path.exists(NGINX_SITE) and subprocess.run(["systemctl", "is-active", "--quiet", "nginx"]).returncode == 0


def state() -> dict:
    installed = _meta() is not None
    ok = installed and _compose_ok() and _proxy_ok()
    return {"installed": installed, "configured": ok, "running": installed and _running(), "port": EDITOR_PORT,
            "types": sorted(DOC_TYPES), "editable": sorted(EDITABLE)}


def _load_sessions() -> dict:
    try:
        with open(SESSIONS) as f:
            d = json.load(f)
        if isinstance(d, dict):
            cutoff = time.time() - SESSION_DAYS * 86400
            return {k: s for k, s in d.items() if s.get("created", 0) > cutoff}
        return {}
    except (OSError, ValueError):
        return {}


def _save_sessions(d: dict) -> None:
    cutoff = time.time() - SESSION_DAYS * 86400
    write_json(SESSIONS, {k: v for k, v in d.items() if v.get("created", 0) > cutoff})
    try:
        os.chmod(SESSIONS, 0o600)
    except OSError:
        pass


def _session(token: str) -> dict:
    s = _load_sessions().get(token) if isinstance(token, str) and len(token) < 100 else None
    if not s:
        raise HTTPException(404, "no such editing session")
    return s


def doc_key(full: str, st: os.stat_result) -> str:
    """Changes whenever the file does, so editors never pick up an outdated cached copy."""
    return hashlib.sha256(f"{full}\0{st.st_mtime_ns}\0{st.st_size}".encode()).hexdigest()[:32]


# ---------- requests from the editor container ----------

def _container_networks() -> list:
    nets = []
    try:
        for name, addrs in psutil.net_if_addrs().items():
            if name == "docker0" or name.startswith("br-"):
                for a in addrs:
                    if a.family.name == "AF_INET" and a.netmask:
                        nets.append(ipaddress.ip_network(f"{a.address}/{a.netmask}", strict=False))
    except OSError:
        pass
    return nets


def _from_container(request: Request) -> None:
    if DEV:
        return
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        raise HTTPException(403, "not allowed")
    if not any(ip in n for n in _container_networks()):
        raise HTTPException(403, "not allowed")


def _check_jwt(request: Request, body: dict | None = None) -> dict:
    secret = _secret()
    auth = request.headers.get("authorization", "")
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (body or {}).get("token")
    if not tok:
        raise HTTPException(403, "missing token")
    try:
        payload = jwt_decode(tok, secret)
    except ValueError as e:
        raise HTTPException(403, str(e))
    return payload.get("payload", payload) if auth else payload


def _session_user(s: dict) -> dict:
    return {"user": s["user"], "admin": bool(s.get("admin"))}


@router.get("/internal/file/{token}")
def internal_file(token: str, request: Request):
    _from_container(request)
    _check_jwt(request)
    s = _session(token)
    share, full = files.resolve(_session_user(s), s["path"])
    return files.file_response(os.path.realpath(share["path"]), full)


def _download(url: str, dest_fd: int) -> int:
    """The edited file from the editor: whatever host it names, it is fetched from the local editor itself."""
    u = urllib.parse.urlsplit(url)
    if not u.path.startswith("/"):
        raise ValueError("bad url")
    local = DS_LOCAL + u.path + (f"?{u.query}" if u.query else "")
    n = 0
    with urllib.request.urlopen(local, timeout=120) as r, os.fdopen(os.dup(dest_fd), "wb") as out:
        while chunk := r.read(1 << 20):
            n += len(chunk)
            if n > MAX_SAVE:
                raise ValueError("file too large")
            out.write(chunk)
    return n


def _save(s: dict, url: str) -> str:
    """Write the edited version over the file (same owner and mode), or next to it as a copy if the file was
    changed by someone else meanwhile. Returns the path written."""
    user = _session_user(s)
    share, full = files.resolve(user, s["path"], write=True)
    root = os.path.realpath(share["path"])
    dfd, name = safepath.open_parent(root, full)
    tmp = None
    try:
        cur = safepath.lstat_at(dfd, name)
        target = name
        if cur is None or cur.st_mtime_ns != s["mtime_ns"] or cur.st_size != s["size"]:
            stem, dot, ext = name.rpartition(".")
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H.%M")
            target = f"{stem} ({s['user']} {stamp}).{ext}" if dot else f"{name} ({s['user']} {stamp})"
            cur = None
        tmp = f".{target[:64]}.{secrets.token_hex(4)}.saving"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o664, dir_fd=dfd)
        try:
            _download(url, fd)
            os.fsync(fd)
            if cur is not None:
                os.fchmod(fd, cur.st_mode & 0o7777)
                if not DEV:
                    os.fchown(fd, cur.st_uid, cur.st_gid)
        finally:
            os.close(fd)
        if cur is None:
            files._own_at(dfd, tmp, user)
        os.replace(tmp, target, src_dir_fd=dfd, dst_dir_fd=dfd)
        st = os.stat(target, dir_fd=dfd, follow_symlinks=False)
    except BaseException:
        if tmp:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
        raise
    finally:
        os.close(dfd)
    path = s["path"].rsplit("/", 1)[0] + "/" + target
    if target == name:            # (later saves of this session compare against what we wrote)
        s.update(mtime_ns=st.st_mtime_ns, size=st.st_size)
    else:
        s.update(path=path, mtime_ns=st.st_mtime_ns, size=st.st_size)
    return path


@router.post("/internal/callback/{token}")
async def internal_callback(token: str, request: Request):
    """ONLYOFFICE reports the editing state: 2 = everyone closed it and there are changes (save),
    6 = forced save while editing, 4 = closed without changes, 3/7 = it failed to save."""
    _from_container(request)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "bad request")
    data = _check_jwt(request, body)
    sessions = _load_sessions()
    s = sessions.get(token)
    if not s:
        return {"error": 1}
    status = data.get("status")
    if status in (2, 6) and data.get("url"):
        if not s.get("write"):
            return {"error": 1}
        try:
            _save(s, data["url"])
        except (HTTPException, OSError, ValueError) as e:
            print(f"office: saving {s['path']} for {s['user']} failed: {getattr(e, 'detail', e)}", flush=True)
            return {"error": 1}
    if status in (2, 4):
        sessions.pop(token, None)
    else:
        sessions[token] = s
    _save_sessions(sessions)
    return {"error": 0}


# ---------- File Station ----------

@router.get("/status")
def status(user=Depends(files.FILES_USER)):
    return state()


class Open(BaseModel):
    path: str
    lang: str = "en"


@router.post("/open")
def open_doc(body: Open, request: Request, user=Depends(files.FILES_USER)):
    st_ = state()
    if not st_["installed"] or not st_["configured"]:
        raise HTTPException(409, "Office editing isn't set up - an administrator can do it in File Station (Settings)")
    ext = body.path.rsplit(".", 1)[-1].lower() if "." in body.path else ""
    if ext not in DOC_TYPES:
        raise HTTPException(400, "not an office document")
    share, full = files.resolve(user, body.path)
    if share.get("encrypted"):
        raise HTTPException(409, "documents in encrypted folders can't be edited in the browser: the editor keeps working "
                                 "copies outside the folder, unencrypted. Download the file to edit it.")
    fd = safepath.open_file(os.path.realpath(share["path"]), full)
    try:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    write = False
    if ext in EDITABLE:
        try:
            files.resolve(user, body.path, write=True)
            write = True
        except HTTPException:
            pass
    token = secrets.token_urlsafe(24)
    sessions = _load_sessions()
    sessions[token] = {"user": user["user"], "admin": bool(user.get("admin")), "path": body.path.strip("/"),
                       "mtime_ns": st.st_mtime_ns, "size": st.st_size, "write": write, "created": time.time()}
    _save_sessions(sessions)
    base = f"http://host.docker.internal:{settings.get_all()['http_port']}/api/office/internal"
    lang = body.lang if body.lang in ("en", "de", "fr", "es", "nl") else "en"
    config = {
        "document": {"fileType": ext, "key": doc_key(full, st), "title": os.path.basename(full),
                     "url": f"{base}/file/{token}",
                     "permissions": {"edit": write, "comment": write, "review": write, "download": True, "print": True}},
        "documentType": DOC_TYPES[ext],
        "editorConfig": {"mode": "edit" if write else "view", "lang": lang, "callbackUrl": f"{base}/callback/{token}",
                         "user": {"id": user["user"], "name": user["user"]},
                         "customization": {"autosave": True, "forcesave": False, "macros": False, "plugins": False,
                                           "uiTheme": "theme-dark", "compactHeader": False}},
    }
    config["token"] = jwt_encode(config, _secret())
    host = request.url.hostname or "localhost"
    if ":" in host:
        host = f"[{host}]"
    return {"editor": f"https://{host}:{EDITOR_PORT}", "config": config, "write": write}


# ---------- setup (administrators) ----------

def nginx_site(ipv6: bool) -> str:
    listen = [f"    listen {EDITOR_PORT} ssl;"] + ([f"    listen [::]:{EDITOR_PORT} ssl;"] if ipv6 else [])
    return "\n".join([
        "# Generated by Cynthology (Office in File Station). Changes here are overwritten.",
        "map $http_upgrade $cyn_office_connection { default upgrade; '' close; }",
        "server {  # ONLYOFFICE Docs for File Station",
        *listen,
        "    server_name _;",
        f"    ssl_certificate {TLS_CERT};", f"    ssl_certificate_key {TLS_KEY};",
        "    ssl_protocols TLSv1.2 TLSv1.3;",
        "    client_max_body_size 1G;",
        "    # the page that starts the editor (frontend/office/)",
        f"    location /cynthology/ {{ alias {EDITOR_PAGE_DIR}/; add_header X-Content-Type-Options nosniff; }}",
        "    location / {",
        f"        proxy_pass {DS_LOCAL};",
        "        proxy_http_version 1.1;",
        "        proxy_set_header Upgrade $http_upgrade;",
        "        proxy_set_header Connection $cyn_office_connection;",
        "        proxy_set_header Host $http_host;",
        "        proxy_set_header X-Forwarded-Host $http_host;",
        "        proxy_set_header X-Forwarded-Proto https;",
        "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_read_timeout 3600s;",
        "    }",
        "}", ""])


def _refresh_firewall() -> None:
    """The firewall (if on) gets the editor's port and lets the editor container reach the NAS."""
    from . import firewall
    cfg = firewall.load()
    if not firewall.needed(cfg) or not os.path.exists(firewall.NFT):
        return
    text = firewall.render(cfg)
    firewall._load_rules(text)
    write_atomic(firewall.NFT, text)


@router.post("/setup")
def setup(_=Depends(require_admin)):
    """Install ONLYOFFICE Docs (or update an older install's settings) and the HTTPS proxy in front of it.
    Long part (image download, nginx install) runs as a background job."""
    from . import containers as ct
    if not apps.load_pools():
        raise HTTPException(400, "create a storage pool first")
    meta = apps.catalog()[APP_ID]
    if _meta() is None:
        apps.prepare_install(APP_ID)
    elif not _compose_ok():         # (installed before this existed: same secret, new settings)
        d = apps._app_dir(APP_ID)
        write_atomic(os.path.join(d, "compose.yaml"), apps.fill(meta["compose"], _secret()))
    if DEV:
        write_atomic(NGINX_SITE, nginx_site(True))
        return {"ok": True, "job": None}
    d = apps._app_dir(APP_ID)
    os.makedirs(os.path.dirname(NGINX_SITE), exist_ok=True)
    site = nginx_site(os.path.exists("/proc/net/if_inet6"))
    script = (
        "set -e; export DEBIAN_FRONTEND=noninteractive; "
        "if ! command -v nginx >/dev/null; then echo 'Installing nginx...'; apt-get update -q || true; "
        "apt-get install -y -q --no-install-recommends nginx; "
        # (Debian's sample site would answer on port 80 - Web Station manages that port when it's installed)
        "[ -e /etc/nginx/sites-enabled/cynthology-web.conf ] || rm -f /etc/nginx/sites-enabled/default; fi; "
        f"printf '%s' \"$SITE\" > {NGINX_SITE}.new && mv {NGINX_SITE}.new {NGINX_SITE}; "
        f"if ! nginx -t; then rm -f {NGINX_SITE}; echo 'nginx rejected the configuration'; exit 1; fi; "
        "systemctl enable nginx >/dev/null 2>&1; systemctl reload-or-restart nginx; "
        "echo 'Downloading and starting ONLYOFFICE Docs (the first time takes a while - about 3 GB)...'; "
        f"docker compose -p {apps.project(APP_ID)} up -d; "
        "echo 'Waiting for the editor to start...'; "
        f"for i in $(seq 1 120); do curl -fs {DS_LOCAL}/healthcheck | grep -q true && echo 'Ready.' && exit 0; sleep 5; done; "
        "echo 'The editor is still starting - try again in a few minutes.'")
    jid = ct.start_job("Set up Office editing", ["env", f"SITE={site}", "sh", "-c", script], cwd=d)
    _refresh_firewall()
    return {"ok": True, "job": jid}
