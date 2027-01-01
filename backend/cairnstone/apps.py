"""One-click container apps (catalog/*.json) and the "Synology app alternatives" list.

Each app becomes a normal Container Manager project in the "docker" shared folder
(<volume>/docker/app-<id>/compose.yaml, data next to it), so it can be edited, updated, snapshotted
and backed up like any other project. Placeholders in a catalog compose file:
  ${SECRET}        a random password generated once per install (shown in the app's notes)
  ${SHARE:name}    path of shared folder <name> (created if missing), e.g. video, music, photo
  ${HOST}          the NAS's first LAN address      ${HOSTNAME}  its host name     ${TZ}  its time zone
  ${F:key}         an answer to one of the app's install questions ("fields": key, label, default, pattern)
  ${GPU:compute}   (alone on a line) the NVIDIA card for AI apps (CUDA) - nothing without one
  ${AINET}         (alone on a line in a service) join the Open WebUI + Ollama app's network when it's installed (Ollama: http://ollama:11434)
  ${GPU}           (alone on a line) the video hardware for transcoding - /dev/dri (Intel/AMD) or the NVIDIA runtime -
                   or nothing when the NAS has none (hardware.gpu_compose)
"https": {"port": P, "upstream": U}: the app is published only on 127.0.0.1:U, and nginx serves it at https://<nas>:P
with the NAS's certificate (apps that need HTTPS, e.g. password managers) - the app never sees the NAS's key.
"share_uids": {"share": uid}: that container user may read and write the shared folder (an ACL), e.g. an inbox
folder the app imports from and empties.
An app with "holds_data": true keeps its data inside the container itself, so uninstalling only stops it
unless the data is to be deleted (docker compose down would remove the container and everything in it).
"""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import containers as ct
from . import shares as shares_mod
from . import spk
from .auth import current_user, require_admin
from .storage import load_pools
from .util import DEV, write_atomic, write_json

router = APIRouter(prefix="/api/apps", tags=["apps"])
CATALOG_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "catalog")
META = ".cairnstone-app.json"
_dev_installed: dict[str, dict] = {}


def catalog() -> dict[str, dict]:
    out = {}
    for fn in sorted(os.listdir(CATALOG_DIR)):
        if fn.endswith(".json") and fn != "alternatives.json":
            with open(os.path.join(CATALOG_DIR, fn)) as f:
                meta = json.load(f)
            out[meta["id"]] = meta
    return out


def project(app_id: str) -> str:
    return f"app-{app_id}"


def _app_dir(app_id: str, create: bool = False) -> str:
    root = ct.projects_root(create=create)
    return os.path.join(root, project(app_id)) if root else ""


def _install_meta(app_id: str) -> dict | None:
    if DEV:
        return _dev_installed.get(app_id)
    d = _app_dir(app_id)
    if not d or not os.path.isfile(os.path.join(d, "compose.yaml")):
        return None
    try:
        return json.load(open(os.path.join(d, META)))
    except (OSError, ValueError):
        return {}


def _compose_status() -> dict[str, str]:
    if DEV:
        return {project(k): "running(1)" for k in _dev_installed}
    try:
        return {p["Name"]: p.get("Status", "") for p in json.loads(ct.docker("compose", "ls", "-a", "--format", "json", check=False) or "[]")}
    except (HTTPException, ValueError):
        return {}


def _lan_ip() -> str:
    try:
        from .sysinfo import lan_ips
        ips = lan_ips()
        if ips:
            return ips[0]
    except Exception:
        pass
    return socket.gethostname()


def _timezone() -> str:
    try:
        return os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
    except (IndexError, OSError):
        return "UTC"


def fill(text: str, secret: str, share_path=None, fields: dict | None = None) -> str:
    """Substitute catalog placeholders. share_path(name) -> path is only called for ${SHARE:x}."""
    text = re.sub(r"\$\{F:([a-z0-9_]+)\}", lambda m: (fields or {}).get(m.group(1), ""), text)
    text = re.sub(r"\$\{SHARE:([a-z0-9_-]+)\}", lambda m: share_path(m.group(1)) if share_path else m.group(0), text)
    if "${AINET}" in text:      # (alone on a line in a service: joins the Open WebUI app's network, if it's installed - Ollama is "ollama" there)
        on = _install_meta("openwebui") is not None
        text = re.sub(r"^( *)\$\{AINET\}\n?", lambda m: f"{m.group(1)}networks: [default, ai]\n" if on else "", text, flags=re.M)
        if on:
            text = text.rstrip("\n") + "\nnetworks:\n  ai:\n    external: true\n    name: app-openwebui_default\n"
    if "${GPU" in text:
        from .hardware import gpu_compose
        text = re.sub(r"^( *)\$\{GPU(:compute)?\}\n", lambda m: gpu_compose(m.group(1), compute=bool(m.group(2))), text, flags=re.M)
    for k, v in {"SECRET": secret, "HOST": _lan_ip(), "HOSTNAME": socket.gethostname(), "TZ": _timezone()}.items():
        text = text.replace("${" + k + "}", v)
    return text


def host_ports(meta: dict) -> set[int]:
    ports: set[int] = set()
    for a, b in re.findall(r'^\s*-\s*"?(?:[\d.]+:)?(\d+)(?:-(\d+))?:\d+', meta["compose"], re.M):
        ports.update(range(int(a), int(b or a) + 1))
    if meta.get("https"):
        ports.add(int(meta["https"]["port"]))
    if "network_mode: host" in meta["compose"] and meta.get("port"):
        ports.add(int(meta["port"]))
    return ports


def listening_ports() -> set[int]:
    try:
        return {c.laddr.port for c in psutil.net_connections(kind="inet") if c.status in ("LISTEN", "NONE") and c.laddr}
    except (psutil.AccessDenied, OSError):
        return set()


_docker_ver: list = []


def docker_version() -> str:
    if DEV:
        return "26.1.5"
    if not _docker_ver:
        try:
            _docker_ver.append(ct.docker("version", "--format", "{{.Server.Version}}", timeout=10).strip())
        except HTTPException:
            return ""
    return _docker_ver[0]


def blocked(meta: dict) -> str | None:
    """Why an app can't be installed on this NAS (e.g. it needs a newer Docker than Debian ships)."""
    req = meta.get("requires_app")
    if req and _install_meta(req) is None:
        other = catalog().get(req, {}).get("name", req)
        return f"Install {other} first - this app uses it."
    need = meta.get("min_docker")
    have = docker_version()
    if need and have and spk.vkey(have) < spk.vkey(need):
        return (f"Needs Docker {need} or newer; this NAS has Docker {have} (Debian's version). "
                "It will work once Cairnstone can use a newer Docker.")
    return None


def _busy(meta: dict, jobs: list[dict]) -> dict | None:
    """An install or start of this app still at work (downloading its images can take a while). (pure; tested)"""
    for j in jobs:
        for what, word in (("Install", "installing"), ("Start", "starting")):
            if j["title"] == f"{what} {meta['name']}":
                return {"job": j["id"], "what": word}
    return None


def _app_view(meta: dict, status: dict, jobs: list[dict] | None = None) -> dict:
    inst = _install_meta(meta["id"])
    st = status.get(project(meta["id"]), "")
    out = {k: meta.get(k) for k in ("id", "name", "description", "port", "path", "scheme", "holds_data", "media_folders")}
    if meta.get("port") and not meta.get("https") and f'"127.0.0.1:{meta["port"]}:' in meta.get("compose", ""):
        out["port"] = None              # (only other parts of the NAS talk to it - e.g. Speech to text: no page to open)
    out["blocked"] = None if inst is not None else blocked(meta)
    out["fields"] = [{**f, "default": fill(f.get("default", ""), "")} for f in meta.get("fields", [])]
    out.update(installed=inst is not None, running="running" in st, status=st or ("not started" if inst is not None else ""),
               project=project(meta["id"]), notes=(inst or {}).get("notes"))
    out["busy"] = None if out["running"] else _busy(meta, jobs or [])
    return out


@router.get("")
def list_apps(user=Depends(current_user)):
    status = _compose_status()
    jobs = [] if DEV else ct.running_jobs()
    views = [_app_view(m, status, jobs) for m in catalog().values()]
    if not user.get("admin"):            # notes hold generated passwords (database root etc.)
        for v in views:
            v["notes"] = None
    return views


@router.get("/graphics")
def graphics_card(_=Depends(require_admin)):
    """The graphics card install questions pick for ("gpu" choices): "new" = an NVIDIA GeForce 20 / GTX 16 series or
    newer, "old" = an older NVIDIA card, "none"; ready = driver and container support installed."""
    from . import hardware
    st = hardware.nvidia_state()
    if not st:
        return {"kind": "none", "card": "", "ready": False}
    return {"kind": "new" if st["plan"] == "nvidia-open" else "old", "card": st["cards"][0],
            "ready": bool(hardware.nvidia_compute())}


# ---------- Synology app alternatives ----------

def _spk_index() -> dict[str, dict]:
    """Best offer per package across the package sources: newest compatible, else newest (with why_not)."""
    best: dict[str, dict] = {}
    for src in spk.load_sources():
        try:
            feed = spk.fetch_feed(src)
        except Exception:
            continue
        for p in feed:
            cur = best.get(p["package"])
            if cur is None or (p["compatible"], spk.vkey(p["version"])) > (cur["compatible"], spk.vkey(cur["version"])):
                best[p["package"]] = p
    return best


@router.get("/alternatives")
def alternatives(user=Depends(current_user)):
    alts = json.load(open(os.path.join(CATALOG_DIR, "alternatives.json")))
    apps = catalog()
    status = _compose_status()
    offers = _spk_index()
    installed = {p["package"]: p for p in spk.installed_list()}
    for a in alts:
        for o in a["options"]:
            if o["kind"] == "spk":
                p, i = offers.get(o["package"]), installed.get(o["package"])
                o.update(name=(p or {}).get("dname") or (i or {}).get("dname") or o["package"],
                         description=(p or {}).get("desc") or (i or {}).get("desc", ""), thumbnail=(p or {}).get("thumbnail"),
                         version=(p or {}).get("version"), source=(p or {}).get("source"),
                         available=bool(p and p["compatible"]), why_not=(p or {}).get("why_not"), installed=i is not None, running=bool(i and i.get("running")),
                         url=(i or {}).get("url"))
            elif o["kind"] == "container":
                o.update(_app_view(apps[o["app"]], status), available=True)
                if not user.get("admin"):
                    o["notes"] = None
            else:
                o.update(available=True, installed=True)
    return alts


class InstallBody(BaseModel):
    fields: dict[str, str] = {}


def answers(meta: dict, given: dict[str, str]) -> dict[str, str]:
    out = {}
    for f in meta.get("fields", []):
        v = (given.get(f["key"]) or fill(f.get("default", ""), "")).strip()
        if not v or not re.match(f.get("pattern", r"^[^\n\r$`\\\"']{1,200}$"), v) or any(c in v for c in "\n\r$`\"'\\"):
            raise HTTPException(400, f"please check: {f['label']}")
        out[f["key"]] = v
    return out


NGINX_APP_SITE = "/etc/nginx/sites-enabled/cairnstone-app-{id}.conf"


def https_site(meta: dict, ipv6: bool) -> str:
    """nginx in front of an app that needs HTTPS ("https" in the catalog)."""
    port, up = int(meta["https"]["port"]), int(meta["https"]["upstream"])
    listen = [f"    listen {port} ssl;"] + ([f"    listen [::]:{port} ssl;"] if ipv6 else [])
    return "\n".join([
        f"# Generated by Cairnstone for the app {meta['id']} (Package Center). Changes here are overwritten.",
        f"map $http_upgrade $cyn_app_{meta['id']}_connection {{ default upgrade; '' close; }}",
        "server {", *listen, "    server_name _;",
        "    ssl_certificate /etc/cairnstone/tls/cert.pem;", "    ssl_certificate_key /etc/cairnstone/tls/key.pem;",
        "    ssl_protocols TLSv1.2 TLSv1.3;", "    client_max_body_size 1G;",
        "    error_page 497 =301 https://$host:$server_port$request_uri;",   # an old http:// bookmark lands on https
        "    location / {", f"        proxy_pass http://127.0.0.1:{up};", "        proxy_http_version 1.1;",
        "        proxy_set_header Upgrade $http_upgrade;", f"        proxy_set_header Connection $cyn_app_{meta['id']}_connection;",
        "        proxy_set_header Host $http_host;", "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;", "        proxy_set_header X-Forwarded-Proto https;",
        "        proxy_read_timeout 3600s;", "    }", "}", ""])


def https_script(meta: dict) -> str:
    """Shell steps (run in the install job, as root) that put nginx in front of the app."""
    if not meta.get("https"):
        return ""
    site = NGINX_APP_SITE.format(id=meta["id"])
    return ("if ! command -v nginx >/dev/null; then echo 'Installing nginx...'; apt-get update -q || true; "
            "DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends nginx; "
            "[ -e /etc/nginx/sites-enabled/cairnstone-web.conf ] || rm -f /etc/nginx/sites-enabled/default; fi; "
            f"printf '%s' \"$CYN_SITE\" > {site}.new && mv {site}.new {site}; "
            f"if ! nginx -t; then rm -f {site}; echo 'nginx rejected the configuration'; exit 1; fi; "
            "systemctl enable nginx >/dev/null 2>&1; systemctl reload-or-restart nginx; ")


def _grant_shares(meta: dict) -> None:
    for name, uid in (meta.get("share_uids") or {}).items():
        path = shares_mod.ensure_share(name, [], f"Created for {meta['name']}")
        uid = int(uid)
        shares_mod.setfacl_tree(["-m", f"u:{uid}:rwX,d:u:{uid}:rwX"], path)


def _start_cmd(meta: dict) -> list[str]:
    compose = ["docker", "compose", "-p", project(meta["id"]), "up", "-d", "--no-recreate"]
    if meta.get("https"):
        compose = ["env", f"CYN_SITE={https_site(meta, os.path.exists('/proc/net/if_inet6'))}", "sh", "-c",
                   "set -e; " + https_script(meta) + '"$@"', "sh", *compose]
    return _with_ai_first(meta, compose)


def _with_ai_first(meta: dict, cmd: list[str]) -> list[str]:
    """An app on the local AI's network (Hermes, Perplexica, OpenHands...) can't start while the Open WebUI app is
    stopped - its network is gone then ("network app-openwebui_default ... could not be found"). Start that first."""
    if meta["id"] == "openwebui" or "app-openwebui_default" not in meta.get("compose", ""):
        return cmd
    d = _app_dir("openwebui")
    if not d or not os.path.isfile(os.path.join(d, "compose.yaml")):
        return cmd
    return ["sh", "-c", 'echo "Starting Open WebUI + Ollama first (this app uses its AI)..."; '
            'docker compose -p app-openwebui -f "$0/compose.yaml" up -d --no-recreate || true; exec "$@"', d, *cmd]


def _fresh(meta: dict, cmd: list[str]) -> list[str]:
    """For an install: first remove containers an earlier try left with this app's names (a stopped "first-model"
    helper, a half-made container) - otherwise Docker refuses with "the container name ... is already in use".
    Only containers go: the app's files and data are in its folder and stay."""
    proj = project(meta["id"])
    return ["sh", "-c", f"docker ps -aq --filter name=^/{proj}- | xargs -r docker rm -f >/dev/null; exec \"$@\"", "sh", *cmd]


def _write_app(meta: dict, secret: str, notes: str, fields: dict) -> str:
    compose = fill(meta["compose"], secret, lambda n: shares_mod.ensure_share(n, [], f"Created for {meta['name']}"), fields)
    _grant_shares(meta)
    if meta.get("media_folders"):            # (like on a Synology: every shared folder can be picked in the app)
        try:
            compose = set_media_folders(compose, [s["path"] for s in _share_list()])
        except ValueError:
            pass
    d = _app_dir(meta["id"], create=True)
    os.makedirs(d, exist_ok=True)
    write_atomic(os.path.join(d, "compose.yaml"), compose)
    write_json(os.path.join(d, META), {"id": meta["id"], "notes": notes, "secret": secret, "holds_data": bool(meta.get("holds_data")),
                                       **({"media_all": True} if meta.get("media_folders") else {})})
    os.chmod(os.path.join(d, META), 0o600)
    return d


def prepare_install(app_id: str) -> str:
    """Write an app's project (compose file, secret) without starting it - for features that install an app
    as part of their own setup job (e.g. Office in File Station). Returns the project folder."""
    meta = catalog()[app_id]
    secret = secrets.token_urlsafe(15).replace("-", "x").replace("_", "y")
    if DEV:
        _dev_installed[app_id] = {"notes": "", "secret": secret}
        return ""
    busy = host_ports(meta) & (listening_ports() | set(ct.used_host_ports()))
    if busy:
        raise HTTPException(409, f"port(s) {', '.join(map(str, sorted(busy)))} already in use on this NAS")
    return _write_app(meta, secret, fill(meta.get("notes", ""), secret), {})


@router.post("/{app_id}/install")
def install(app_id: str, body: InstallBody | None = None, _=Depends(require_admin)):
    meta = catalog().get(app_id)
    if not meta:
        raise HTTPException(404, "unknown app")
    if not load_pools():
        raise HTTPException(400, "create a storage pool first")
    if _install_meta(app_id) is not None:
        raise HTTPException(409, f"{meta['name']} is already installed (Container Manager → Projects → {project(app_id)})")
    if blocked(meta):
        raise HTTPException(400, blocked(meta))
    fields = answers(meta, (body or InstallBody()).fields)
    secret = secrets.token_urlsafe(15).replace("-", "x").replace("_", "y")
    if not DEV:   # reinstall over kept data: reuse the passwords its databases were created with
        try:
            kept = json.load(open(os.path.join(_app_dir(app_id), META)))["secret"]
            if isinstance(kept, str) and re.fullmatch(r"[A-Za-z0-9]{8,64}", kept):   # (it goes into YAML)
                secret = kept
        except (OSError, ValueError, KeyError, TypeError):
            pass
    notes = fill(meta.get("notes", ""), secret, fields=fields)
    if "${GPU:compute}" in meta["compose"]:
        from .hardware import nvidia_compute
        card = nvidia_compute()
        notes = (notes + "\n\n" if notes else "") + (
            f"Graphics card: {card} - the app runs on it, nothing to switch on." if card else
            "No NVIDIA graphics card with its driver: the app runs on the processor (slower). "
            "With a card, install its driver in Control Panel > Hardware & Power first, then this app.")
    elif "${GPU}" in meta["compose"]:
        from .hardware import video_accel
        v = video_accel()
        notes = (notes + "\n\n" if notes else "") + (
            f"Hardware transcoding: {v['name'] or v['kind']} is available to the app. "
            + (f"In Jellyfin choose Dashboard > Playback > Transcoding > Hardware acceleration: {v['jellyfin_setting']}."
               if meta["id"] == "jellyfin" else "Turn on hardware-accelerated transcoding in the app's settings.")
            if v["kind"] else "No video hardware for transcoding was found: videos are converted by the CPU.")
    if DEV:
        _dev_installed[app_id] = {"notes": notes}
        print(f"[dev] would install {app_id}:\n{fill(meta['compose'], secret, lambda n: '/volume1/' + n, fields)}")
        return {"ok": True, "job": None, "notes": notes}
    busy = host_ports(meta) & (listening_ports() | set(ct.used_host_ports()))
    if busy:
        raise HTTPException(409, f"port(s) {', '.join(map(str, sorted(busy)))} already in use on this NAS "
                                 "(another app, Web Station or a system service). Stop it first, or install the app "
                                 "from Container Manager with different ports.")
    d = _write_app(meta, secret, notes, fields)
    jid = ct.start_job(f"Install {meta['name']}", _fresh(meta, _start_cmd(meta)), cwd=d)
    return {"ok": True, "job": jid, "notes": notes}


@router.post("/{app_id}/start")
def start(app_id: str, _=Depends(require_admin)):
    """Start an installed app that isn't running (stopped, or its containers never came up - an install that failed
    half-way, a Docker that was reinstalled). The job's log shows Docker's own words if it still can't start."""
    meta = catalog().get(app_id)
    if not meta:
        raise HTTPException(404, "unknown app")
    if DEV:
        return {"ok": True, "job": None}
    d = _app_dir(app_id)
    if not d or not os.path.isfile(os.path.join(d, "compose.yaml")):
        raise HTTPException(404, "not installed")
    busy = _busy(meta, ct.running_jobs())
    if busy:        # (a second start on top would fight the first one for the container names)
        return {"ok": True, "job": busy["job"]}
    cmd = _start_cmd(meta) if meta.get("holds_data") else _fresh(meta, _start_cmd(meta))   # (data inside: never remove)
    return {"ok": True, "job": ct.start_job(f"Start {meta['name']}", cmd, cwd=d)}


@router.post("/{app_id}/uninstall")
def uninstall(app_id: str, delete_data: bool = False, _=Depends(require_admin)):
    meta = catalog().get(app_id)
    if not meta:
        raise HTTPException(404, "unknown app")
    if DEV:
        _dev_installed.pop(app_id, None)
        return {"ok": True}
    d = _app_dir(app_id)
    if not d or not os.path.isdir(d):
        raise HTTPException(404, "not installed")
    if meta.get("holds_data") and not delete_data:
        # its data is inside the container: stop it and keep it (Container Manager can start it again)
        subprocess.run(["docker", "compose", "-p", project(app_id), "stop"], cwd=d, capture_output=True, timeout=300)
        return {"ok": True, "kept": True}
    subprocess.run(["docker", "compose", "-p", project(app_id), "down", "--remove-orphans"], cwd=d, capture_output=True, timeout=300)
    # (and any container of the app "down" didn't take - e.g. one made by an install still running at the time)
    subprocess.run(["sh", "-c", f"docker ps -aq --filter name=^/{project(app_id)}- | xargs -r docker rm -f"], capture_output=True, timeout=120)
    if meta.get("https"):
        site = NGINX_APP_SITE.format(id=app_id)
        if os.path.exists(site):
            os.remove(site)
            subprocess.run(["systemctl", "reload", "nginx"], capture_output=True)
    if delete_data:
        shutil.rmtree(d, ignore_errors=True)
    else:   # keep the data for a later reinstall
        os.replace(os.path.join(d, "compose.yaml"), os.path.join(d, "compose.yaml.removed"))
    return {"ok": True}


# ---------- media folders (Jellyfin, Plex: which shared folders the app may see) ----------
# Each chosen shared folder is given to the container at the same path it has on the NAS (/volume1/Movies),
# read-only, so paths in the app match File Station. Catalog apps say "media_folders": true.

_VOL = re.compile(r"^([ \t]*)-[ \t]*['\"]?(/(?!(?:dev|proc|sys|run)(?:/|:))[^:'\"\n]+):(/[^:'\"\n]+?)(?::r[ow])?['\"]?[ \t]*$", re.M)


def media_folders(text: str) -> list[str]:
    """The host paths given at their own path (a media folder line)."""
    return [m.group(2).rstrip("/") for m in _VOL.finditer(text) if m.group(2).rstrip("/") == m.group(3).rstrip("/")]


def set_media_folders(text: str, paths: list[str]) -> str:
    """compose.yaml with exactly these media folder lines (others left alone). New ones go after the last folder line."""
    for p in paths:
        if not re.fullmatch(r"/[A-Za-z0-9._/ -]+", p) or ".." in p.split("/"):
            raise ValueError("unexpected folder path")
    keep = set(paths)
    out, have = [], set()
    for ln in text.split("\n"):
        m = _VOL.fullmatch(ln)
        if m and m.group(2).rstrip("/") == m.group(3).rstrip("/"):
            p = m.group(2).rstrip("/")
            if p not in keep or p in have:
                continue                    # (dropped, or a duplicate)
            have.add(p)
        out.append(ln)
    text = "\n".join(out)
    add = [p for p in paths if p not in have]
    if not add:
        return text
    lines = list(_VOL.finditer(text))
    if not lines:
        raise ValueError("can't find the app's folders in its compose file - add the folder in Container Manager")
    last = lines[-1]
    return text[:last.end()] + "".join(f"\n{last.group(1)}- {p}:{p}:ro" for p in add) + text[last.end():]


def _share_list() -> list[dict]:
    return [{"name": s["name"], "path": s["path"].rstrip("/")} for s in shares_mod.load()
            if not s.get("cipher") and s["name"] not in ("docker", "homes") and s.get("path")]


@router.get("/{app_id}/folders")
def get_folders(app_id: str, _=Depends(require_admin)):
    meta = catalog().get(app_id)
    if not meta or not meta.get("media_folders"):
        raise HTTPException(404, "this app doesn't take media folders")
    if DEV:
        chosen = _dev_installed.get(app_id, {}).get("folders", [])
        every = _dev_installed.get(app_id, {}).get("media_all", True)
    else:
        every = bool((_install_meta(app_id) or {}).get("media_all", True))     # (installed before the choice: all)
        d = _app_dir(app_id)
        try:
            text = open(os.path.join(d, "compose.yaml")).read()
        except OSError:
            raise HTTPException(404, "not installed")
        chosen = media_folders(text)
    shares = _share_list()
    by_path = {s["path"]: s["name"] for s in shares}
    # (folders the app had from the start, under another name inside it: /volume1/video -> /media/video)
    fixed = [] if DEV else [{"name": by_path[m.group(2).rstrip("/")], "inside": m.group(3)} for m in _VOL.finditer(text)
                            if m.group(2).rstrip("/") in by_path and m.group(2).rstrip("/") != m.group(3).rstrip("/")]
    return {"shares": shares, "chosen": chosen, "fixed": fixed, "all": every}


class Folders(BaseModel):
    all: bool = False                     # every shared folder, now and later
    shares: list[str] = []


@router.put("/{app_id}/folders")
def put_folders(app_id: str, body: Folders, _=Depends(require_admin)):
    meta = catalog().get(app_id)
    if not meta or not meta.get("media_folders"):
        raise HTTPException(404, "this app doesn't take media folders")
    known = {s["name"]: s["path"] for s in _share_list()}
    bad = [n for n in body.shares if n not in known]
    if bad:
        raise HTTPException(400, "no such shared folder: " + ", ".join(bad))
    paths = list(known.values()) if body.all else [known[n] for n in body.shares]
    if DEV:
        _dev_installed.setdefault(app_id, {}).update(folders=paths, media_all=body.all)
        return {"ok": True, "job": None}
    d = _app_dir(app_id)
    f = os.path.join(d, "compose.yaml") if d else ""
    if not f or not os.path.isfile(f):
        raise HTTPException(404, "not installed")
    try:
        new = set_media_folders(open(f).read(), paths)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _set_media_all(d, body.all)
    if new == open(f).read():
        return {"ok": True, "job": None}
    write_atomic(f, new)
    jid = ct.start_job(f"{meta['name']}: media folders", ["docker", "compose", "-p", project(app_id), "up", "-d"], cwd=d)
    return {"ok": True, "job": jid}


def _set_media_all(d: str, on: bool) -> None:
    p = os.path.join(d, META)
    try:
        m = json.load(open(p))
    except (OSError, ValueError):
        m = {}
    if bool(m.get("media_all")) != on:
        m["media_all"] = on
        write_json(p, m)
        os.chmod(p, 0o600)


def refresh_media_apps() -> None:
    """A shared folder was added or removed: apps set to "all shared folders" follow (restarted only if changed)."""
    if DEV:
        return
    paths = [s["path"] for s in _share_list()]
    for app_id, meta in catalog().items():
        inst = _install_meta(app_id)
        if not meta.get("media_folders") or inst is None or not inst.get("media_all", True):
            continue
        d = _app_dir(app_id)
        f = os.path.join(d, "compose.yaml")
        try:
            old = open(f).read()
            new = set_media_folders(old, paths)
        except (OSError, ValueError):
            continue
        if new != old:
            write_atomic(f, new)
            ct.start_job(f"{meta['name']}: media folders", ["docker", "compose", "-p", project(app_id), "up", "-d"], cwd=d)
