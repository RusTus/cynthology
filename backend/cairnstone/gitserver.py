"""Git Server: host Git repositories on the NAS and push/pull them over SSH.

Like DSM's Git Server: an administrator picks which users may use it. Those users get a login shell that
only runs git's own push/pull commands (rootfs/usr/lib/cairnstone/git-login - and SFTP while it's on): no
terminal, no other commands, no forwarding. Repositories are folders in shared folders, so the shared
folders' permissions decide who may read and write which repository:

    git clone ssh://alice@nas/volume1/projects/website.git

Administrators use git with their own accounts as they are. Local accounts only (a domain's accounts get
their shell from the domain).
"""
import os
import pwd
import re
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import safepath
from . import shares as shares_mod
from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_json

router = APIRouter(prefix="/api/git", tags=["git"])
CFG = os.path.join(STATE_DIR, "gitserver.json")
SHELL = "/usr/lib/cairnstone/git-login"
NOLOGIN = "/usr/sbin/nologin"
SFTP_FLAG = "/etc/cairnstone/git-sftp"
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def load() -> dict:
    import json
    try:
        c = json.load(open(CFG))
    except (OSError, ValueError):
        c = {}
    return {"users": [u for u in c.get("users", []) if isinstance(u, str)]}


def installed() -> bool:
    return DEV or os.path.exists("/usr/bin/git-shell")


def _local(name: str):
    if DEV:
        return None
    try:
        p = pwd.getpwnam(name)
    except KeyError:
        return None
    return p if 1000 <= p.pw_uid < 60000 else None


def allowed_users() -> list[str]:
    """The users with Git access that exist (for sshd's Match block)."""
    return [u for u in load()["users"] if DEV or _local(u)]


def apply(users: list[str]) -> None:
    from . import fileservices
    from .auth import _is_admin as is_admin_user
    before = set(load()["users"])
    want = sorted({u for u in users if DEV or (_local(u) and not is_admin_user(u))})
    write_json(CFG, {"users": want})
    if not DEV:
        _shells()
        for u in want:
            p = _local(u)
            if p and p.pw_shell != SHELL:
                run(["usermod", "-s", SHELL, u])
        for u in before - set(want):           # (back to no login at all - only if it's still ours)
            p = _local(u)
            if p and p.pw_shell == SHELL:
                run(["usermod", "-s", NOLOGIN, u])
        sftp_flag(fileservices.load()["sftp"]["users"])
        fileservices.apply_sshd(fileservices.load()["sftp"]["users"])


def _shells() -> None:
    lines = open("/etc/shells").read().splitlines()
    if SHELL not in lines:
        with open("/etc/shells", "a") as f:
            f.write(SHELL + "\n")


def sftp_flag(on: bool) -> None:
    """The git shell allows SFTP only while it's on for users (File Services > SFTP)."""
    if DEV:
        return
    if on:
        os.makedirs(os.path.dirname(SFTP_FLAG), exist_ok=True)
        open(SFTP_FLAG, "w").close()
    elif os.path.exists(SFTP_FLAG):
        os.remove(SFTP_FLAG)


def install() -> None:
    if DEV or installed():
        return
    r = subprocess.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "git"], capture_output=True, text=True,
                       env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"}, timeout=1800)
    if r.returncode != 0:
        raise HTTPException(500, "couldn't install git: " + (r.stderr or r.stdout).strip()[-300:])


# ---------- API ----------

@router.get("")
def get(_=Depends(require_admin)):
    from . import fileservices
    from .auth import _is_admin as is_admin_user
    users = [] if DEV else [p.pw_name for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000 and not is_admin_user(p.pw_name)]
    return {"installed": installed(), "users": load()["users"], "candidates": sorted(users),
            "sftp": fileservices.load()["sftp"]["users"],
            "shares": [s["name"] for s in shares_mod.load() if not s.get("usb") and not s.get("homes")]}


class Settings(BaseModel):
    users: list[str] = Field(max_length=1000)


@router.put("")
def put(body: Settings, _=Depends(require_admin)):
    install()
    apply(body.users)
    return {"ok": True}


class NewRepo(BaseModel):
    share: str
    path: str = Field("", max_length=500)       # folder inside the share ("" = its top)
    name: str


@router.post("/repos")
def new_repo(body: NewRepo, _=Depends(require_admin)):
    """An empty ("bare") repository to push to: <share>/<path>/<name>.git. Made root-only in a temporary
    folder and moved into place (nothing a user could swap meanwhile), then given its shared folder's permissions."""
    install()
    name = body.name[:-4] if body.name.endswith(".git") else body.name
    if not NAME_RE.fullmatch(name) or name.startswith("."):
        raise HTTPException(400, "name: letters, digits, . _ - (not starting with a dot)")
    s = next((x for x in shares_mod.load() if x["name"] == body.share and not x.get("usb")), None)
    if not s:
        raise HTTPException(404, "no such shared folder")
    if s.get("encrypted") and not shares_mod.unlocked(s):
        raise HTTPException(409, "the shared folder is locked")
    root = os.path.realpath(s["path"])
    top = safepath.open_dir(root, root)
    try:
        pfd = safepath.makedirs_at(top, body.path.strip("/")) if body.path.strip("/") else os.dup(top)
    finally:
        os.close(top)
    final = name + ".git"
    tmp = f".new-repo-{os.urandom(4).hex()}"
    try:
        if safepath.lstat_at(pfd, final) is not None:
            raise HTTPException(409, f"{final} already exists there")
        os.mkdir(tmp, 0o700, dir_fd=pfd)
        where = f"/proc/{os.getpid()}/fd/{pfd}/{tmp}"
        if not DEV:
            run(["git", "-c", "init.defaultBranch=main", "init", "--bare", "--shared=group", "-q", where])
        else:
            os.makedirs(os.path.join(where, "refs"), exist_ok=True)
        os.rename(tmp, final, src_dir_fd=pfd, dst_dir_fd=pfd)
        full = os.path.join(f"/proc/{os.getpid()}/fd/{pfd}", final)
        if not DEV:
            # the shared folder's own permissions, as on everything else in it (without following links)
            os.chmod(full, 0o2775)
            shares_mod.sync_group_perms(full, s)
            shares_mod.apply_acls(full, s, s)
    except BaseException:
        safepath.remove_at(pfd, tmp)
        raise
    finally:
        os.close(pfd)
    rel = "/".join(p for p in (body.path.strip("/"), final) if p)
    return {"ok": True, "path": f"{s['path']}/{rel}", "url": f"ssh://<user>@<nas>{s['path']}/{rel}"}

