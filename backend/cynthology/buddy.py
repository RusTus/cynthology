"""Buddy backup: two friends' NAS boxes keep an offsite backup of each other.

Built from parts that are already here:
  - the host side is the Backup Vault (restic's REST server over HTTPS, append-only): the buddy gets an
    account of their own and can add backups but never delete or overwrite them;
  - the guest side is an ordinary backup task to that vault. restic encrypts everything on the guest
    before it leaves, with a password only the guest has: the host stores the data but can't read it;
  - the connection runs over Tailscale (share your NAS with your buddy's tailnet in the Tailscale admin
    console), or any address the guest can reach.

Pairing is one code each way. "Invite a buddy" on the host makes the vault account and gives an invite code
holding the addresses, port, account, password and the vault certificate's fingerprint. "Accept" on the guest
tries the addresses, checks the certificate is exactly the one in the code (no trust-on-first-use), and creates
the backup task - with fire drills, like any other. Each side can then invite the other back.

The host sees how much each buddy uses against the space it promised and when the buddy last backed up, and
can pause or remove a buddy. The guest gets a recovery kit: everything needed to restore from the buddy's NAS
with plain restic on any Linux machine, should their own NAS be lost.
"""
import base64
import json
import os
import re
import secrets
import shlex
import socket
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from . import vault
from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_json

router = APIRouter(prefix="/api/buddy", tags=["buddy"])
CFG = os.path.join(STATE_DIR, "buddy.json")
PREFIX = "CYNBUDDY1-"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
GB = 10 ** 9
QUIET_DAYS = 14            # the host warns when a buddy hasn't backed up for this long


def load() -> dict:
    try:
        with open(CFG) as f:
            return {"offers": {}, **json.load(f)}
    except (OSError, ValueError):
        return {"offers": {}}


def save(c: dict) -> None:
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    write_json(CFG, c)


# ---------- invite codes (pure; unit tested) ----------

def encode(invite: dict) -> str:
    raw = json.dumps(invite, separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(code: str) -> dict:
    code = "".join(code.split())                     # (pasted from a chat: line breaks, spaces)
    if not code.startswith(PREFIX):
        raise ValueError("that isn't a buddy invite code (it starts with " + PREFIX + ")")
    body = code[len(PREFIX):]
    try:
        inv = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        raise ValueError("the invite code is damaged - copy it again, all of it")
    need = {"from": str, "hosts": list, "port": int, "account": str, "password": str, "fingerprint": str}
    if not isinstance(inv, dict) or any(not isinstance(inv.get(k), t) for k, t in need.items()):
        raise ValueError("the invite code is incomplete - copy it again, all of it")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", inv["password"]):
        raise ValueError("the invite code isn't valid")
    if not vault.ACCOUNT_RE.fullmatch(inv["account"]) or not 0 < inv["port"] < 65536 or not inv["hosts"]:
        raise ValueError("the invite code isn't valid")
    if not re.fullmatch(r"([0-9A-F]{2}:){31}[0-9A-F]{2}", inv["fingerprint"]):
        raise ValueError("the invite code has no valid certificate fingerprint")
    for h in inv["hosts"]:
        if not isinstance(h, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}|[0-9a-fA-F:]{2,45}", h):
            raise ValueError("the invite code has an invalid address")
    return inv


def addresses() -> list[str]:
    """Where a buddy can reach this NAS: Tailscale first (its address stays the same when the NAS is shared into
    another tailnet; then its name), then a DDNS name, then the LAN."""
    out = []
    try:
        from . import remote
        if remote.installed() and not DEV:
            me = remote.ts_status().get("Self") or {}
            ips = [a for a in me.get("TailscaleIPs") or [] if "." in a]
            name = (me.get("DNSName") or "").rstrip(".")
            out += ips[:1] + ([name] if name else [])
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import ddns
        for e in ddns.load():
            if isinstance(e, dict) and e.get("hostname"):
                out.append(e["hostname"])
    except Exception:  # noqa: BLE001
        pass
    try:
        from .sysinfo import lan_ips
        out += lan_ips()
    except Exception:  # noqa: BLE001
        pass
    seen = []
    for a in out:
        if a and a not in seen:
            seen.append(a)
    return seen[:6]


# ---------- the host side ----------

def account_name(buddy: str) -> str:
    return f"buddy-{buddy}"


def _account_dir(account: str) -> str | None:
    d = vault.data_dir(vault.load())
    return os.path.join(d, account) if d else None


def last_backup(account: str) -> int | None:
    """When the buddy last added a backup: the newest file in a snapshots folder of their repositories."""
    d = _account_dir(account)
    newest = None
    if not d or not os.path.isdir(d):
        return None
    for repo in os.listdir(d):
        s = os.path.join(d, repo, "snapshots")
        try:
            for n in os.listdir(s):
                m = int(os.stat(os.path.join(s, n)).st_mtime)
                newest = m if newest is None or m > newest else newest
        except OSError:
            continue
    return newest


HARD_LIMIT = 1.25                # x the promised space: the buddy is paused


class Invite(BaseModel):
    name: str                       # what you call your buddy, e.g. "alex"
    quota_gb: int = 1000            # the space you promise them


@router.post("/invite")
def invite(body: Invite, _=Depends(require_admin)):
    name = body.name.strip().lower()
    if not NAME_RE.fullmatch(name):
        raise HTTPException(400, "name: lowercase letters, digits, - and _ (e.g. alex)")
    if not 1 <= body.quota_gb <= 1_000_000:
        raise HTTPException(400, "promise between 1 GB and 1 PB")
    vc = vault.load()
    if not vc.get("enabled") or not vault.data_dir(vc):
        raise HTTPException(400, "turn on the Backup Vault first (Backup > Backup Vault): your buddy's backups are kept there")
    if not vault.own_cert(vc):
        raise HTTPException(400, "the Backup Vault still uses this NAS's web certificate. Give it its own first "
                                 "(Backup Vault > Own certificate): NAS boxes already backing up here are asked once "
                                 "to trust the new one")
    if vault.ensure_own_cert() and not DEV:          # (make sure it covers the addresses in the invite)
        run(["systemctl", "restart", vault.UNIT], check=False)
    fp = vault.fingerprint()
    hosts = addresses()
    if not hosts:
        raise HTTPException(400, "this NAS has no address a buddy could reach")
    account = account_name(name)
    password = secrets.token_urlsafe(24)
    acc = vault.accounts()
    acc[account] = vault._hash(password)
    vault._write_htpasswd(acc)
    if not DEV:
        run(["systemctl", "reload-or-restart", vault.UNIT], check=False)
    c = load()
    c["offers"][name] = {"account": account, "quota": body.quota_gb * GB, "created": int(time.time()),
                         "paused": False, **{k: v for k, v in c["offers"].get(name, {}).items() if k == "accepted"}}
    save(c)
    inv = {"from": socket.gethostname(), "hosts": hosts, "port": int(vc["port"]), "account": account,
           "password": password, "fingerprint": fp, "quota": body.quota_gb * GB}
    return {"code": encode(inv), "hosts": hosts, "tailscale": any(h.startswith("100.") or h.endswith(".ts.net") for h in hosts)}


@router.get("")
def overview(_=Depends(require_admin)):
    from . import backup
    c = load()
    vc = vault.load()
    sizes = vault.repo_sizes(vc) if vc.get("enabled") else {}
    acc = vault.accounts()
    offers = []
    for name, o in sorted(c["offers"].items()):
        offers.append({"name": name, **o, "used": sizes.get(o["account"], 0), "last_backup": last_backup(o["account"]),
                       "exists": o["account"] in acc})
    mine = []
    for t in backup.load_tasks():
        b = t.get("dest", {}).get("buddy")
        if b:
            st = backup.read_status(t["id"])
            mine.append({"task": t["id"], "name": t["name"], "buddy": b.get("name"), "host": t["dest"].get("host"),
                         "quota": b.get("quota"), "state": st.get("state"), "finished": st.get("finished"),
                         "drill": (st.get("drill") or {}).get("state")})
    return {"vault": {"enabled": bool(vc.get("enabled")), "port": vc.get("port"), "own_cert": vault.own_cert(vc),
                      "fingerprint": vault.fingerprint() if vc.get("enabled") else ""},
            "addresses": addresses(), "offers": offers, "mine": mine}


class Pause(BaseModel):
    paused: bool
    quota_gb: int | None = None     # (also: change the space promised)


@router.put("/offers/{name}")
def pause(name: str, body: Pause, _=Depends(require_admin)):
    """Pausing keeps the buddy's account and backups but makes its password fail until resumed."""
    c = load()
    o = c["offers"].get(name)
    if not o:
        raise HTTPException(404, "no such buddy")
    if body.quota_gb is not None:
        if not 1 <= body.quota_gb <= 1_000_000:
            raise HTTPException(400, "promise between 1 GB and 1 PB")
        o["quota"] = body.quota_gb * GB
    if not set_paused(o, body.paused):
        raise HTTPException(404, "the buddy's vault account is gone - invite them again")
    o.pop("over_quota", None)
    save(c)
    return {"ok": True}


def set_paused(o: dict, paused: bool) -> bool:
    """A paused buddy's account password fails (its backups stay); False: the account is gone."""
    acc = vault.accounts()
    h = acc.get(o["account"])
    if h is None:
        return False
    if paused and not h.startswith("!"):
        acc[o["account"]] = "!" + h
    elif not paused and h.startswith("!"):
        acc[o["account"]] = h[1:]
    vault._write_htpasswd(acc)
    if not DEV:
        run(["systemctl", "reload-or-restart", vault.UNIT], check=False)
    o["paused"] = paused
    return True


@router.delete("/offers/{name}")
def remove(name: str, delete_data: bool = False, _=Depends(require_admin)):
    c = load()
    o = c["offers"].pop(name, None)
    if not o:
        raise HTTPException(404, "no such buddy")
    acc = vault.accounts()
    acc.pop(o["account"], None)
    vault._write_htpasswd(acc)
    if not DEV:
        run(["systemctl", "reload-or-restart", vault.UNIT], check=False)
    if delete_data:
        d = _account_dir(o["account"])
        if d and os.path.isdir(d) and os.path.basename(d) == o["account"]:
            import shutil
            shutil.rmtree(d)
    save(c)
    return {"ok": True}


def health_issues(now: float | None = None) -> dict:
    """For health.py: a buddy far over the promised space, or one that went quiet."""
    now = now or time.time()
    issues = {}
    try:
        c = load()
        if not c["offers"]:
            return issues
        sizes = vault.repo_sizes(vault.load())
        for name, o in c["offers"].items():
            if o.get("over_quota"):
                issues[f"buddy-{name}-stopped"] = {
                    "level": "warning", "title": f"Buddy {name} was paused: far over the space you promised",
                    "detail": f"{o['over_quota'] / GB:.0f} GB of {o['quota'] / GB:.0f} GB. Their backups stay here, but they can't add "
                              "more until you give them more space and resume them (Backup > Buddy backup)."}
            if o.get("paused"):
                continue
            used = sizes.get(o["account"], 0)
            if used > o["quota"] * HARD_LIMIT:          # (the vault itself has no per-account limit: stop them here)
                if set_paused(o, True):
                    o["over_quota"] = used
                    save(c)
                    from . import notify
                    notify.push("warning", f"Buddy {name} paused: over the promised space",
                                f"{used / GB:.0f} GB of {o['quota'] / GB:.0f} GB promised.")
            elif used > o["quota"] * 1.1:
                issues[f"buddy-{name}-quota"] = {
                    "level": "warning", "title": f"Buddy {name} uses more than the space you promised",
                    "detail": f"{used / GB:.0f} GB of {o['quota'] / GB:.0f} GB. Ask them to back up less or keep fewer "
                              "versions, give them more space, or pause them (Backup > Buddy backup)."}
            last = last_backup(o["account"])
            if last and now - last > QUIET_DAYS * 86400:
                issues[f"buddy-{name}-quiet"] = {
                    "level": "info", "title": f"Buddy {name} hasn't backed up for {int((now - last) // 86400)} days",
                    "detail": "Their NAS may be off, or can't reach this one any more. You may want to let them know."}
    except Exception:  # noqa: BLE001
        pass
    return issues


# ---------- the guest side ----------

def _reachable(host: str, port: int, timeout: float = 5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def pick_host(hosts: list[str], port: int, reach=_reachable) -> str | None:
    return next((h for h in hosts if reach(h, port)), None)


def pin_certificate(host: str, port: int, expected: str) -> None:
    """Pin the vault's authority - only if the server sends exactly the one named in the invite."""
    from . import backup
    pin = backup.vault_pin_path(host, port)
    os.makedirs(os.path.dirname(pin), mode=0o700, exist_ok=True)
    tmp = pin + ".seen"
    seen = []
    for pem in backup.server_chain(host, port):
        with open(tmp, "w") as f:
            f.write(pem)
        fp = vault.fingerprint(tmp)
        if fp == expected:
            os.replace(tmp, pin)
            return
        seen.append(fp)
    if os.path.exists(tmp):
        os.remove(tmp)
    raise HTTPException(409, f"the certificate at {host}:{port} isn't the one in the invite ({', '.join(seen)}). Someone "
                             "may be in between, or your buddy's NAS got a new certificate - ask them for a fresh invite.")


class Accept(BaseModel):
    code: str
    sources: list[str]
    password: str = ""              # the encryption password (empty: a strong one is made up)
    time: str = "03:00"
    days: list[int] = [0, 1, 2, 3, 4, 5, 6]


@router.post("/accept")
def accept(body: Accept, user=Depends(require_admin)):
    from . import backup
    try:
        inv = decode(body.code)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not body.sources:
        raise HTTPException(400, "choose the shared folders to back up to your buddy")
    host = pick_host(inv["hosts"], inv["port"])
    if not host:
        raise HTTPException(400, f"can't reach {inv['from']} on any of {', '.join(inv['hosts'])} (port {inv['port']}). "
                                 "If you use Tailscale: is your buddy's NAS shared with your tailnet, and is Tailscale on here?")
    pin_certificate(host, inv["port"], inv["fingerprint"])
    password = body.password or secrets.token_urlsafe(18)
    if len(password) < 8:
        raise HTTPException(400, "the encryption password must be at least 8 characters")
    task = backup.Task(
        name=f"Buddy backup to {inv['from']}"[:60], sources=body.sources, password=password,
        dest=backup.Dest(type="vault", host=host, port=inv["port"], user=inv["account"], secret_key=inv["password"],
                         path=socket.gethostname()),
        schedule={"enabled": True, "time": body.time, "days": body.days})
    t = backup.create(task, user)
    tasks = backup.load_tasks()
    for x in tasks:
        if x["id"] == t["id"]:
            x["dest"]["buddy"] = {"name": inv["from"], "hosts": inv["hosts"], "quota": inv.get("quota"),
                                  "fingerprint": inv["fingerprint"], "since": int(time.time())}
    backup.save_tasks(tasks)
    return {"task": t["id"], "host": host, "password": password, "generated": not body.password}


def recovery_kit(t: dict, password: str) -> str:
    d = t["dest"]
    b = d.get("buddy") or {}
    host = d["host"]
    h = f"[{host}]" if ":" in host else host
    repo_name = re.sub(r"[^A-Za-z0-9_.-]", "-", d.get("path") or "")[:64]
    url = f"rest:https://{h}:{d['port']}/{d['user']}/{repo_name}"
    from . import backup
    try:
        ca = open(backup.vault_pin_path(host, int(d["port"]))).read().strip()
    except OSError:
        ca = "(no pinned certificate: the buddy's vault has a publicly trusted one - leave out --cacert)"
    return f"""CAIRNSTONE BUDDY BACKUP - RECOVERY KIT
=======================================
Keep this somewhere safe and NOT only on your NAS (print it, or a password manager).
With it you can get your files back from your buddy's NAS even if your own NAS is gone.
Anyone who has it can read your backup - treat it like a key.

Backup task:      {t['name']}
Buddy's NAS:      {b.get('name', '')}
Addresses:        {', '.join(b.get('hosts') or [host])}
Port:             {d['port']}
Account:          {d['user']}
Account password: {d.get('secret_key', '')}
Repository:       {repo_name}
Certificate SHA-256 fingerprint:
  {b.get('fingerprint', '')}

ENCRYPTION PASSWORD (only you have it - without it nobody, not even your buddy, can read the backup):
  {password}

Restoring onto a new Cairnstone NAS
-----------------------------------
Backup > Create > destination "Another Cairnstone (Backup Vault)": enter the address, port, account and
account password above, compare the fingerprint, and the encryption password. Then Restore.

Restoring with plain restic on any Linux machine
------------------------------------------------
Save the certificate below as buddy.pem, then:
  export RESTIC_REST_USERNAME={shlex.quote(d['user'])}
  export RESTIC_REST_PASSWORD={shlex.quote(d.get('secret_key', ''))}
  export RESTIC_PASSWORD='<the encryption password above>'
  restic -r {url} --cacert buddy.pem snapshots
  restic -r {url} --cacert buddy.pem restore latest --target ./restored
(If the buddy's address changed, use the new one in place of {h}.)

{ca}"""


@router.get("/kit/{tid}", response_class=PlainTextResponse)
def kit(tid: str, _=Depends(require_admin)):
    from . import backup
    t = backup.get_task(tid)
    if t["dest"].get("type") != "vault":
        raise HTTPException(400, "not a backup to another NAS")
    with open(backup._pw_file(tid)) as f:
        password = f.read()
    return PlainTextResponse(recovery_kit(t, password), headers={
        "Content-Disposition": f'attachment; filename="recovery-kit-{re.sub(r"[^A-Za-z0-9_-]", "-", t["name"])}.txt"'})
