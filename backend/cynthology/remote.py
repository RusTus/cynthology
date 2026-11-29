"""Remote access without opening router ports: Tailscale on the NAS (Control Panel > External Access).

The NAS joins your Tailscale network ("tailnet"); your phone and laptop, with the Tailscale app, then reach it
at its tailnet address or name from anywhere - also behind carrier-grade NAT, where port forwarding and the
VPN Server can't work. Tailscale's client is open source; the coordination service is Tailscale's (free for
home use) or your own Headscale server (Login server).

The client comes from Tailscale's own Debian repository: its signing key is downloaded over verified HTTPS and
accepted only if its fingerprint is the one pinned here, then apt checks every package with it.
"""
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, STATE_DIR, write_atomic, write_json

router = APIRouter(prefix="/api/remote", tags=["remote"])
CFG = os.path.join(STATE_DIR, "remote.json")
KEY_URL = "https://pkgs.tailscale.com/stable/debian/{codename}.noarmor.gpg"
REPO_LINE = "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/debian {codename} main\n"
KEYRING = "/usr/share/keyrings/tailscale-archive-keyring.gpg"
SOURCES = "/etc/apt/sources.list.d/tailscale.list"
# "Tailscale Inc. (Package repository signing key)", the key Tailscale's install instructions use
KEY_FPR = "2596A99EAAB33821893C0A79458CA832957F5868"
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?\Z")
INTERFACE = "tailscale0"


def load() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def trusted() -> bool:
    """Devices in the tailnet count as the home network for the firewall (firewall.render)."""
    c = load()
    return bool(c.get("enabled") and c.get("trust", True))


# ---------- the repository key ----------

def openpgp_fingerprint(data: bytes) -> str:
    """V4 fingerprint of the first (primary) public key packet in a binary OpenPGP key."""
    if not data:
        raise ValueError("empty key")
    b = data[0]
    if not b & 0x80:
        raise ValueError("not an OpenPGP key")
    if b & 0x40:                                   # new packet format
        tag, i = b & 0x3F, 1
        l0 = data[i]
        if l0 < 192:
            n, i = l0, i + 1
        elif l0 < 224:
            n, i = ((l0 - 192) << 8) + data[i + 1] + 192, i + 2
        elif l0 == 255:
            n, i = int.from_bytes(data[i + 1:i + 5], "big"), i + 5
        else:
            raise ValueError("unsupported packet length")
    else:                                          # old packet format
        tag, ltype, i = (b >> 2) & 0x0F, b & 0x03, 1
        if ltype == 3:
            raise ValueError("unsupported packet length")
        size = (1, 2, 4)[ltype]
        n, i = int.from_bytes(data[i:i + size], "big"), i + size
    if tag != 6:
        raise ValueError("doesn't start with a public key")
    body = data[i:i + n]
    if len(body) != n or not body or body[0] != 4:
        raise ValueError("not a version 4 key")
    return hashlib.sha1(b"\x99" + n.to_bytes(2, "big") + body).hexdigest().upper()


def _codename() -> str:
    try:
        for line in open("/etc/os-release"):
            if line.startswith("VERSION_CODENAME="):
                v = line.split("=", 1)[1].strip().strip('"')
                if re.fullmatch(r"[a-z]+", v):
                    return v
    except OSError:
        pass
    return "trixie"


def _add_repository() -> None:
    code = _codename()
    with urllib.request.urlopen(KEY_URL.format(codename=code), timeout=30) as r:      # (certificate verified)
        key = r.read(1 << 20)
    fpr = openpgp_fingerprint(key)
    if fpr != KEY_FPR:
        raise HTTPException(502, f"Tailscale's repository key has an unexpected fingerprint ({fpr}) - not installed")
    tmp = KEYRING + ".new"
    with open(tmp, "wb") as f:
        f.write(key)
    os.chmod(tmp, 0o644)
    os.replace(tmp, KEYRING)
    write_atomic(SOURCES, REPO_LINE.format(codename=code))
    os.chmod(SOURCES, 0o644)


# ---------- status ----------

def installed() -> bool:
    return DEV or bool(subprocess.run(["sh", "-c", "command -v tailscale"], capture_output=True).stdout.strip())


def ts_status() -> dict:
    if DEV:
        return {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/dev"}
    r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=15)
    try:
        return json.loads(r.stdout or "{}")
    except ValueError:
        return {}


@router.get("")
def status(_=Depends(require_admin)):
    c = load()
    out = {"installed": installed(), "enabled": bool(c.get("enabled")), "login_server": c.get("login_server", ""),
           "trust": c.get("trust", True), "state": None}
    if not out["installed"]:
        return out
    s = ts_status()
    me = s.get("Self") or {}
    https = _https_port()
    ips = me.get("TailscaleIPs") or []
    name = (me.get("DNSName") or "").rstrip(".")
    out.update(state=s.get("BackendState"), auth_url=s.get("AuthURL") or None, ips=ips, dns_name=name,
               tailnet=(s.get("CurrentTailnet") or {}).get("Name"), version=s.get("Version"),
               addresses=[f"https://{a if ':' not in a else '[' + a + ']'}:{https}" for a in ([name] if name else []) + ips[:1]])
    return out


def _https_port() -> int:
    try:
        from . import settings
        return int(settings.get_all()["https_port"])
    except Exception:
        return 5001


# ---------- actions ----------

@router.post("/install")
def install(_=Depends(require_admin)):
    from . import containers as ct
    if installed() and not DEV:
        return {"ok": True, "job": None}
    if DEV:
        return {"ok": True, "job": None}
    _add_repository()
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q; "
              "apt-get install -y -q tailscale; systemctl enable --now tailscaled; echo 'Tailscale installed.'")
    return {"ok": True, "job": ct.start_job("Install Tailscale", ["sh", "-c", script])}


class Connect(BaseModel):
    login_server: str = ""        # empty: Tailscale's service; else your Headscale, https://...
    auth_key: str = ""            # optional: join without signing in (e.g. a Headscale pre-auth key)
    trust: bool = True


def _hostname() -> str:
    h = re.sub(r"[^a-z0-9-]", "-", socket.gethostname().lower()).strip("-")
    return h[:63] or "cynthology"


@router.post("/connect")
def connect(body: Connect, _=Depends(require_admin)):
    if body.login_server and not URL_RE.match(body.login_server):
        raise HTTPException(400, "the login server must be an https:// address")
    if body.auth_key and not re.fullmatch(r"[A-Za-z0-9_:-]{8,200}", body.auth_key):
        raise HTTPException(400, "that doesn't look like an auth key")
    if not installed():
        raise HTTPException(400, "install Tailscale first")
    cfg = {**load(), "enabled": True, "login_server": body.login_server, "trust": body.trust}
    write_json(CFG, cfg)
    _refresh_firewall()
    if DEV:
        return {"ok": True}
    cmd = ["tailscale", "up", "--reset", f"--hostname={_hostname()}", "--accept-dns=false", "--accept-routes=false"]
    if body.login_server:
        cmd.append(f"--login-server={body.login_server}")
    keyfile = None
    if body.auth_key:            # (in a file, not on the command line where every process could see it)
        keyfile = f"/run/cynthology-ts-{secrets.token_hex(4)}"
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(body.auth_key)
        cmd.append(f"--auth-key=file:{keyfile}")
    # `tailscale up` waits until the sign-in is done: in the background; the page shows the sign-in link
    # from `tailscale status` meanwhile
    script = '"$@"; rc=$?; [ -n "$KEYFILE" ] && rm -f "$KEYFILE"; exit $rc'
    subprocess.run(["systemctl", "stop", "cyn-tailscale-up"], capture_output=True)
    subprocess.run(["systemd-run", "--unit=cyn-tailscale-up", "--collect", f"--setenv=KEYFILE={keyfile or ''}",
                    "--property=RuntimeMaxSec=1800", "sh", "-c", script, "sh", *cmd], capture_output=True, check=True)
    return {"ok": True}


@router.post("/disconnect")
def disconnect(logout: bool = False, _=Depends(require_admin)):
    """Turn remote access off; with logout, also remove this NAS from the tailnet (signing in again later)."""
    write_json(CFG, {**load(), "enabled": False})
    _refresh_firewall()
    if not DEV and installed():
        subprocess.run(["systemctl", "stop", "cyn-tailscale-up"], capture_output=True)
        subprocess.run(["tailscale", "logout" if logout else "down"], capture_output=True, timeout=30)
    return {"ok": True}


class Trust(BaseModel):
    trust: bool


@router.put("/trust")
def set_trust(body: Trust, _=Depends(require_admin)):
    write_json(CFG, {**load(), "trust": body.trust})
    _refresh_firewall()
    return {"ok": True}


def _refresh_firewall() -> None:
    from . import firewall
    cfg = firewall.load()
    if not firewall.needed(cfg) or DEV or not os.path.exists(firewall.NFT):
        return
    text = firewall.render(cfg)
    firewall._load_rules(text)
    write_atomic(firewall.NFT, text)
