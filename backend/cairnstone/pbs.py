"""Proxmox Backup Server on the NAS: Proxmox VE hosts back up their VMs and containers here (incremental,
deduplicated, file-level and live restore from the Proxmox side).

Proxmox Backup Server is Proxmox's own open-source software (AGPL-3.0). It runs in a container built on the NAS from
Proxmox's repository (data/pbs/Dockerfile: the signing key is checked against its published checksum) - its packages
want a mail server and recommend replacing the network tools, which the NAS itself shouldn't get. Its datastore is a
folder in a shared folder (so it's covered by snapshots and Backup to another NAS); its settings live in
/var/lib/cairnstone/pbs.

What Cairnstone sets up: the datastore, a user and API tokens (one for Proxmox VE to back up with, one for this page
to read the dashboard with - audit rights only), and the clean-up jobs (prune with the keep rules, garbage collection,
verification). Everything else is in Proxmox Backup Server's own web interface (port 8007).
"""
import hashlib
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import safepath
from . import shares as shares_mod
from .auth import require_admin
from .m365 import safe_name
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/pbs", tags=["pbs"])

DIR = os.path.join(STATE_DIR, "pbs")
CFG = os.path.join(DIR, "config.json")
LOG = os.path.join(DIR, "install.log")
ETC, LIB, VLOG = (os.path.join(DIR, x) for x in ("etc", "lib", "log"))
UNIT = "cyn-pbs-setup"
NAME = "cairnstone-pbs"
IMAGE = "cynthology/pbs:4"
SRC = os.path.join(os.path.dirname(__file__), "data", "pbs")
USER = "cynthology@pbs"
STORE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$")
_lock = threading.Lock()


def config() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"share": c.get("share", ""), "folder": c.get("folder", "Proxmox Backup"), "store": c.get("store", "nas"),
            "port": int(c.get("port", 8007)), "monitor": c.get("monitor", ""), "installed": bool(c.get("installed", False)),
            "keep_last": int(c.get("keep_last", 3)), "keep_daily": int(c.get("keep_daily", 7)), "keep_weekly": int(c.get("keep_weekly", 4)),
            "keep_monthly": int(c.get("keep_monthly", 6)), "keep_yearly": int(c.get("keep_yearly", 0)),
            "verify": bool(c.get("verify", True))}


def _save(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = CFG + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
        json.dump(c, f)
    os.replace(tmp, CFG)


def _docker(*args: str, check: bool = True, timeout: int = 120) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
    return r.stdout


def manager(*args: str, check: bool = True) -> str:
    """proxmox-backup-manager in the container."""
    return _docker("exec", NAME, "proxmox-backup-manager", *args, check=check)


def token(name: str) -> str:
    """A new API token of our user -> its secret (the command prints 'Result: {...}')."""
    out = manager("user", "generate-token", USER, name)
    data = json.loads(out[out.index("{"):out.rindex("}") + 1])
    return data["value"]


def running() -> bool:
    if DEV:
        return False
    try:
        return _docker("inspect", "-f", "{{.State.Running}}", NAME, check=False).strip() == "true"
    except (OSError, subprocess.TimeoutExpired):
        return False


def datastore_path(c: dict) -> str:
    s = next((x for x in shares_mod.load() if x["name"] == c["share"]), None)
    if not s:
        raise RuntimeError(f"the shared folder '{c['share']}' doesn't exist")
    if s.get("encrypted") and not shares_mod.unlocked(s):
        raise RuntimeError(f"the shared folder '{c['share']}' is locked")
    folder = "/".join(safe_name(p) for p in c["folder"].split("/") if p) or "Proxmox Backup"
    root = os.path.realpath(s["path"])
    fd = safepath.open_dir(root, root)
    try:
        os.close(safepath.makedirs_at(fd, folder, 0o2770))    # (created through folders opened without following links)
    finally:
        os.close(fd)
    path = os.path.join(root, folder)
    if os.path.realpath(path) != path:
        raise RuntimeError("the datastore folder is a link - refusing to use it")
    return path


def fingerprint() -> str:
    """SHA-256 fingerprint of the server's certificate - what Proxmox VE asks for when adding the storage."""
    try:
        with open(os.path.join(ETC, "proxy.pem")) as f:
            pem = f.read()
    except OSError:
        return ""
    h = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


# ---------- setting up (in a transient unit: building the image takes minutes) ----------

def start_container(c: dict) -> None:
    path = datastore_path(c)
    for d in (ETC, LIB, VLOG):
        os.makedirs(d, mode=0o700, exist_ok=True)
    _docker("rm", "-f", NAME, check=False)
    _docker("run", "-d", "--name", NAME, "--restart", "unless-stopped", "--hostname", "pbs",
            "--network", "host", "--stop-timeout", "60",          # (host network: port 8007 is under the NAS's firewall)
            "--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER",
            "--cap-add", "SETUID", "--cap-add", "SETGID", "--cap-add", "KILL", "--cap-add", "NET_BIND_SERVICE",   # (its API listens on local port 82)
            "--security-opt", "no-new-privileges",
            "--tmpfs", "/run:rw,nosuid,nodev,mode=0755",                   # (it keeps shared memory there)
            "-v", f"{ETC}:/etc/proxmox-backup", "-v", f"{LIB}:/var/lib/proxmox-backup", "-v", f"{VLOG}:/var/log/proxmox-backup",
            "-v", f"{path}:/datastore", IMAGE)
    src = _docker("inspect", "-f", '{{range .Mounts}}{{if eq .Destination "/datastore"}}{{.Source}}{{end}}{{end}}', NAME, check=False).strip()
    if src != path or os.path.realpath(path) != path:          # (swapped for a link in between: stop at once)
        _docker("rm", "-f", NAME, check=False)
        raise RuntimeError("the datastore folder changed while starting - refusing to use it")
    for _ in range(90):
        if manager("datastore", "list", check=False) != "" or _docker("exec", NAME, "test", "-S", "/run/proxmox-backup/api.sock", check=False) == "":
            if subprocess.run(["docker", "exec", NAME, "proxmox-backup-manager", "datastore", "list"], capture_output=True).returncode == 0:
                return
        time.sleep(2)
    raise RuntimeError("Proxmox Backup Server didn't start - see the log")


def _jobs(c: dict) -> None:
    """The clean-up: prune with the keep rules (daily), garbage collection (daily), verification (weekly)."""
    store = c["store"]
    keep = []
    for k in ("last", "daily", "weekly", "monthly", "yearly"):
        n = c[f"keep_{k}"]
        if n:
            keep += [f"--keep-{k}", str(n)]
    if not keep:
        keep = ["--keep-last", "1"]
    existing = manager("prune-job", "list", "--output-format", "json", check=False)
    have = {j.get("id") for j in json.loads(existing or "[]")} if existing.strip().startswith("[") else set()
    if "cyn-prune" in have:
        manager("prune-job", "remove", "cyn-prune")
    manager("prune-job", "create", "cyn-prune", "--store", store, "--schedule", "daily", *keep)
    manager("datastore", "update", store, "--gc-schedule", "daily")
    vj = manager("verify-job", "list", "--output-format", "json", check=False)
    vhave = {j.get("id") for j in json.loads(vj or "[]")} if vj.strip().startswith("[") else set()
    if c["verify"] and "cyn-verify" not in vhave:
        manager("verify-job", "create", "cyn-verify", "--store", store, "--schedule", "sat 03:00", "--ignore-verified", "true",
                "--outdated-after", "30")
    elif not c["verify"] and "cyn-verify" in vhave:
        manager("verify-job", "remove", "cyn-verify")


KEY_URL = "https://enterprise.proxmox.com/debian/proxmox-archive-keyring-trixie.gpg"
KEY_SHA256 = "136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45"     # (as published in Proxmox's documentation)


def build_context(dest: str) -> None:
    """The Dockerfile, the entrypoint and Proxmox's signing key - downloaded here (HTTPS, checked) and checked
    against its published checksum."""
    import shutil
    for n in ("Dockerfile", "entrypoint.sh"):
        shutil.copy(os.path.join(SRC, n), os.path.join(dest, n))
    key = os.path.join(dest, "proxmox-archive-keyring.gpg")
    r = subprocess.run(["curl", "-fsSL", "--proto", "=https", "--max-time", "60", "-o", key, KEY_URL], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("couldn't download Proxmox's signing key: " + r.stderr.strip()[-200:])
    with open(key, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != KEY_SHA256:
            raise RuntimeError("Proxmox's signing key isn't the expected one - not installing")


def setup(log=print) -> None:
    import tempfile
    c = config()
    log("building the Proxmox Backup Server container (from Proxmox's repository - this takes a few minutes)…")
    with tempfile.TemporaryDirectory() as ctxdir:
        build_context(ctxdir)
        r = subprocess.run(["docker", "build", "--pull", "-t", IMAGE, ctxdir], capture_output=True, text=True, timeout=3600)
    for line in (r.stdout + r.stderr).splitlines()[-40:]:
        log("  " + line)
    if r.returncode != 0:
        raise RuntimeError("building the container failed (see above)")
    log("starting it…")
    start_container(c)
    stores = json.loads(manager("datastore", "list", "--output-format", "json") or "[]")
    if not any(s.get("name") == c["store"] for s in stores):
        log(f"creating the datastore '{c['store']}' in {c['share']}/{c['folder']}…")
        manager("datastore", "create", c["store"], "/datastore")
    users = json.loads(manager("user", "list", "--output-format", "json") or "[]")
    if not any(u.get("userid") == USER for u in users):
        manager("user", "create", USER, "--comment", "Managed by Cairnstone")
    # (a token gets only what both it and its user have: the user may back up and read; each token gets its part)
    for role in ("DatastoreBackup", "DatastoreAudit"):
        manager("acl", "update", f"/datastore/{c['store']}", role, "--auth-id", USER)
    if c["monitor"]:                                         # (a re-run: is the token still there?)
        toks = manager("user", "list-tokens", USER, "--output-format", "json", check=False)
        if "cynmonitor" not in toks:
            c["monitor"] = ""
    if not c["monitor"]:
        c["monitor"] = token("cynmonitor")
        manager("acl", "update", f"/datastore/{c['store']}", "DatastoreAudit", "--auth-id", f"{USER}!cynmonitor")
    _jobs(c)
    c["installed"] = True
    _save(c)
    log("done")


def run_setup() -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(LOG, "w") as lf:
        def say(msg):
            print(f"{time.strftime('%H:%M:%S')} {msg}", file=lf, flush=True)
        try:
            setup(say)
        except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as e:
            say(f"failed: {e}")
            sys.exit(1)


def _setup_running() -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


# ---------- the dashboard (Proxmox Backup Server's API, with the read-only token) ----------

def api(path: str) -> dict | list:
    c = config()
    try:
        with open(os.path.join(ETC, "proxy.pem")) as f:
            pem = f.read()
    except OSError:
        raise RuntimeError("not set up yet")
    ctx = ssl.create_default_context(cadata=pem)          # (exactly this server's certificate)
    ctx.check_hostname = False
    ctx.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    req = urllib.request.Request(f"https://127.0.0.1:{c['port']}/api2/json{path}",
                                 headers={"Authorization": f"PBSAPIToken={USER}!cynmonitor:{c['monitor']}"})
    with urllib.request.urlopen(req, context=ctx, timeout=20) as r:
        return json.loads(r.read())["data"]


# ---------- API ----------

class Settings(BaseModel):
    share: str = Field(max_length=100)
    folder: str = Field("Proxmox Backup", max_length=200)
    store: str = Field("nas", max_length=32)
    keep_last: int = Field(3, ge=0, le=1000)
    keep_daily: int = Field(7, ge=0, le=1000)
    keep_weekly: int = Field(4, ge=0, le=1000)
    keep_monthly: int = Field(6, ge=0, le=1000)
    keep_yearly: int = Field(0, ge=0, le=100)
    verify: bool = True


@router.get("")
def overview(_=Depends(require_admin)):
    c = config()
    out = {"config": {k: v for k, v in c.items() if k != "monitor"}, "running": running(), "setting_up": _setup_running(),
           "fingerprint": fingerprint(), "user": USER, "shares": [x["name"] for x in shares_mod.load() if not x.get("usb") and not x.get("homes")],
           "docker": DEV or os.path.exists("/usr/bin/docker"), "groups": [], "usage": None, "error": ""}
    if c["installed"] and out["running"]:
        try:
            out["groups"] = api(f"/admin/datastore/{c['store']}/groups")
            st = api(f"/admin/datastore/{c['store']}/status")
            out["usage"] = {"used": st.get("used"), "total": st.get("total"), "avail": st.get("avail")}
        except (OSError, RuntimeError, ValueError, KeyError) as e:
            out["error"] = str(e)
    return out


@router.put("/settings")
def put_settings(b: Settings, _=Depends(require_admin)):
    s = next((x for x in shares_mod.load() if x["name"] == b.share), None)
    if not s or s.get("usb"):
        raise HTTPException(400, "choose a shared folder for the backups")
    if not STORE_RE.match(b.store):
        raise HTTPException(400, "datastore name: letters, digits, - and _ (2-32)")
    folder = "/".join(safe_name(p) for p in b.folder.split("/") if p.strip() and p.strip() not in (".", ".."))
    with _lock:
        c = config()
        if c["installed"] and (b.share != c["share"] or (folder or "Proxmox Backup") != c["folder"] or b.store != c["store"]):
            raise HTTPException(409, "the datastore's place and name can't change once it's set up")
        c.update(share=b.share, folder=folder or "Proxmox Backup", store=b.store, verify=b.verify,
                 **{k: getattr(b, k) for k in ("keep_last", "keep_daily", "keep_weekly", "keep_monthly", "keep_yearly")})
        _save(c)
    if c["installed"] and running() and not DEV:
        try:
            _jobs(c)
        except RuntimeError as e:
            raise HTTPException(500, f"saved, but updating the clean-up jobs failed: {e}")
    return overview(None)


@router.post("/setup")
def post_setup(_=Depends(require_admin)):
    c = config()
    if not c["share"]:
        raise HTTPException(400, "choose a shared folder first")
    if DEV:
        raise HTTPException(400, "not available in development mode")
    if _setup_running():
        raise HTTPException(409, "already setting up")
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemd-run", f"--unit={UNIT}", "--collect", f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.pbs", "setup"])
    return {"ok": True}


@router.get("/log")
def get_log(_=Depends(require_admin)):
    try:
        with open(LOG, errors="replace") as f:
            return {"log": f.read()[-60000:], "running": _setup_running()}
    except FileNotFoundError:
        return {"log": "", "running": _setup_running()}


@router.post("/token")
def new_token(_=Depends(require_admin)):
    """A (new) API token for Proxmox VE - shown once. Its rights: back up to the datastore, and read and restore what
    it backed up itself."""
    c = config()
    if not (c["installed"] and running()):
        raise HTTPException(400, "set up Proxmox Backup Server first")
    name = "pve-" + secrets.token_hex(3)
    try:
        secret = token(name)
        manager("acl", "update", f"/datastore/{c['store']}", "DatastoreBackup", "--auth-id", f"{USER}!{name}")
    except (RuntimeError, ValueError) as e:
        raise HTTPException(500, f"couldn't create the token: {e}")
    return {"username": f"{USER}!{name}", "secret": secret, "datastore": c["store"], "fingerprint": fingerprint(), "port": c["port"]}


def set_password(user: str, password: str) -> None:
    """A Proxmox Backup Server (pbs realm) password: hashed here (SHA-512 crypt, the password given to openssl on
    stdin) and written to its shadow.json - never on a command line, where other processes could read it."""
    r = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=password + "\n", capture_output=True, text=True, timeout=30)
    h = r.stdout.strip()
    if r.returncode != 0 or not h.startswith("$6$"):
        raise RuntimeError("couldn't hash the password")
    path = os.path.join(ETC, "shadow.json")
    try:
        with open(path) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d[user] = h
    tmp = path + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
        json.dump(d, f)
    os.replace(tmp, path)


class AdminPw(BaseModel):
    password: str = Field(min_length=10, max_length=200)


@router.post("/admin-password")
def admin_password(b: AdminPw, _=Depends(require_admin)):
    """A login for Proxmox Backup Server's own web interface (admin@pbs, full rights)."""
    if not running():
        raise HTTPException(400, "set up Proxmox Backup Server first")
    try:
        users = json.loads(manager("user", "list", "--output-format", "json") or "[]")
        if not any(u.get("userid") == "admin@pbs" for u in users):
            manager("user", "create", "admin@pbs", "--comment", "Administrator (password set in Cairnstone)")
        manager("acl", "update", "/", "Admin", "--auth-id", "admin@pbs")
        set_password("admin", b.password)
    except (RuntimeError, ValueError, OSError) as e:
        raise HTTPException(500, str(e))
    return {"ok": True}


@router.post("/restart")
def restart(_=Depends(require_admin)):
    if DEV:
        return {"ok": True}
    _docker("restart", NAME, check=False, timeout=180)
    return {"ok": True}


if __name__ == "__main__":
    if sys.argv[1:2] == ["setup"]:
        run_setup()
    else:
        print("usage: python3 -m cairnstone.pbs setup")
