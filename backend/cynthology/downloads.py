"""Download Station: HTTP(S), FTP, BitTorrent and magnet downloads into shared folders, with aria2.

aria2 runs as its own unprivileged account (cyn-download) in a hardened systemd service
(cyn-aria2.service: nothing writable but the volumes, where the file system's permissions apply),
controlled over JSON-RPC on 127.0.0.1 with a secret token. It may write only into the folders downloads
were started for (an ACL entry each). Every task belongs to the user who started it: users see their
own downloads (administrators see all), choose a destination they can write to, and get the finished
files (handed over to them, like an upload).
"""
import base64
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import files, safepath
from .auth import require_admin
from .privileges import require_app
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/downloads", tags=["downloads"])
DL_USER = require_app("download")
DIR = os.path.join(STATE_DIR, "downloads")
CFG = os.path.join(DIR, "config.json")
TASKS = os.path.join(DIR, "tasks.json")            # gid -> {owner, dest (File Station path), real, added, name}
SESSION = os.path.join(DIR, "aria2.session")
CONF = os.path.join(DIR, "aria2.conf")
UNIT = "cyn-aria2"
UNIT_FILE = "/etc/systemd/system/cyn-aria2.service"
SVC = "cyn-download"
PORT = 6800
INSTALL_UNIT = "cynthology-download-install"
DEFAULTS = {"max_active": 3, "down_kbps": 0, "up_kbps": 0, "seed_ratio": 1.0, "seed_hours": 24, "bt_port": 51413}
_lock = threading.Lock()


def installed() -> bool:
    return DEV or os.path.exists("/usr/bin/aria2c")


def config() -> dict:
    try:
        return {**DEFAULTS, **json.load(open(CFG))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def _secret() -> str:
    c = config()
    if not c.get("secret"):
        c["secret"] = secrets.token_urlsafe(24)
        _save_cfg(c)
    return c["secret"]


def _save_cfg(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    fd = os.open(CFG + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(c, f, indent=1)
    os.replace(CFG + ".new", CFG)


def _tasks() -> dict:
    try:
        return json.load(open(TASKS))
    except (OSError, ValueError):
        return {}


def _save_tasks(t: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(TASKS + ".new", "w") as f:
        json.dump(t, f)
    os.replace(TASKS + ".new", TASKS)


# ---------- the aria2 service (pure renderers: unit tested) ----------

def render_conf(c: dict, secret: str) -> str:
    return "\n".join([
        "# Managed by Cynthology (Download Station)",
        "enable-rpc=true", "rpc-listen-all=false", f"rpc-listen-port={PORT}", f"rpc-secret={secret}",
        "continue=true", "auto-file-renaming=true", "allow-overwrite=false", "file-allocation=falloc",
        f"max-concurrent-downloads={int(c['max_active'])}",
        f"max-overall-download-limit={int(c['down_kbps'])}K", f"max-overall-upload-limit={int(c['up_kbps'])}K",
        f"seed-ratio={float(c['seed_ratio'])}", f"seed-time={int(float(c['seed_hours']) * 60)}",
        f"listen-port={int(c['bt_port'])}", f"dht-listen-port={int(c['bt_port'])}",
        "enable-dht=true", "bt-enable-lpd=true", "follow-torrent=mem", "bt-save-metadata=false",
        "max-connection-per-server=4", "split=4", "min-split-size=4M",
        f"save-session=/var/lib/cyn-download/aria2.session", "save-session-interval=30",
        "input-file=/var/lib/cyn-download/aria2.session", "force-save=false",
        "check-certificate=true", "summary-interval=0", "console-log-level=warn", ""])


def render_unit() -> str:
    return "\n".join([
        "# Managed by Cynthology (Download Station)", "[Unit]", "Description=Cynthology Download Station (aria2)",
        "After=network-online.target local-fs.target", "Wants=network-online.target", "",
        "[Service]", f"User={SVC}", f"Group={SVC}", "UMask=0002",
        "ExecStartPre=/bin/sh -c 'touch /var/lib/cyn-download/aria2.session'",
        "ExecStart=/usr/bin/aria2c --conf-path=/var/lib/cyn-download/aria2.conf",
        "Restart=on-failure", "StateDirectory=cyn-download", "StateDirectoryMode=0700",
        "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes",
        "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes", "RestrictSUIDSGID=yes",
        "LockPersonality=yes", "RestrictNamespaces=yes", "CapabilityBoundingSet=", "AmbientCapabilities=",
        "ReadWritePaths=-/volume1 -/volume2 -/volume3 -/volume4 -/volume5 -/volume6 -/volume7 -/volume8",
        "Nice=10", "IOSchedulingClass=idle", "", "[Install]", "WantedBy=multi-user.target", ""])


def apply() -> None:
    """Write aria2's configuration and (re)start it."""
    if DEV:
        return
    c = config()
    os.makedirs("/var/lib/cyn-download", exist_ok=True)
    conf = render_conf(c, _secret())
    path = "/var/lib/cyn-download/aria2.conf"
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(conf)
    os.replace(path + ".new", path)
    run(["chown", "-R", f"{SVC}:{SVC}", "/var/lib/cyn-download"], check=False)
    with open(UNIT_FILE, "w") as f:
        f.write(render_unit())
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", UNIT], check=False)
    run(["systemctl", "restart", UNIT])


def rpc(method: str, *params):
    if DEV:
        return [] if method.startswith("aria2.tell") else "0" * 16
    body = json.dumps({"jsonrpc": "2.0", "id": "c", "method": method, "params": [f"token:{_secret()}", *params]}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/jsonrpc", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        out = json.loads(e.read() or b"{}")
    except OSError as e:
        raise HTTPException(503, f"Download Station isn't running ({e})")
    if "error" in out:
        raise HTTPException(400, out["error"].get("message", "aria2 error"))
    return out["result"]


# ---------- install / settings ----------

@router.get("/status")
def status(user=Depends(DL_USER)):
    active = not DEV and subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0
    inst = not DEV and subprocess.run(["systemctl", "is-active", "--quiet", INSTALL_UNIT]).returncode == 0
    c = {k: v for k, v in config().items() if k != "secret"}
    return {"installed": installed() and not inst, "installing": inst, "running": DEV or active, "config": c, "admin": user["admin"]}


@router.post("/install")
def install(_=Depends(require_admin)):
    if installed():
        apply()
        return {"ok": True}
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q || true; "
              "apt-get install -y -q --no-install-recommends aria2; "
              f"id {SVC} >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d /var/lib/cyn-download {SVC}; "
              "cd /opt/cynthology/backend && CYN_STATE=/var/lib/cynthology python3 -c 'from cynthology import downloads; downloads.apply()'")
    run(["systemd-run", f"--unit={INSTALL_UNIT}", "--collect", "sh", "-c", script])
    return {"ok": True}


class Settings(BaseModel):
    max_active: int = Field(3, ge=1, le=20)
    down_kbps: int = Field(0, ge=0, le=10_000_000)
    up_kbps: int = Field(0, ge=0, le=10_000_000)
    seed_ratio: float = Field(1.0, ge=0, le=100)
    seed_hours: float = Field(24, ge=0, le=24 * 365)
    bt_port: int = Field(51413, ge=1024, le=65535)


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    c = {**config(), **body.model_dump()}
    _save_cfg(c)
    apply()
    return {"ok": True}


# ---------- tasks ----------

def _grant(real: str) -> None:
    """Let the download account write into this one folder (its own ACL entry; the folder's default
    entries make new files readable for everybody who can read the folder)."""
    if DEV:
        return
    run(["setfacl", "-m", f"u:{SVC}:rwx", real], check=False)


def _real_dest(user: dict, dest: str) -> tuple[dict, str]:
    share, full = files.resolve(user, dest, write=True)
    if not os.path.isdir(full):
        raise HTTPException(400, "choose a folder")
    if share["name"] == "home" or share.get("encrypted"):
        raise HTTPException(400, "downloads go into a shared folder (not home or an encrypted folder)")
    return share, full


class Add(BaseModel):
    urls: list[str] = []
    torrent: str = ""                 # a .torrent file, base64
    dest: str                         # File Station folder


URL_RE = re.compile(r"(https?|ftp|sftp)://\S{3,4000}|magnet:\?\S{10,8000}")


@router.post("")
def add(body: Add, user=Depends(DL_USER)):
    urls = [u.strip() for u in body.urls if u.strip()]
    if not urls and not body.torrent:
        raise HTTPException(400, "add a link or a .torrent file")
    if any(not URL_RE.fullmatch(u) for u in urls):
        raise HTTPException(400, "links must start with http://, https://, ftp://, sftp:// or magnet:?")
    _, real = _real_dest(user, body.dest)
    _grant(real)
    gids = []
    for u in urls:
        gids.append(rpc("aria2.addUri", [u], {"dir": real}))
    if body.torrent:
        try:
            raw = base64.b64decode(body.torrent, validate=True)
        except ValueError:
            raise HTTPException(400, "not a .torrent file")
        if not raw.startswith(b"d") or len(raw) > 10 << 20:
            raise HTTPException(400, "not a .torrent file")
        gids.append(rpc("aria2.addTorrent", body.torrent, [], {"dir": real}))
    with _lock:
        t = _tasks()
        for g in gids:
            t[g] = {"owner": user["user"], "dest": body.dest.strip("/"), "real": real, "added": int(time.time())}
        _save_tasks(t)
    return {"ok": True, "gids": gids}


KEYS = ["gid", "status", "totalLength", "completedLength", "uploadLength", "downloadSpeed", "uploadSpeed", "files",
        "bittorrent", "errorMessage", "numSeeders", "connections", "followedBy", "infoHash", "dir"]


def _all() -> list[dict]:
    out = rpc("aria2.tellActive", KEYS) + rpc("aria2.tellWaiting", 0, 1000, KEYS) + rpc("aria2.tellStopped", 0, 1000, KEYS)
    return out


def _name(d: dict) -> str:
    bt = d.get("bittorrent") or {}
    if bt.get("info", {}).get("name"):
        return bt["info"]["name"]
    fs = d.get("files") or []
    if fs and fs[0].get("path"):
        return os.path.basename(fs[0]["path"])
    if fs and fs[0].get("uris"):
        return fs[0]["uris"][0]["uri"].split("?")[0].rstrip("/").rsplit("/", 1)[-1] or "download"
    return "download"


def _hand_over(t: dict, d: dict) -> None:
    """Finished: the files go to the user who started the download (owner, group users)."""
    if DEV or t.get("handed"):
        return
    import grp
    import pwd
    try:
        uid, gid = pwd.getpwnam(t["owner"]).pw_uid, grp.getgrnam("users").gr_gid
    except KeyError:
        return
    for f in d.get("files", []):
        p = f.get("path") or ""
        if not p.startswith(t["real"].rstrip("/") + "/"):
            continue
        top = os.path.join(t["real"], os.path.relpath(p, t["real"]).split("/")[0])
        try:
            fd, name = safepath.open_parent(t["real"], top)
        except HTTPException:
            continue
        try:
            st = safepath.lstat_at(fd, name)
            if st is None:
                continue
            os.chown(name, uid, gid, dir_fd=fd, follow_symlinks=False)
            if os.path.isdir(os.path.join(f"/proc/self/fd/{fd}", name)):
                run(["chown", "-R", "-h", f"{uid}:{gid}", os.path.join(t["real"], name)], check=False)
        finally:
            os.close(fd)
    t["handed"] = True


@router.get("")
def list_tasks(user=Depends(DL_USER)):
    with _lock:
        t = _tasks()
        out, changed = [], False
        for d in _all():
            g = d["gid"]
            meta = t.get(g)
            if meta is None:
                # (a torrent's metadata download continues as a new task: inherits the owner)
                parent = next((m for m in t.values() if g in m.get("children", [])), None)
                if not parent:
                    continue
                meta = t[g] = {**{k: parent[k] for k in ("owner", "dest", "real")}, "added": parent["added"]}
                changed = True
            for child in d.get("followedBy") or []:
                if child not in meta.setdefault("children", []):
                    meta["children"].append(child)
                    changed = True
            if not user["admin"] and meta["owner"].lower() != user["user"].lower():
                continue
            if d["status"] == "complete" and not meta.get("handed") and not d.get("followedBy"):
                _hand_over(meta, d)
                changed = True
            total, done = int(d.get("totalLength", 0)), int(d.get("completedLength", 0))
            speed = int(d.get("downloadSpeed", 0))
            name = _name(d)
            meta_phase = bool(d.get("followedBy")) or name.startswith("[METADATA]")
            out.append({"gid": g, "name": name.removeprefix("[METADATA]"), "status": d["status"], "owner": meta["owner"], "dest": meta["dest"],
                        "total": total, "done": done, "down": speed, "up": int(d.get("uploadSpeed", 0)),
                        "uploaded": int(d.get("uploadLength", 0)), "eta": (total - done) // speed if speed and total else None,
                        "torrent": bool(d.get("bittorrent")), "seeders": int(d.get("numSeeders", 0) or 0),
                        "peers": int(d.get("connections", 0) or 0), "error": d.get("errorMessage") or "",
                        "metadata": meta_phase, "added": meta.get("added")})
        if changed:
            _save_tasks(t)
    out.sort(key=lambda x: -(x["added"] or 0))
    return out


def _mine(user: dict, gid: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{16}", gid):
        raise HTTPException(400, "bad task")
    meta = _tasks().get(gid)
    if not meta or (not user["admin"] and meta["owner"].lower() != user["user"].lower()):
        raise HTTPException(404, "no such download")
    return meta


@router.post("/{gid}/{action}")
def task_action(gid: str, action: str, user=Depends(DL_USER)):
    _mine(user, gid)
    if action == "pause":
        rpc("aria2.pause", gid)
    elif action == "resume":
        rpc("aria2.unpause", gid)
    else:
        raise HTTPException(404, "unknown action")
    return {"ok": True}


@router.delete("/{gid}")
def remove(gid: str, delete_files: bool = False, user=Depends(DL_USER)):
    """Remove a task. delete_files: also what it downloaded so far (an unfinished download's files are
    useless; a finished one's stay unless asked)."""
    meta = _mine(user, gid)
    try:
        d = rpc("aria2.tellStatus", gid, KEYS)
    except HTTPException:
        d = {}
    for m in ("aria2.forceRemove", "aria2.removeDownloadResult"):
        try:
            rpc(m, gid)
        except HTTPException:
            pass
    if delete_files and d:
        for f in d.get("files", []):
            p = f.get("path") or ""
            for q in (p, p + ".aria2"):
                if q.startswith(meta["real"].rstrip("/") + "/"):
                    try:
                        fd, name = safepath.open_parent(meta["real"], q)
                        try:
                            safepath.remove_at(fd, name)
                        finally:
                            os.close(fd)
                    except (HTTPException, OSError):
                        pass
    with _lock:
        t = _tasks()
        t.pop(gid, None)
        _save_tasks(t)
    return {"ok": True}


@router.post("/clear-finished")
def clear_finished(user=Depends(DL_USER)):
    with _lock:
        t = _tasks()
        for d in rpc("aria2.tellStopped", 0, 1000, ["gid", "status"]):
            meta = t.get(d["gid"])
            if d["status"] in ("complete", "removed") and meta and (user["admin"] or meta["owner"].lower() == user["user"].lower()):
                try:
                    rpc("aria2.removeDownloadResult", d["gid"])
                except HTTPException:
                    pass
                t.pop(d["gid"], None)
        _save_tasks(t)
    return {"ok": True}
