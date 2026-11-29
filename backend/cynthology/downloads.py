"""Download Station: HTTP(S), FTP, BitTorrent and magnet downloads into shared folders, with aria2.

aria2 runs as its own unprivileged account (cyn-download) in a hardened systemd service
(cyn-aria2.service: nothing writable but the volumes, where the file system's permissions apply),
controlled over JSON-RPC on 127.0.0.1 with a secret token. It writes ONLY into its own staging folders
<volume>/@cyn-downloads/<task> (nothing in the shared folders): when a download is complete, the files
are copied (instant on Btrfs) into the folder the user chose - by root, without following any link,
owned by that user. Its new outgoing connections to the NAS itself and to private networks are
blocked (no reaching services that trust local addresses), unless downloads from the local network
are allowed in the settings. Every task belongs to the user who started it: users see their own
downloads (administrators see all) and choose a destination they can write to.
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
from .util import DEV, run, STATE_DIR, write_atomic, write_json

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
DEFAULTS = {"max_active": 3, "down_kbps": 0, "up_kbps": 0, "seed_ratio": 1.0, "seed_hours": 24, "bt_port": 51413, "allow_lan": False}
STAGE = "@cyn-downloads"
NFT = "/etc/cynthology/download-firewall.nft"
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
    write_json(TASKS + ".new", t)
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
        f"ExecStartPre=+-/usr/sbin/nft -f {NFT}",
        "ExecStart=/usr/bin/aria2c --conf-path=/var/lib/cyn-download/aria2.conf",
        "Restart=on-failure", "StateDirectory=cyn-download", "StateDirectoryMode=0700",
        "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes",
        "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes", "RestrictSUIDSGID=yes",
        "LockPersonality=yes", "RestrictNamespaces=yes", "CapabilityBoundingSet=", "AmbientCapabilities=",
        "ReadWritePaths=" + " ".join(f"-/volume{i}/{STAGE}" for i in range(1, 17)),
        "Nice=10", "IOSchedulingClass=idle", "", "[Install]", "WantedBy=multi-user.target", ""])


def render_nft(uid: int, allow_lan: bool) -> str:
    """Outgoing rules for the download account (pure; unit tested): no new connections to the NAS itself or
    to private networks (services there trust local addresses) - DNS excepted."""
    v4 = ["127.0.0.0/8", "169.254.0.0/16", "100.64.0.0/10", "0.0.0.0/8"] + ([] if allow_lan else ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"])
    v6 = ["::1", "fe80::/10"] + ([] if allow_lan else ["fc00::/7"])
    return "\n".join([
        "# Managed by Cynthology (Download Station)", "table inet cynthology_dl", "delete table inet cynthology_dl",
        "table inet cynthology_dl {", "  chain output {", "    type filter hook output priority filter; policy accept;",
        f"    meta skuid {int(uid)} udp dport 53 accept", f"    meta skuid {int(uid)} tcp dport 53 accept",
        f"    meta skuid {int(uid)} ct state new ip daddr {{ {', '.join(v4)} }} reject",
        f"    meta skuid {int(uid)} ct state new ip6 daddr {{ {', '.join(v6)} }} reject", "  }", "}", ""])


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
    import pwd
    os.makedirs(os.path.dirname(NFT), exist_ok=True)
    write_atomic(NFT, render_nft(pwd.getpwnam(SVC).pw_uid, bool(c.get("allow_lan"))))
    for i in range(1, 17):                # (staging folders on every volume there is, before aria2 starts)
        if os.path.ismount(f"/volume{i}") and not os.path.lexists(f"/volume{i}/{STAGE}"):
            os.mkdir(f"/volume{i}/{STAGE}", 0o711)
    write_atomic(UNIT_FILE, render_unit())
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
    allow_lan: bool = False           # downloads from addresses on your own network (off: blocked)


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    c = {**config(), **body.model_dump()}
    _save_cfg(c)
    apply()
    return {"ok": True}


# ---------- tasks ----------

def _staging(real: str) -> str:
    """A new, empty folder only the download account (and root) can use, on the destination's volume."""
    if DEV:
        d = os.path.join(DIR, "stage", secrets.token_hex(6))
        os.makedirs(d)
        return d
    vol = "/" + real.strip("/").split("/")[0]                 # (/volumeN)
    base = os.path.join(vol, STAGE)
    if not os.path.lexists(base):
        # aria2 may only write below the staging folders that existed when it started (ReadWritePaths):
        # a volume's first one needs a restart (it saves and resumes its other downloads)
        os.makedirs(base, mode=0o711, exist_ok=True)
        run(["systemctl", "restart", UNIT], check=False)
        for _ in range(30):
            try:
                rpc("aria2.getVersion")
                break
            except HTTPException:
                time.sleep(1)
    st = os.lstat(base)
    if st.st_uid != 0 or not os.path.isdir(base) or os.path.islink(base):
        raise HTTPException(500, f"{base} isn't a folder of the system")
    import pwd
    d = os.path.join(base, secrets.token_hex(8))
    os.mkdir(d, 0o700)
    pw = pwd.getpwnam(SVC)
    os.chown(d, pw.pw_uid, pw.pw_gid)
    return d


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
    share, real = _real_dest(user, body.dest)
    gids, stages = [], []
    for u in urls:
        stages.append(_staging(real))
        gids.append(rpc("aria2.addUri", [u], {"dir": stages[-1]}))
    if body.torrent:
        try:
            raw = base64.b64decode(body.torrent, validate=True)
        except ValueError:
            raise HTTPException(400, "not a .torrent file")
        if not raw.startswith(b"d") or len(raw) > 10 << 20:
            raise HTTPException(400, "not a .torrent file")
        stages.append(_staging(real))
        gids.append(rpc("aria2.addTorrent", body.torrent, [], {"dir": stages[-1]}))
    with _lock:
        t = _tasks()
        for g, st in zip(gids, stages):
            t[g] = {"owner": user["user"], "dest": body.dest.strip("/"), "real": real, "root": os.path.realpath(share["path"]),
                    "staging": st, "added": int(time.time())}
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


def _hand_over(t: dict) -> None:
    """Complete: copy what's in the task's staging folder into the folder the user chose - by root, with the
    link-safe file operations (links are copied as links, never followed; device files etc. not at all),
    owned by that user, under a free name. The staging copy stays for seeding until the task is removed."""
    if DEV:
        t["handed"] = True
        return
    import grp
    import pwd
    try:
        owner = (pwd.getpwnam(t["owner"]).pw_uid, grp.getgrnam("users").gr_gid)
    except KeyError:
        return
    try:
        sfd = os.open(t["staging"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    copied = []
    try:
        dfd = safepath.open_dir(t["root"], t["real"])
        try:
            for name in sorted(os.listdir(sfd)):
                if name.endswith(".aria2"):
                    continue
                target, n = name, 1
                while safepath.lstat_at(dfd, target) is not None:
                    n += 1
                    base, ext = os.path.splitext(name)
                    target = f"{base} ({n}){ext}"
                safepath.copy_at(sfd, name, dfd, target, owner=owner)
                copied.append(target)
        finally:
            os.close(dfd)
    except (HTTPException, OSError) as e:
        t["error"] = f"couldn't put the files into /{t['dest']}: {getattr(e, 'detail', e)}"
    finally:
        os.close(sfd)
    t["copied"] = copied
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
                meta = t[g] = {**{k: parent[k] for k in ("owner", "dest", "real", "root", "staging") if k in parent}, "added": parent["added"]}
                changed = True
            for child in d.get("followedBy") or []:
                if child not in meta.setdefault("children", []):
                    meta["children"].append(child)
                    changed = True
            if not user["admin"] and meta["owner"].lower() != user["user"].lower():
                continue
            total, done = int(d.get("totalLength", 0)), int(d.get("completedLength", 0))
            finished = d["status"] == "complete" or (d.get("bittorrent") and d["status"] == "active" and total and done >= total)
            if finished and not meta.get("handed") and not d.get("followedBy") and meta.get("staging") and meta.get("root"):
                meta["handed"] = "copying"           # (big files on a non-Btrfs volume take a while: in the background)
                threading.Thread(target=_hand_over_saved, args=(g,), daemon=True).start()
                changed = True
            speed = int(d.get("downloadSpeed", 0))
            name = _name(d)
            meta_phase = bool(d.get("followedBy")) or name.startswith("[METADATA]")
            out.append({"gid": g, "name": name.removeprefix("[METADATA]"), "status": d["status"], "owner": meta["owner"], "dest": meta["dest"],
                        "total": total, "done": done, "down": speed, "up": int(d.get("uploadSpeed", 0)),
                        "uploaded": int(d.get("uploadLength", 0)), "eta": (total - done) // speed if speed and total else None,
                        "torrent": bool(d.get("bittorrent")), "seeders": int(d.get("numSeeders", 0) or 0),
                        "peers": int(d.get("connections", 0) or 0), "error": d.get("errorMessage") or "",
                        "metadata": meta_phase, "added": meta.get("added"),
                        "delivered": meta.get("handed") is True, "deliver_error": meta.get("error", "")})
        if changed:
            _save_tasks(t)
    out.sort(key=lambda x: -(x["added"] or 0))
    return out


def _hand_over_saved(gid: str) -> None:
    t = _tasks().get(gid)
    if not t:
        return
    _hand_over(t)
    with _lock:
        all_ = _tasks()
        if gid in all_:
            all_[gid].update({k: t[k] for k in ("handed", "copied", "error") if k in t})
            _save_tasks(all_)


def _drop_staging(meta: dict) -> None:
    st = meta.get("staging") or ""
    if STAGE in st.split("/") or DEV:
        import shutil
        shutil.rmtree(st, ignore_errors=True)       # (rmtree never follows links)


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
    if delete_files:          # (what was delivered into the user's folder - by its delivered names)
        from . import files
        try:                  # (only while the user may still write there - access can change after the download)
            files.resolve(user, meta["dest"], write=True)
            dfd = safepath.open_dir(meta["root"], meta["real"])
        except (HTTPException, OSError):
            dfd = None
        if dfd is not None:
            try:
                for name in meta.get("copied", []):
                    try:
                        safepath.remove_at(dfd, name)
                    except OSError:
                        pass
            finally:
                os.close(dfd)
    if not any(m.get("staging") == meta.get("staging") for k, m in _tasks().items() if k != gid):
        _drop_staging(meta)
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
                gone = t.pop(d["gid"], None)
                if gone and not any(m.get("staging") == gone.get("staging") for m in t.values()):
                    _drop_staging(gone)
        _save_tasks(t)
    return {"ok": True}
