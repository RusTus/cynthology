"""Backup Vault (DSM: Hyper Backup Vault): let other Cynthology boxes back up to this one.

Runs restic's REST server (Debian package restic-rest-server, its own unprivileged account and
hardened systemd unit) over HTTPS with this NAS's certificate. Each sending NAS gets an account;
with --private-repos an account can only reach its own folder. Append-only (on by default) means
a sender can add backups but never delete or overwrite them - so a compromised or ransomware-hit
sender can't destroy its own backup history. Old versions are then cleaned up here, by you.

Storage: <pool>/@vault/<account>/<repository>, not a shared folder (nothing to see over SMB).
"""
import hashlib
import json
import os
import re
import ssl
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, run, STATE_DIR, write_atomic, write_json

router = APIRouter(prefix="/api/vault", tags=["vault"])
DIR = os.path.join(STATE_DIR, "vault")
CFG = os.path.join(DIR, "vault.json")
HTPASSWD = os.path.join(DIR, "htpasswd")
ENV_FILE = os.path.join(DIR, "env")
DROPIN = os.path.join(STATE_DIR, "vault-dropin.conf") if DEV else "/etc/systemd/system/restic-rest-server.service.d/cynthology.conf"
UNIT = "restic-rest-server"
SVC_USER = "restic-rest-server"
TLS_CERT, TLS_KEY = "/etc/cynthology/tls/cert.pem", "/etc/cynthology/tls/key.pem"
ACCOUNT_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
DEFAULTS = {"enabled": False, "port": 6281, "pool_id": None, "append_only": True}


def load() -> dict:
    try:
        raw = json.load(open(CFG))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    if isinstance(raw, dict) and "own_cert" not in raw:     # (decided once, then kept: guessing it from the
        raw["own_cert"] = own_cert(raw)                       #  accounts each time could flip it later)
        try:
            save(raw)
        except OSError:
            pass
    return {**DEFAULTS, **raw}


def save(cfg: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    write_json(CFG + ".new", cfg, indent=1)
    os.replace(CFG + ".new", CFG)


def accounts() -> dict[str, str]:
    out = {}
    try:
        for ln in open(HTPASSWD):
            name, sep, h = ln.strip().partition(":")
            if sep and ACCOUNT_RE.fullmatch(name):
                out[name] = h
    except OSError:
        pass
    return out


def _write_htpasswd(acc: dict[str, str]) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    try:
        os.unlink(HTPASSWD + ".new")
    except FileNotFoundError:
        pass
    fd = os.open(HTPASSWD + ".new", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        if not DEV:          # (on the open file: never chown through a link the service account placed)
            try:
                import pwd
                os.fchown(f.fileno(), pwd.getpwnam(SVC_USER).pw_uid, -1)
            except KeyError:
                pass
        f.writelines(f"{n}:{h}\n" for n, h in sorted(acc.items()))
    os.replace(HTPASSWD + ".new", HTPASSWD)


def _hash(pw: str) -> str:
    import bcrypt
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


def data_dir(cfg: dict) -> str | None:
    from .storage import load_pools
    pool = next((p for p in load_pools() if p["id"] == cfg.get("pool_id")), None)
    return os.path.join(pool["mount"], "@vault") if pool else None


def fingerprint(pem_path: str | None = None) -> str:
    """SHA-256 of the certificate, shown on both NAS boxes so you can compare them (default: what senders pin)."""
    pem_path = pem_path or anchor()
    try:
        der = ssl.PEM_cert_to_DER_cert(open(pem_path).read())
    except (OSError, ValueError):
        return ""
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


# ---------- the vault's own certificate ----------
# The NAS's web certificate is made once, for the addresses it had then - a Tailscale address or DDNS name added
# later isn't in it, and restic checks the name even for a pinned certificate. So the vault has its own small
# certificate authority (made once, kept for 20 years) and a server certificate from it that is re-issued
# whenever the NAS's addresses change. Sending NAS boxes (and buddies) pin the authority, not the server
# certificate, so re-issuing never breaks their backups.
OWN_TLS = os.path.join(STATE_DIR, "vault-tls")


CONTAINER_IF = ("docker", "br-", "veth", "virbr", "vnet", "tailscale", "lo")


def stable_ips() -> list[str]:
    """This NAS's own addresses worth putting in a certificate: not container or VM bridges, and IPv6 only
    unique-local (a provider's global prefix and privacy addresses change by themselves)."""
    import ipaddress
    import socket
    import psutil
    out = set()
    for ifname, addrs in psutil.net_if_addrs().items():
        if ifname.startswith(CONTAINER_IF):
            continue
        for a in addrs:
            if a.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            try:
                ip = ipaddress.ip_address(a.address.split("%")[0])
            except ValueError:
                continue
            if ip.is_link_local or ip.is_loopback or (ip.version == 6 and ip not in ipaddress.ip_network("fc00::/7")):
                continue
            out.add(str(ip))
    return sorted(out)


def names() -> list[str]:
    """Every name and address the vault may be reached at (sorted; pure apart from reading them)."""
    import socket
    out = {socket.gethostname(), socket.gethostname() + ".local", "localhost", *stable_ips()}
    try:
        from . import remote
        if remote.installed() and not DEV:
            me = remote.ts_status().get("Self") or {}
            out |= {(me.get("DNSName") or "").rstrip(".")} | set(me.get("TailscaleIPs") or [])
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import ddns
        out |= {e["hostname"] for e in ddns.load() if isinstance(e, dict) and e.get("hostname")}
    except Exception:  # noqa: BLE001
        pass
    return sorted(n for n in out if n)


def _san(ns: list[str]) -> str:
    import ipaddress
    parts = []
    for n in ns:
        try:
            ipaddress.ip_address(n)
            parts.append(f"IP:{n}")
        except ValueError:
            parts.append(f"DNS:{n}")
    return ",".join(parts)


def ensure_own_cert(ns: list[str] | None = None, now: float | None = None) -> bool:
    """Make the authority if there is none; (re-)issue the server certificate when the names changed or it
    runs out within 60 days. Returns True if a new server certificate was written."""
    import tempfile
    import time
    ns = sorted(ns if ns is not None else names())
    os.makedirs(OWN_TLS, mode=0o700, exist_ok=True)
    ca, cakey = os.path.join(OWN_TLS, "ca.pem"), os.path.join(OWN_TLS, "ca.key")
    crt, key, meta = os.path.join(OWN_TLS, "cert.pem"), os.path.join(OWN_TLS, "key.pem"), os.path.join(OWN_TLS, "names.json")
    if not (os.path.exists(ca) and os.path.exists(cakey)):
        import socket
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                        "-days", "7300", "-keyout", cakey, "-out", ca,
                        "-subj", f"/CN={socket.gethostname()} Backup Vault authority/O=Cynthology",
                        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                        "-addext", "keyUsage=critical,keyCertSign,cRLSign"], check=True, capture_output=True)
        os.chmod(cakey, 0o600)
    try:
        old = json.load(open(meta))
    except (OSError, ValueError):
        old = {}
    if set(ns) <= set(old.get("names") or []) and old.get("until", 0) > (now or time.time()) + 60 * 86400 and os.path.exists(crt):
        return False          # (an address gone is no reason to restart the vault under running backups)
    ns = sorted(set(ns) | set(old.get("names") or [])) if old.get("until", 0) > (now or time.time()) else ns
    with tempfile.TemporaryDirectory() as d:
        k, csr, leaf, ext = (os.path.join(d, n) for n in ("k.pem", "c.csr", "c.pem", "ext.cnf"))
        with open(ext, "w") as f:
            f.write(f"subjectAltName={_san(ns)}\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
                    "keyUsage=critical,digitalSignature\n")
        subprocess.run(["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                        "-keyout", k, "-out", csr, "-subj", f"/CN={ns[0] if ns else 'vault'}"], check=True, capture_output=True)
        subprocess.run(["openssl", "x509", "-req", "-in", csr, "-CA", ca, "-CAkey", cakey, "-CAcreateserial",
                        "-days", "825", "-out", leaf, "-extfile", ext], check=True, capture_output=True)
        chain = open(leaf).read() + open(ca).read()           # (the authority goes along: senders pin it)
        for path, data, mode in ((crt, chain, 0o644), (key, open(k).read(), 0o600)):
            fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "w") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
    write_json(meta, {"names": ns, "until": int((now or time.time()) + 825 * 86400)})
    return True


def own_cert(cfg: dict) -> bool:
    """Vaults set up before it had its own certificate keep the NAS's until switched (their senders pinned it)."""
    if "own_cert" in cfg:
        return bool(cfg["own_cert"])
    return not any(not a.startswith("buddy-") for a in accounts())


def anchor(cfg: dict | None = None) -> str:
    """The certificate senders pin: the vault's own authority, or (older vaults) the NAS certificate."""
    return os.path.join(OWN_TLS, "ca.pem") if own_cert(cfg if cfg is not None else load()) else TLS_CERT


def refresh_cert() -> None:
    """Called by the health check: new addresses (Tailscale came up, a DDNS name) -> new server certificate."""
    cfg = load()
    if not cfg.get("enabled") or not own_cert(cfg):
        return
    if ensure_own_cert() and not DEV:
        run(["systemctl", "restart", UNIT], check=False)


def render_env(cfg: dict, path: str) -> str:
    """Environment for the packaged unit (pure; unit tested)."""
    args = ["--tls", "--tls-cert", f"{DIR}/tls/cert.pem", "--tls-key", f"{DIR}/tls/key.pem",
            "--private-repos", "--htpasswd-file", HTPASSWD]
    if cfg.get("append_only", True):
        args.append("--append-only")
    return f"BACKUP_DIR={path}\nLISTEN=:{int(cfg['port'])}\nARGS=\"{' '.join(args)}\"\n"


def _root_dirs() -> None:
    """The settings folder and its tls/ belong to root, readable by the service's group: root copies the
    certificate in and writes the accounts file there, so the service account (if it were taken over) must
    not be able to swap anything in them for a link. Older versions gave them to the service account."""
    import grp
    import shutil
    gid = grp.getgrnam(SVC_USER).gr_gid
    os.makedirs(DIR, mode=0o750, exist_ok=True)
    for d in (DIR, os.path.join(DIR, "tls")):
        if os.path.islink(d) or (os.path.lexists(d) and not os.path.isdir(d)):
            os.unlink(d)
        elif d != DIR and os.path.isdir(d) and os.lstat(d).st_uid != 0:
            shutil.rmtree(d)                   # (only a copy of the NAS certificate in it)
        os.makedirs(d, mode=0o750, exist_ok=True)
        os.chown(d, 0, gid, follow_symlinks=False)
        os.chmod(d, 0o750)
    for n in os.listdir(DIR):               # anything else the service account placed: not a link
        p = os.path.join(DIR, n)
        if os.path.islink(p):
            os.unlink(p)


def apply(cfg: dict) -> None:
    if DEV:
        return
    if not cfg["enabled"]:
        run(["systemctl", "disable", "--now", UNIT], check=False)
        return
    path = data_dir(cfg)
    if not path:
        raise HTTPException(400, "choose the storage pool for the vault")
    if subprocess.run(["id", SVC_USER], capture_output=True).returncode != 0:
        raise HTTPException(500, "restic-rest-server is not installed - update Cynthology")
    os.makedirs(path, exist_ok=True)
    run(["chown", f"{SVC_USER}:{SVC_USER}", path])
    os.chmod(path, 0o700)
    _root_dirs()
    if not os.path.exists(HTPASSWD):
        _write_htpasswd({})
    cfg["own_cert"] = own_cert(cfg)
    if cfg["own_cert"]:
        ensure_own_cert()
        src_crt, src_key = os.path.join(OWN_TLS, "cert.pem"), os.path.join(OWN_TLS, "key.pem")
    else:
        src_crt, src_key = TLS_CERT, TLS_KEY
    write_atomic(ENV_FILE, render_env(cfg, path))
    os.makedirs(os.path.dirname(DROPIN), exist_ok=True)
    with open(DROPIN, "w") as f:
        f.write("# Managed by Cynthology (Control Panel > File Services > Backup Vault)\n[Service]\n"
                f"EnvironmentFile={ENV_FILE}\n"
                # the NAS certificate, copied for the service account each start (so renewals apply)
                f"ExecStartPre=+/usr/bin/install -o {SVC_USER} -m 0600 {src_crt} {DIR}/tls/cert.pem\n"
                f"ExecStartPre=+/usr/bin/install -o {SVC_USER} -m 0600 {src_key} {DIR}/tls/key.pem\n"
                f"ReadWritePaths={path}\n")
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", UNIT], check=False)
    run(["systemctl", "restart", UNIT])


def repo_sizes(cfg: dict) -> dict[str, int]:
    path = data_dir(cfg)
    out = {}
    if not path or not os.path.isdir(path):
        return out
    for name in accounts():
        p = os.path.join(path, name)
        if os.path.isdir(p):
            r = subprocess.run(["du", "-sb", p], capture_output=True, text=True)
            out[name] = int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout else 0
    return out


# ---------- API ----------

class VaultCfg(BaseModel):
    enabled: bool
    port: int = 6281
    pool_id: int | None = None
    append_only: bool = True


class Account(BaseModel):
    name: str
    password: str = ""            # empty = remove the account (its backups stay)


@router.get("")
def get_vault(_=Depends(require_admin)):
    cfg = load()
    active = not DEV and subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0
    return {**cfg, "own_cert": own_cert(cfg), "running": active, "accounts": sorted(accounts()), "sizes": repo_sizes(cfg),
            "fingerprint": fingerprint(), "path": data_dir(cfg)}


@router.put("")
def put_vault(body: VaultCfg, _=Depends(require_admin)):
    from . import settings
    ui = settings.get_all()
    if not 1024 <= body.port <= 65535 or body.port in (int(ui["http_port"]), int(ui["https_port"]), 5005, 5006):
        raise HTTPException(400, "choose a free port between 1024 and 65535")
    cfg = {**load(), **body.model_dump()}
    if cfg["enabled"] and not data_dir(cfg):
        raise HTTPException(400, "choose the storage pool for the vault")
    apply(cfg)
    save(cfg)
    return {"ok": True}


@router.put("/account")
def put_account(body: Account, _=Depends(require_admin)):
    if not ACCOUNT_RE.fullmatch(body.name):
        raise HTTPException(400, "account name: lowercase letters, digits, - and _ (e.g. the sending NAS's name)")
    acc = accounts()
    if body.password:
        if len(body.password) < 12:
            raise HTTPException(400, "use a password of at least 12 characters")
        acc[body.name] = _hash(body.password)
    else:
        acc.pop(body.name, None)
    _write_htpasswd(acc)
    if not DEV and load()["enabled"]:
        run(["systemctl", "reload-or-restart", UNIT], check=False)
    return {"ok": True}


@router.post("/own-cert")
def use_own_cert(_=Depends(require_admin)):
    """Older vaults used the NAS certificate. Switching gives the vault its own (needed for buddy backup and for
    senders reaching it over Tailscale); NAS boxes already sending here are asked once to trust the new one."""
    cfg = {**load(), "own_cert": True}
    if cfg.get("enabled"):
        apply(cfg)
    save(cfg)
    return {"ok": True, "fingerprint": fingerprint()}
