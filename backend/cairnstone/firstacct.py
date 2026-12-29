"""The ready-to-boot image's first start: it has no user account yet, so the sign-in page offers to create the
administrator (like a new Synology's Web Assistant). Only while the image's marker is there AND the system has no
person's account, only from the local network, and only once: the marker goes as soon as the account exists."""
import ipaddress
import os
import pwd
import re
import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/first-account", tags=["first-account"])
MARKER = os.path.join(STATE_DIR, "first-account")       # (written by image/build-img.sh, nowhere else)
NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
RESERVED = {"root", "admin", "administrator", "guest", "nobody", "daemon", "sys", "bin", "www-data", "cairnstone",
            "sudo", "users", "operator", "backup", "mail", "news", "proxy", "list", "irc", "games", "man", "lp"}
_LOCK = threading.Lock()


def people() -> list[str]:
    """Accounts of people (not system accounts): uid 1000-59999 with a login shell or made by Cairnstone."""
    return [p.pw_name for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000 and p.pw_name != "nobody"]


def is_open() -> bool:
    return os.path.exists(MARKER) and not people()


def local_client(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_loopback or a.is_link_local or (a.is_private and not a.is_global)


@router.get("")
def status(request: Request):
    ip = request.client.host if request.client else ""
    return {"open": is_open() and local_client(ip)}


class First(BaseModel):
    username: str
    password: str
    full_name: str = ""


@router.post("")
def create(body: First, request: Request):
    from .auth import _new_session, _log
    from .users import check_full_name, check_password
    ip = request.client.host if request.client else ""
    if not local_client(ip):
        raise HTTPException(403, "The first account can only be created from the local network")
    name = body.username.strip()
    if not NAME_RE.fullmatch(name) or name in RESERVED:
        raise HTTPException(400, "User name: lower-case letters, digits, - and _, starting with a letter "
                                 "(not root, admin or another system name)")
    check_password(body.password, name)
    full = check_full_name(body.full_name)
    with _LOCK:
        if not is_open():
            raise HTTPException(409, "This NAS already has an account - sign in instead")
        try:
            pwd.getpwnam(name)
            raise HTTPException(400, "That name is taken by a system account - choose another")
        except KeyError:
            pass
        # a person's account with a shell (like the one the Debian installer makes): it may sign in over SSH too
        run(["useradd", "-m", "-s", "/bin/bash", "-G", "users,sudo,cairnstone-admin", "-c", full, name])
        run(["chpasswd"], input=f"{name}:{body.password}\n")
        run(["smbpasswd", "-a", "-s", name], input=f"{body.password}\n{body.password}\n", check=False)
        try:
            os.remove(MARKER)
        except FileNotFoundError:
            pass
    try:
        from .shares import ensure_home
        ensure_home(name)
    except Exception:  # noqa: BLE001 - (the home folder comes with the first sign-in otherwise)
        pass
    _log("first-account", name, ip, "administrator created on the first start")
    if DEV:
        return {"ok": True}
    return _new_session(name, ip, request.headers.get("user-agent", ""))
