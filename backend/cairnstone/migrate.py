"""Migration Assistant: bring shared folders, users, groups and home folders over from a Synology (or another
Linux NAS) - with standard tools only: SSH + rsync, and optionally DSM's own web API for share permissions.

  1. connect: host, SSH port, an administrator account. The SSH host key's fingerprint is shown and must be
     confirmed (stored in <state>/migrate/known_hosts); every later connection checks it strictly.
  2. discover: shared folders (folders on /volume*), home folders, users and groups (/etc/passwd, /etc/group)
     and - optionally, over HTTPS with the certificate pinned the same way - each folder's permissions.
  3. start: users and groups are created here (new passwords, shown once), shared folders created with the
     chosen permissions, then copied by rsync in a background job (cairnstone-migrate) with progress.
  4. sync again: copies what changed since (e.g. just before switching over), optionally also deleting
     what was deleted on the old NAS.
  5. verify: reads every file on both NAS boxes and compares the contents (rsync --checksum, changing nothing),
     listing what is missing here, what differs and what exists only here - proof before the old NAS is wiped.

Copies never carry setuid/setgid bits, device files or Synology's metadata folders (@eaDir, #recycle...).
Files keep their owner by user name; names that don't exist here end up owned by root:users. The old NAS's
password is only kept for a running copy (in a root-only file, removed when it ends).
"""
import hashlib
import json
import os
import pwd
import grp
import re
import secrets
import shlex
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, run, STATE_DIR, valid_name, write_atomic, write_json

router = APIRouter(prefix="/api/migrate", tags=["migrate"])
DIR = os.path.join(STATE_DIR, "migrate")
KNOWN = os.path.join(DIR, "known_hosts")
STATE = os.path.join(DIR, "state.json")
JOB = os.path.join(DIR, "job.json")
LOG = os.path.join(DIR, "copy.log")
UNIT = "cairnstone-migrate"
EXCLUDE = ["@eaDir", "#recycle", "#snapshot", "@tmp", "@sharebin", "@SynoResource", "*@SynoResource", "@SynoEAStream",
           ".SynologyWorkingDirectory", ".DS_Store", "Thumbs.db", "@Recycle", ".@__thumb"]
SKIP_DIRS = {"homes", "lost+found", "@appstore", "@database", "@docker", "@S2S", "@synologydrive", "@tmp", "@userpreference"}
SKIP_USERS = {"admin", "guest", "root", "nobody"}
HOST_RE = re.compile(r"^[A-Za-z0-9.:\-\[\]]{1,253}$")


def _state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(s: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    write_json(STATE + ".new", s)
    os.replace(STATE + ".new", STATE)


class Source(BaseModel):
    host: str = Field(..., max_length=253)
    port: int = Field(22, ge=1, le=65535)
    user: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=512)
    base: str = Field("/volume[0-9]*", max_length=200)     # where the shared folders are (glob)


def _check_source(s: Source) -> None:
    if not HOST_RE.fullmatch(s.host) or s.host.startswith("-"):
        raise HTTPException(400, "enter the old NAS's address (name or IP)")
    if not re.fullmatch(r"[A-Za-z0-9._@\\-]+", s.user) or s.user.startswith("-"):
        raise HTTPException(400, "bad user name")
    if not s.base.startswith("/") or any(c in s.base for c in "'\"`$;&|<>\n\\"):
        raise HTTPException(400, "the folder must be an absolute path (e.g. /volume1)")


# ---------- SSH ----------

def host_key(host: str, port: int) -> dict:
    """The old NAS's SSH host key(s) and the SHA256 fingerprint shown to the user."""
    r = subprocess.run(["ssh-keyscan", "-T", "10", "-p", str(port), "-t", "ed25519,ecdsa,rsa", "--", host],
                       capture_output=True, text=True, timeout=30)
    lines = [ln for ln in r.stdout.splitlines() if ln and not ln.startswith("#")]
    if not lines:
        raise HTTPException(400, f"no SSH server answers at {host}:{port} - on a Synology turn on Control Panel > "
                                 "Terminal & SNMP > Enable SSH service")
    fp = subprocess.run(["ssh-keygen", "-lf", "-", "-E", "sha256"], input="\n".join(lines) + "\n", capture_output=True, text=True)
    return {"lines": lines, "fingerprints": sorted({ln.split()[1] for ln in fp.stdout.splitlines() if len(ln.split()) > 1})}


def _ssh_base(port: int) -> list[str]:
    return ["ssh", "-p", str(port), "-o", f"UserKnownHostsFile={KNOWN}", "-o", "StrictHostKeyChecking=yes",
            "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive",
            "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30"]


def ssh(src: Source, script: str, timeout: int = 120) -> str:
    env = {"SSHPASS": src.password, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": DIR}
    r = subprocess.run(["sshpass", "-e", *_ssh_base(src.port), "--", f"{src.user}@{src.host}", script],
                       capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode == 5 or "Permission denied" in r.stderr:
        raise HTTPException(401, "the old NAS didn't accept that user name and password")
    if "Host key verification failed" in r.stderr or "REMOTE HOST IDENTIFICATION HAS CHANGED" in r.stderr:
        raise HTTPException(409, "the old NAS's SSH key isn't the one you confirmed - connect again and check the fingerprint")
    if r.returncode not in (0, 1):
        raise HTTPException(502, f"couldn't run commands on the old NAS: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


DISCOVER = r"""
echo @@SHARES; for d in {base}; do [ -d "$d" ] || continue; for s in "$d"/*/; do [ -d "$s" ] && echo "$s"; done; done
echo @@HOMES; for d in {base}; do for h in "$d"/homes/*/; do [ -d "$h" ] && echo "$h"; done; done
echo @@PASSWD; cat /etc/passwd
echo @@GROUP; cat /etc/group
echo @@VERSION; cat /etc.defaults/VERSION 2>/dev/null | grep -E '^(productversion|majorversion|minorversion)=' ; uname -n
echo @@DF; df -kP {base} 2>/dev/null
"""


def parse_discovery(out: str, local_users: set[str]) -> dict:
    """The remote script's output -> shares, homes, users, groups (pure; unit tested)."""
    sec, parts = None, {}
    for ln in out.splitlines():
        if ln.startswith("@@"):
            sec = ln[2:]
            parts[sec] = []
        elif sec:
            parts[sec].append(ln)
    shares = []
    for p in parts.get("SHARES", []):
        p = p.rstrip("/")
        name = os.path.basename(p)
        if not name or name in SKIP_DIRS or name.startswith(("@", "#", ".")):
            continue
        shares.append({"name": name, "path": p, "volume": os.path.dirname(p)})
    homes = {os.path.basename(p.rstrip("/")): p.rstrip("/") for p in parts.get("HOMES", [])}
    users, groups = [], []
    for ln in parts.get("PASSWD", []):
        f = ln.split(":")
        if len(f) < 7 or not f[2].isdigit():
            continue
        uid = int(f[2])
        if uid < 1000 or uid >= 60000 or f[0].lower() in SKIP_USERS or f[0].startswith(("_", "@")):
            continue
        users.append({"name": f[0], "uid": uid, "full_name": f[4].split(",")[0][:80], "home": f[0] in homes,
                      "exists": f[0] in local_users})
    names = {u["name"] for u in users}
    for ln in parts.get("GROUP", []):
        f = ln.split(":")
        if len(f) < 4 or not f[2].isdigit():
            continue
        gid = int(f[2])
        if gid < 1000 or gid >= 4294967294 or f[0] in ("nogroup", "users", "administrators") or f[0] in names:
            continue                                  # (per-user groups of the same name: not real groups)
        groups.append({"name": f[0], "members": [m for m in f[3].split(",") if m]})
    version = " ".join(parts.get("VERSION", [])).replace('"', "")
    return {"shares": shares, "homes": homes, "users": users, "groups": groups, "system": version.strip()[:120]}


# ---------- DSM permissions (optional) ----------

def dsm_certificate(host: str, port: int) -> dict:
    pem = ssl.get_server_certificate((host, port), timeout=10)
    der = ssl.PEM_cert_to_DER_cert(pem)
    fp = hashlib.sha256(der).hexdigest().upper()
    return {"pem": pem, "fingerprint": ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))}


def _pinned_context(pem: str) -> ssl.SSLContext:
    """Verify the server against exactly the certificate the user confirmed (self-signed or not)."""
    ctx = ssl.create_default_context(cadata=pem)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    ctx.check_hostname = False                    # (an IP address usually - the pinned certificate is the check)
    return ctx


def map_permissions(items: list[dict], group: bool) -> tuple[list[str], list[str]]:
    """DSM permission rows -> (read, write) lists; only explicit allow counts, deny wins (pure)."""
    read, write = [], []
    for it in items:
        name = str(it.get("name", ""))
        if not name or it.get("is_deny") or name.lower() in ("administrators", "admin", "guest"):
            continue
        who = ("@" + name) if group else name
        if it.get("is_writable"):
            write.append(who)
        elif it.get("is_readonly"):
            read.append(who)
    return read, write


def dsm_permissions(host: str, port: int, pem: str, user: str, password: str, otp: str, shares: list[str]) -> dict:
    ctx = _pinned_context(pem)
    base = f"https://{host if ':' not in host else '[' + host + ']'}:{port}/webapi"

    def call(path: str, **q) -> dict:
        url = f"{base}/{path}?" + urllib.parse.urlencode(q)
        with urllib.request.urlopen(url, context=ctx, timeout=30) as r:
            return json.load(r)
    q = {"api": "SYNO.API.Auth", "version": "3", "method": "login", "account": user, "passwd": password,
         "session": "Cairnstone", "format": "sid"}
    if otp:
        q["otp_code"] = otp
    try:
        login = call("auth.cgi", **q)
    except (OSError, ValueError) as e:
        raise HTTPException(502, f"couldn't reach DSM: {e}")
    if not login.get("success"):
        code = (login.get("error") or {}).get("code")
        raise HTTPException(401, "DSM needs the 2-step code" if code in (403, 406) else f"DSM refused the sign-in (code {code})")
    sid = login["data"]["sid"]
    out = {}
    try:
        for name in shares:
            read, write = [], []
            for kind, is_group in (("local_user", False), ("local_group", True)):
                try:
                    d = call("entry.cgi", api="SYNO.Core.Share.Permission", version="1", method="list", name=name,
                             user_group_type=kind, offset="0", limit="1000", _sid=sid)
                except (OSError, ValueError):
                    continue
                if d.get("success"):
                    r_, w_ = map_permissions(d.get("data", {}).get("items", []), is_group)
                    read += r_
                    write += w_
            out[name] = {"read_users": read, "write_users": write}
    finally:
        try:
            call("auth.cgi", api="SYNO.API.Auth", version="3", method="logout", session="Cairnstone", _sid=sid)
        except (OSError, ValueError):
            pass
    return out


# ---------- API: connect / discover ----------

class Connect(Source):
    fingerprint: str = ""                # the one the user confirmed (empty: just show it)


@router.post("/connect")
def connect(body: Connect, _=Depends(require_admin)):
    _check_source(body)
    k = host_key(body.host, body.port)
    if not body.fingerprint:
        return {"confirm": k["fingerprints"]}
    if body.fingerprint not in k["fingerprints"]:
        raise HTTPException(409, "the SSH key changed meanwhile - check the fingerprint again")
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    write_atomic(KNOWN, "\n".join(k["lines"]) + "\n")
    out = ssh(body, DISCOVER.replace("{base}", body.base))
    found = parse_discovery(out, {p.pw_name for p in pwd.getpwall()} if not DEV else set())
    if not found["shares"] and not found["homes"]:
        raise HTTPException(404, f"no folders found in {body.base} - check the folder, and that this account may read them")
    s = _state()
    s.update({"source": {"host": body.host, "port": body.port, "user": body.user, "base": body.base,
                         "fingerprint": body.fingerprint}, "found": found})
    _save(s)
    return found


class DsmCert(BaseModel):
    port: int = Field(5001, ge=1, le=65535)


@router.post("/dsm-certificate")
def dsm_cert(body: DsmCert, _=Depends(require_admin)):
    src = _state().get("source")
    if not src:
        raise HTTPException(400, "connect first")
    try:
        c = dsm_certificate(src["host"], body.port)
    except OSError as e:
        raise HTTPException(502, f"no HTTPS answer from DSM at port {body.port}: {e}")
    return {"fingerprint": c["fingerprint"]}


class DsmPerms(BaseModel):
    port: int = Field(5001, ge=1, le=65535)
    fingerprint: str
    password: str
    otp: str = Field("", max_length=10)


@router.post("/dsm-permissions")
def dsm_perms(body: DsmPerms, _=Depends(require_admin)):
    s = _state()
    src, found = s.get("source"), s.get("found")
    if not src or not found:
        raise HTTPException(400, "connect first")
    c = dsm_certificate(src["host"], body.port)
    if c["fingerprint"] != body.fingerprint:
        raise HTTPException(409, "DSM's certificate changed meanwhile - check the fingerprint again")
    perms = dsm_permissions(src["host"], body.port, c["pem"], src["user"], body.password, body.otp, [x["name"] for x in found["shares"]])
    s["permissions"] = perms
    _save(s)
    return perms


# ---------- API: start / sync / status ----------

class ShareChoice(BaseModel):
    source: str                           # the folder's name on the old NAS
    name: str                             # its name here
    access: str = Field("users", pattern="^(users|admins|dsm)$")


class Start(BaseModel):
    password: str = Field(..., min_length=1, max_length=512)   # the old NAS's (for the copy; not stored after)
    pool_id: int
    shares: list[ShareChoice] = Field(default_factory=list, max_length=500)
    users: list[str] = Field(default_factory=list, max_length=2000)
    groups: list[str] = Field(default_factory=list, max_length=500)
    homes: bool = True


def _new_password() -> str:
    return secrets.token_urlsafe(10) + "-7a"


def _make_users(found: dict, names: list[str], group_names: list[str]) -> list[dict]:
    from . import users as users_mod
    made = []
    want = {n.lower() for n in names}
    local = {p.pw_name for p in pwd.getpwall()} if not DEV else set()
    for u in found["users"]:
        if u["name"].lower() not in want or u["name"] in local:
            continue
        valid_name(u["name"], "username")
        pw = _new_password()
        users_mod.create_user(users_mod.UserCreate(name=u["name"], password=pw, full_name=u["full_name"]))
        made.append({"name": u["name"], "password": pw})
    for g in found["groups"]:
        if g["name"] not in group_names:
            continue
        valid_name(g["name"], "group name")
        if not DEV:
            try:
                grp.getgrnam(g["name"])
            except KeyError:
                run(["groupadd", g["name"]])
            for m in g["members"]:
                try:
                    pwd.getpwnam(m)
                except KeyError:
                    continue
                run(["usermod", "-aG", g["name"], m], check=False)
    return made


def _active() -> bool:
    return not DEV and subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


@router.post("/start")
def start(body: Start, _=Depends(require_admin)):
    from . import shares as shares_mod
    s = _state()
    src, found = s.get("source"), s.get("found")
    if not src or not found:
        raise HTTPException(400, "connect first")
    if _active():
        raise HTTPException(409, "a copy is already running")
    by_name = {x["name"]: x for x in found["shares"]}
    existing = {x["name"].lower() for x in shares_mod.load()}
    seen = set()
    for c in body.shares:
        if c.source not in by_name:
            raise HTTPException(400, f"{c.source} isn't on the old NAS")
        valid_name(c.name, "share name")
        if c.name.lower() in seen:
            raise HTTPException(400, f"{c.name} is chosen twice")
        seen.add(c.name.lower())
    made = _make_users(found, body.users, body.groups)
    jobs = []
    perms = s.get("permissions") or {}
    for c in body.shares:
        if c.access == "dsm" and c.source in perms:
            lists = perms[c.source]
        elif c.access == "admins":
            lists = {"read_users": [], "write_users": []}
        else:
            lists = {"read_users": [], "write_users": ["@users"]}
        lists = {k: [p for p in v if _principal_exists(p)] for k, v in lists.items()}
        if c.name.lower() not in existing:
            shares_mod.create_share(shares_mod.Share(name=c.name, pool_id=body.pool_id, description=f"from {src['host']}",
                                                     read_users=lists["read_users"], write_users=lists["write_users"]))
        rec = next(x for x in shares_mod.load() if x["name"].lower() == c.name.lower())
        jobs.append({"kind": "share", "label": c.name, "from": by_name[c.source]["path"], "to": rec["path"], "share": rec["name"]})
    if body.homes and shares_mod.homes_share():
        for u in found["users"]:
            if u["name"].lower() in {n.lower() for n in body.users} and u["name"] in found["homes"]:
                home = shares_mod.ensure_home(u["name"]) if not DEV else os.path.join(STATE_DIR, "homes", u["name"])
                if home:
                    jobs.append({"kind": "home", "label": f"home: {u['name']}", "from": found["homes"][u["name"]], "to": home,
                                 "user": u["name"]})
    s["jobs"] = [{**j, "status": "waiting", "bytes": 0, "percent": 0, "error": ""} for j in jobs]
    s["created_users"] = [m["name"] for m in made]
    s["started"] = int(time.time())
    _save(s)
    _launch(body.password, delete=False)
    return {"users": made, "jobs": len(jobs)}


def _principal_exists(p: str) -> bool:
    if DEV:
        return True
    try:
        (grp.getgrnam if p.startswith("@") else pwd.getpwnam)(p.lstrip("@"))
        return True
    except KeyError:
        return False


class Sync(BaseModel):
    password: str = Field(..., min_length=1, max_length=512)
    delete: bool = False                  # also delete here what was deleted on the old NAS


@router.post("/sync")
def sync(body: Sync, _=Depends(require_admin)):
    s = _state()
    if not s.get("jobs"):
        raise HTTPException(400, "nothing to sync - start a migration first")
    if _active():
        raise HTTPException(409, "a copy is already running")
    for j in s["jobs"]:
        j.update(status="waiting", percent=0, error="")
    _save(s)
    _launch(body.password, delete=body.delete)
    return {"ok": True}


@router.post("/verify")
def verify(body: Sync, _=Depends(require_admin)):
    """Compare every copied folder with the old NAS, file by file (contents, not dates). Changes nothing."""
    s = _state()
    if not s.get("jobs"):
        raise HTTPException(400, "nothing to verify - start a migration first")
    if _active():
        raise HTTPException(409, "a copy or check is already running")
    for j in s["jobs"]:
        j["verify"] = {"status": "waiting"}
    _save(s)
    _launch(body.password, delete=False, verify=True)
    return {"ok": True}


@router.get("/verify/{index}/list")
def verify_list(index: int, _=Depends(require_admin)):
    """Every difference found for one folder (the page shows the first few hundred)."""
    try:
        with open(os.path.join(DIR, f"verify-{int(index)}.txt"), "rb") as f:
            data = f.read(20_000_000)
    except OSError:
        raise HTTPException(404, "no check for this folder yet")
    return Response(data, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="migration-check-{int(index)}.txt"'})


def _launch(password: str, delete: bool, verify: bool = False) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    fd = os.open(JOB, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"password": password, "delete": delete, "verify": verify}, f)
    if DEV:
        run_jobs()
        return
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemd-run", f"--unit={UNIT}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=best-effort",
         "--setenv=CYN_STATE=" + STATE_DIR, "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.migrate", "run"])


@router.post("/stop")
def stop(_=Depends(require_admin)):
    if not DEV:
        run(["systemctl", "stop", UNIT], check=False)
    try:
        os.remove(JOB)
    except OSError:
        pass
    s = _state()
    for j in s.get("jobs", []):
        if j["status"] in ("copying", "waiting"):
            j["status"] = "stopped"
        if (j.get("verify") or {}).get("status") in ("verifying", "waiting"):
            j["verify"]["status"] = "stopped"
    _save(s)
    return {"ok": True}


@router.get("/status")
def status(_=Depends(require_admin)):
    s = _state()
    s.pop("permissions", None)
    log = ""
    try:
        with open(LOG, "rb") as f:
            f.seek(max(0, os.path.getsize(LOG) - 4000))
            log = f.read().decode("utf-8", "replace")
    except OSError:
        pass
    return {**s, "running": _active(), "log": log}


@router.post("/reset")
def reset(_=Depends(require_admin)):
    """Forget this migration (what was copied stays)."""
    if _active():
        raise HTTPException(409, "stop the copy first")
    for p in (STATE, JOB, KNOWN, LOG):
        try:
            os.remove(p)
        except OSError:
            pass
    return {"ok": True}


# ---------- the copy (runs as cairnstone-migrate) ----------

def rsync_cmd(src: dict, frm: str, to: str, delete: bool, stamp: str | None = None) -> list[str]:
    """The rsync command line for one folder (pure; unit tested). Copying again after people have started
    working here must not cost them anything: a file changed here since (newer) is left alone, and whatever
    a copy replaces or deletes goes to the folder's #recycle/Replaced by migration <time>/ instead of away."""
    ssh_cmd = " ".join(shlex.quote(a) for a in _ssh_base(src["port"]))
    stamp = stamp or time.strftime("%Y-%m-%d %H.%M.%S")
    cmd = ["sshpass", "-e", "rsync", "-rlptgoH", "--protect-args", "--info=progress2", "--partial", "--no-inc-recursive",
           "--chmod=ug-s", "--timeout=300", "--update", "--backup", f"--backup-dir=#recycle/Replaced by migration {stamp}",
           "-e", ssh_cmd]
    cmd += [f"--exclude={e}" for e in EXCLUDE + [".snapshots"]]
    if delete:
        cmd += ["--delete"]
    cmd += ["--", f"{src['user']}@{src['host']}:{frm.rstrip('/')}/", to.rstrip("/") + "/"]
    return cmd


def verify_cmd(src: dict, frm: str, to: str) -> list[str]:
    """A dry run that compares contents (pure; unit tested): -c reads every file on both sides; nothing is written.
    No -t/-p/-o/-g: only what is in the files counts, not dates or owners (those differ by design)."""
    ssh_cmd = " ".join(shlex.quote(a) for a in _ssh_base(src["port"]))
    cmd = ["sshpass", "-e", "rsync", "-rl", "--dry-run", "--checksum", "--itemize-changes", "--delete", "--stats",
           "--protect-args", "--timeout=600", "-e", ssh_cmd]
    cmd += [f"--exclude={e}" for e in EXCLUDE + [".snapshots"]]
    cmd += ["--", f"{src['user']}@{src['host']}:{frm.rstrip('/')}/", to.rstrip("/") + "/"]
    return cmd


ITEM = re.compile(r"^([<>ch.])([fdLDS])(\S{9}) (.+)$")
SAMPLES = 300


class VerifyResult:
    """Counts what a verify dry run reports, line by line (pure; unit tested)."""

    def __init__(self, local_root: str = "", since: float = 0):
        self.root, self.since = local_root, since
        self.missing = self.differ = self.newer_here = self.extra = 0
        self.checked = None
        self.samples: dict[str, list[str]] = {"missing": [], "differ": [], "extra": []}

    def _add(self, kind: str, path: str) -> str:
        if len(self.samples[kind]) < SAMPLES:
            self.samples[kind].append(path)
        return f"{kind}\t{path}"

    def line(self, ln: str) -> str | None:
        """One output line -> a line for the full list (or None when it's nothing to report)."""
        ln = ln.rstrip("\n")
        if ln.startswith("*deleting"):
            path = ln[len("*deleting"):].strip()
            if path:
                self.extra += 1
                return self._add("extra", path)
            return None
        m = re.match(r"^Number of regular files transferred:", ln)
        if m:
            return None
        m = re.match(r"^Number of files: [\d,]+ \(reg: ([\d,]+)", ln)
        if m:
            self.checked = int(m.group(1).replace(",", ""))
            return None
        m = ITEM.match(ln)
        if not m or m.group(1) == ".":                      # (attributes only - not compared)
            return None
        kind, path = m.group(2), m.group(4)
        if m.group(3).startswith("+++"):
            self.missing += 1
            return self._add("missing", path)
        if kind == "d":
            return None
        self.differ += 1
        if self.root and self.since:
            try:
                if os.lstat(os.path.join(self.root, path)).st_mtime > self.since:
                    self.newer_here += 1             # (changed here after the copy - expected once people work here)
            except OSError:
                pass
        return self._add("differ", path)

    def result(self) -> dict:
        return {"checked": self.checked, "missing": self.missing, "differ": self.differ, "newer_here": self.newer_here,
                "extra": self.extra, "samples": self.samples}


def run_verify(s: dict, env: dict, log) -> None:
    since = s.get("finished") or 0
    total = {"missing": 0, "differ": 0, "extra": 0, "checked": 0, "failed": 0}
    for i, j in enumerate(s["jobs"]):
        j["verify"] = {"status": "verifying", "started": int(time.time())}
        _save(s)
        log.write(f"--- check {j['label']}: {j['from']} <-> {j['to']}\n")
        log.flush()
        if DEV:
            j["verify"] = {"status": "verified", "checked": 0, "missing": 0, "differ": 0, "newer_here": 0, "extra": 0,
                           "samples": {"missing": [], "differ": [], "extra": []}, "finished": int(time.time())}
            continue
        vr = VerifyResult(j["to"], since)
        p = subprocess.Popen(verify_cmd(s["source"], j["from"], j["to"]), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, text=True, errors="replace")
        fd = os.open(os.path.join(DIR, f"verify-{i}.txt"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as out:
            for ln in p.stdout:
                r = vr.line(ln)
                if r:
                    out.write(r + "\n")
        err = p.stderr.read()
        p.wait()
        res = vr.result()
        if p.returncode in (0, 24):
            st = "verified" if not (res["missing"] or res["differ"]) else "differences"
        elif p.returncode == 23:
            st, res["error"] = "differences", "some files couldn't be read on one of the NAS boxes - see the log"
        else:
            st, res["error"] = "failed", ((err or "").strip().splitlines() or [f"rsync exit {p.returncode}"])[-1][:300]
            total["failed"] += 1
        if err.strip():
            log.write(err.strip()[-3000:] + "\n")
        j["verify"] = {**res, "status": st, "finished": int(time.time())}
        for k in ("missing", "differ", "extra"):
            total[k] += res[k]
        total["checked"] += res["checked"] or 0
        log.write(f"    {st}: {res['checked']} files compared, {res['missing']} missing here, {res['differ']} different, "
                  f"{res['extra']} only here\n")
        log.flush()
        _save(s)
    s["verified"] = int(time.time())
    _save(s)
    try:
        from .notify import notify
        if total["failed"] or total["missing"] or total["differ"]:
            notify("warning", "Migration check found differences",
                   f"{total['missing']} file(s) missing here, {total['differ']} different, {total['failed']} folder(s) "
                   "couldn't be checked. Migration Assistant lists them.", event="migrate")
        else:
            notify("info", "Migration check passed",
                   f"All {total['checked']} files are here and identical to the old NAS.", event="migrate")
    except Exception:  # noqa: BLE001
        pass


PROGRESS = re.compile(r"^\s*([\d,]+)\s+(\d+)%")


def parse_progress(chunk: str) -> tuple[int, int] | None:
    last = None
    for part in re.split(r"[\r\n]", chunk):
        m = PROGRESS.match(part)
        if m:
            last = (int(m.group(1).replace(",", "")), int(m.group(2)))
    return last


def _fix_owners(top: str, user: str | None) -> None:
    """Owners that don't exist here -> root:users (or the home's user); never through links."""
    if DEV:
        return
    uids = {p.pw_uid for p in pwd.getpwall()}
    gids = {g.gr_gid for g in grp.getgrall()}
    users_gid = grp.getgrnam("users").gr_gid
    home_uid = pwd.getpwnam(user).pw_uid if user else None
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for _dp, dirs, fnames, dfd in os.fwalk(".", dir_fd=fd, follow_symlinks=False):
            for n in dirs + fnames:
                try:
                    st = os.stat(n, dir_fd=dfd, follow_symlinks=False)
                    uid = home_uid if home_uid is not None else (st.st_uid if st.st_uid in uids else 0)
                    gid = users_gid if home_uid is not None else (st.st_gid if st.st_gid in gids else users_gid)
                    if (uid, gid) != (st.st_uid, st.st_gid):
                        os.chown(n, uid, gid, dir_fd=dfd, follow_symlinks=False)
                except OSError:
                    pass
    finally:
        os.close(fd)


def run_jobs() -> None:
    from . import shares as shares_mod
    s = _state()
    try:
        with open(JOB) as f:
            job = json.load(f)
    except (OSError, ValueError):
        return
    try:
        os.remove(JOB)                    # (the password lives in this process from here on)
    except OSError:
        pass
    env = {"SSHPASS": job["password"], "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": DIR, "LC_ALL": "C"}
    if job.get("verify"):
        with open(LOG, "a") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} check started (comparing contents, nothing is changed)\n")
            run_verify(s, env, log)
            log.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} check finished\n")
        return
    with open(LOG, "a") as log:
        log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} copy started{' (deleting what was deleted there)' if job['delete'] else ''}\n")
        for j in s["jobs"]:
            j.update(status="copying", error="")
            _save(s)
            log.write(f"--- {j['label']}: {j['from']} -> {j['to']}\n")
            log.flush()
            if DEV:
                j.update(status="done", percent=100)
                continue
            os.makedirs(j["to"], exist_ok=True)
            if j["kind"] == "share" and os.listdir(j["to"]):       # (copying again: a snapshot of how it is first)
                rec = next((x for x in shares_mod.load() if x["name"] == j.get("share")), None)
                try:
                    from . import snapshots
                    if rec and snapshots.supported(rec):
                        log.write(f"    snapshot before copying: {snapshots.take(rec)}\n")
                except Exception as e:  # noqa: BLE001
                    log.write(f"    (no snapshot before copying: {getattr(e, 'detail', e)})\n")
            p = subprocess.Popen(rsync_cmd(s["source"], j["from"], j["to"], job["delete"]), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env)
            last_save = 0.0
            os.set_blocking(p.stdout.fileno(), False)
            err = b""
            while p.poll() is None:
                time.sleep(1)
                try:
                    chunk = p.stdout.read() or b""
                except OSError:
                    chunk = b""
                pr = parse_progress(chunk.decode("utf-8", "replace"))
                if pr and time.time() - last_save > 3:
                    j["bytes"], j["percent"] = pr
                    _save(s)
                    last_save = time.time()
            err = p.stderr.read() or b""
            tail = err.decode("utf-8", "replace").strip()
            if tail:
                log.write(tail[-3000:] + "\n")
            if p.returncode in (0, 24):                   # (24: files vanished while copying - fine)
                j.update(status="done", percent=100)
            elif p.returncode == 23:
                j.update(status="partly", error="some files couldn't be read on the old NAS - see the log")
            else:
                j.update(status="failed", error=(tail.splitlines() or [f"rsync exit {p.returncode}"])[-1][:300])
            _fix_owners(j["to"], j.get("user"))
            if j["kind"] == "share":
                rec = next((x for x in shares_mod.load() if x["name"] == j.get("share")), None)
                if rec:
                    try:
                        shares_mod.apply_acls(rec["path"], {}, rec)   # (the folder's permissions on everything copied)
                    except Exception as e:  # noqa: BLE001
                        log.write(f"permissions: {e}\n")
            log.write(f"    {j['status']}\n")
            log.flush()
            _save(s)
        s["finished"] = int(time.time())
        _save(s)
        log.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} finished\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run_jobs()
