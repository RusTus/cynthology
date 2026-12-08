"""Local users and groups (Linux accounts + Samba password database kept in sync)."""
import grp
import pwd
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import current_user, require_admin
from .util import DEV, run, valid_name

router = APIRouter(prefix="/api/users", tags=["users"])
MIN_UID = 1000
_DEV_USERS = [{"name": "admin", "uid": 1000, "full_name": "Administrator", "groups": ["cairnstone-admin", "users"]},
              {"name": "alice", "uid": 1001, "full_name": "Alice", "groups": ["users"]}]


class UserCreate(BaseModel):
    name: str
    password: str
    full_name: str = ""
    admin: bool = False


class Password(BaseModel):
    password: str


class UserEdit(BaseModel):
    full_name: str | None = None
    email: str | None = None
    admin: bool | None = None
    disabled: bool | None = None
    groups: list[str] | None = None


class GroupBody(BaseModel):
    name: str = ""
    members: list[str] = []


# ---------- password rules (Advanced tab) ----------
POLICY_DEFAULTS = {"min_length": 8, "mixed_case": False, "digit": False, "special": False,
                   "exclude_name": False, "exclude_common": True, "history": 0,
                   "max_age_days": 0, "change_after_reset": False}
# the most used passwords (the ones every password-guessing list starts with)
COMMON = set("""123456 123456789 12345678 password qwerty123 qwerty 1q2w3e4r 111111 123123 1234567890 1234567
abc123 password1 iloveyou 000000 qwertyuiop 1qaz2wsx admin admin123 welcome welcome1 letmein monkey dragon
football baseball sunshine princess master shadow superman trustno1 passw0rd p@ssw0rd p@ssword password123
changeme secret 654321 666666 7777777 88888888 99999999 asdfghjkl zxcvbnm qazwsx 1q2w3e 123qwe 123321
starwars whatever freedom computer internet michael charlie jordan23 hello123 summer2024 winter2024
spring2025 summer2025 autumn2025 winter2025 synology administrator root toor raspberry ubuntu""".split())


def policy() -> dict:
    from . import settings
    p = settings.get("password_policy") or {}
    return {**POLICY_DEFAULTS, **{k: v for k, v in p.items() if k in POLICY_DEFAULTS}}


def policy_problems(pw: str, name: str = "", pol: dict | None = None) -> list[str]:
    pol = pol or policy()
    out = []
    if len(pw) < max(8, int(pol["min_length"])):
        out.append(f"at least {max(8, int(pol['min_length']))} characters")
    if pol["mixed_case"] and not (any(c.islower() for c in pw) and any(c.isupper() for c in pw)):
        out.append("upper- and lowercase letters")
    if pol["digit"] and not any(c.isdigit() for c in pw):
        out.append("a number")
    if pol["special"] and all(c.isalnum() for c in pw):
        out.append("a special character (such as ! # % or a space)")
    if pol["exclude_name"] and name and len(name) >= 3 and name.lower() in pw.lower():
        out.append("not the user name")
    if pol["exclude_common"] and pw.lower() in COMMON:
        out.append("not one of the most common passwords")
    return out


def _groups_of(user: str) -> list[str]:
    return [g.gr_name for g in grp.getgrall() if user in g.gr_mem]


def _shadow() -> dict:
    out = {}
    try:
        with open("/etc/shadow") as f:
            for line in f:
                x = line.rstrip("\n").split(":")
                if len(x) >= 8:
                    out[x[0]] = x
    except OSError:
        pass
    return out


def disabled(fields: list[str] | None) -> bool:
    """Locked (usermod -L) or the account's expiry date has passed (usermod -e)."""
    if not fields:
        return False
    if fields[1].startswith("!"):
        return True
    return fields[7].strip().isdigit() and int(fields[7]) * 86400 <= time.time()


def pw_expires(fields: list[str] | None, pol: dict | None = None) -> int | None:
    """When the password expires under the NAS's rules (Unix time), or None."""
    pol = pol or policy()
    days = int(pol.get("max_age_days") or 0)
    if not days or not fields or not fields[2].isdigit() or int(fields[2]) == 0:
        return None
    return (int(fields[2]) + days) * 86400


def must_change(name: str) -> bool:
    """Sign-in leads straight to 'choose a new password': the administrator reset it (and the rules ask
    for that) or the password is older than the rules allow."""
    if DEV or "\\" in name:
        return False
    from .account import profile
    if profile(name).get("must_change"):
        return True
    exp = pw_expires(_shadow().get(name))
    return bool(exp and exp <= time.time())


def _set_must_change(name: str, value: bool) -> None:
    from . import account
    with account._lock:
        d = account._load()
        p = d.setdefault(name.lower(), {})
        if value:
            p["must_change"] = True
        elif not p.pop("must_change", None):
            return
        account._save_all(d)


@router.get("")
def list_users(_=Depends(require_admin)):
    from .account import profile
    if DEV:
        return [{**u, "email": profile(u["name"]).get("email", ""), "disabled": u.get("disabled", False),
                 "admin": "cairnstone-admin" in u["groups"], "pw_expires": None,
                 "must_change": bool(profile(u["name"]).get("must_change"))} for u in _DEV_USERS]
    sh, pol = _shadow(), policy()
    out = []
    for p in pwd.getpwall():
        if not MIN_UID <= p.pw_uid < 60000:
            continue
        g = _groups_of(p.pw_name)
        prof = profile(p.pw_name)
        out.append({"name": p.pw_name, "uid": p.pw_uid, "full_name": p.pw_gecos.split(",")[0], "groups": g,
                    "admin": "cairnstone-admin" in g, "email": prof.get("email", ""),
                    "disabled": disabled(sh.get(p.pw_name)), "pw_expires": pw_expires(sh.get(p.pw_name), pol),
                    "must_change": bool(prof.get("must_change"))})
    return out


def check_password(pw: str, name: str = "") -> None:
    """The NAS's password rules (Users & Groups > Advanced) for a new password."""
    probs = policy_problems(pw, name)
    if probs:
        raise HTTPException(400, "the password needs " + ", ".join(probs))
    if len(pw) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in pw):
        # (chpasswd and smbpasswd read lines: a line break would start another account's entry)
        raise HTTPException(400, "password can't contain line breaks or control characters (max. 256 characters)")


def check_full_name(name: str) -> str:
    name = name.strip()
    if len(name) > 100 or any(c in name for c in ":,=\\") or any(ord(c) < 32 for c in name):
        raise HTTPException(400, "full name: up to 100 characters, without : , = or \\")
    return name


def apply_password(name: str, pw: str, revoke_apps: bool = False) -> None:
    """New password for a local account (Linux + Samba); signs the account out everywhere (also WebDAV
    sign-ins remembered for a few minutes). revoke_apps (an administrator's reset - the account may be in
    the wrong hands): its app passwords stop working too."""
    check_password(pw, name)
    run(["chpasswd"], input=f"{name}:{pw}\n")
    run(["smbpasswd", "-s", name], input=f"{pw}\n{pw}\n")
    _mail_sync()
    from .auth import end_sessions
    end_sessions(name)
    from . import webdav
    webdav.forget(name)
    if revoke_apps:
        from . import ncsync
        ncsync.remove_user(name)


def _mail_sync() -> None:
    """Webmail takes the NAS password: the Mail Server's copy of the accounts follows every change."""
    try:
        from . import mailserver
        mailserver.sync_users()
    except Exception:  # noqa: BLE001 - (never stands in the way of the change itself)
        pass


def _refresh_privileges() -> None:
    """'Only these users' rules are written out as names for Samba/sshd: refresh after user changes."""
    try:
        from .privileges import apply, load
        if load():
            apply()
    except Exception as e:
        print("privileges:", e)


@router.post("")
def create_user(body: UserCreate, _=Depends(require_admin)):
    valid_name(body.name, "username")
    check_password(body.password, body.name)
    body.full_name = check_full_name(body.full_name)
    groups = "users,cairnstone-admin" if body.admin else "users"
    run(["useradd", "-m", "-s", "/usr/sbin/nologin", "-G", groups, "-c", body.full_name, body.name])
    run(["chpasswd"], input=f"{body.name}:{body.password}\n")
    run(["smbpasswd", "-a", "-s", body.name], input=f"{body.password}\n{body.password}\n")
    from .shares import ensure_home
    try:
        ensure_home(body.name)
    except HTTPException:
        pass
    if DEV:
        _DEV_USERS.append({"name": body.name, "uid": 1000 + len(_DEV_USERS), "full_name": body.full_name,
                           "groups": groups.split(",")})
    _mail_sync()
    return {"ok": True}


@router.put("/{name}/password")
def set_password(name: str, body: Password, _=Depends(require_admin)):
    valid_name(name, "username")
    apply_password(name, body.password, revoke_apps=True)
    if policy()["change_after_reset"]:
        _set_must_change(name, True)
    return {"ok": True}


def _user_exists(name: str) -> None:
    if DEV:
        if not any(u["name"] == name for u in _DEV_USERS):
            raise HTTPException(404, "no such user")
        return
    try:
        if pwd.getpwnam(name).pw_uid < MIN_UID:
            raise KeyError
    except KeyError:
        raise HTTPException(404, "no such user")


def _editable_groups() -> set[str]:
    return {g["name"] for g in list_groups()}


PROTECTED_GROUPS = ("users", "cairnstone-admin")


@router.get("/policy")
def get_policy(_=Depends(require_admin)):
    return policy()


@router.put("/policy")
def put_policy(body: dict, _=Depends(require_admin)):
    pol = policy()
    for k, v in body.items():
        if k not in POLICY_DEFAULTS:
            raise HTTPException(400, f"unknown setting {k}")
        if isinstance(POLICY_DEFAULTS[k], bool):
            pol[k] = bool(v)
        else:
            try:
                pol[k] = int(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} must be a number")
    if not 8 <= pol["min_length"] <= 64:
        raise HTTPException(400, "minimum length: 8 to 64 characters")
    if not 0 <= pol["max_age_days"] <= 3650:
        raise HTTPException(400, "password expiry: 0 (never) to 3650 days")
    pol["history"] = 0
    from . import settings
    settings.update(password_policy=pol)
    return pol


@router.get("/policy/mine")
def my_policy(user=Depends(current_user)):
    """The rules, for the 'choose a new password' screen any user sees."""
    p = policy()
    return {k: p[k] for k in ("min_length", "mixed_case", "digit", "special", "exclude_name", "exclude_common")}


class Check(BaseModel):
    password: str
    name: str = ""


@router.post("/policy/check")
def check_policy(body: Check, _=Depends(require_admin)):
    return {"problems": policy_problems(body.password, body.name)}


@router.post("/groups")
def create_group(body: GroupBody, _=Depends(require_admin)):
    valid_name(body.name, "group name")
    if body.name in _editable_groups() or (not DEV and _group_exists(body.name)):
        raise HTTPException(409, "a group with that name exists")
    run(["groupadd", "-K", f"GID_MIN={MIN_UID}", body.name])
    if DEV:
        _DEV_GROUPS.append({"name": body.name, "members": []})
    _set_members(body.name, body.members)
    return {"ok": True}


def _group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def _set_members(group: str, members: list[str]) -> None:
    users = {u["name"] for u in list_users()}
    bad = [m for m in members if m not in users]
    if bad:
        raise HTTPException(400, f"unknown user: {', '.join(bad)}")
    if DEV:
        next(g for g in _DEV_GROUPS if g["name"] == group)["members"] = sorted(set(members))
        return
    run(["gpasswd", "-M", ",".join(sorted(set(members))), group])
    _refresh_privileges()


@router.put("/groups/{name}")
def edit_group(name: str, body: GroupBody, admin=Depends(require_admin)):
    valid_name(name, "group name")
    if name not in _editable_groups():
        raise HTTPException(404, "no such group")
    if name == "cairnstone-admin" and admin["user"] not in body.members and "\\" not in admin["user"]:
        raise HTTPException(400, "you can't remove yourself from the administrators")
    if name == "users":
        raise HTTPException(400, "every user is in 'users' - it can't be edited")
    _set_members(name, body.members)
    return {"ok": True}


@router.delete("/groups/{name}")
def delete_group(name: str, _=Depends(require_admin)):
    valid_name(name, "group name")
    if name in PROTECTED_GROUPS:
        raise HTTPException(400, "built-in group")
    if name not in _editable_groups():
        raise HTTPException(404, "no such group")
    run(["groupdel", name])
    if DEV:
        _DEV_GROUPS[:] = [g for g in _DEV_GROUPS if g["name"] != name]
    _refresh_privileges()
    return {"ok": True}


_DEV_GROUPS = [{"name": "users", "members": ["admin", "alice"]}, {"name": "cairnstone-admin", "members": ["admin"]}]


def list_groups(_=None):
    if DEV:
        return [{**g, "builtin": g["name"] in PROTECTED_GROUPS} for g in _DEV_GROUPS]
    out = []
    users = {p.pw_name for p in pwd.getpwall() if MIN_UID <= p.pw_uid < 60000}
    for g in grp.getgrall():
        if not ((MIN_UID <= g.gr_gid < 60000) or g.gr_name in PROTECTED_GROUPS):
            continue
        if g.gr_name in users and not g.gr_mem:      # (a user's own private group)
            continue
        members = list(g.gr_mem)
        if g.gr_name == "users":                      # (primary group of everyone created by useradd? list all)
            members = sorted(set(members) | {p.pw_name for p in pwd.getpwall()
                                              if MIN_UID <= p.pw_uid < 60000 and p.pw_gid == g.gr_gid})
        out.append({"name": g.gr_name, "members": members, "builtin": g.gr_name in PROTECTED_GROUPS})
    return out


router.add_api_route("/groups", list_groups, methods=["GET"], dependencies=[Depends(require_admin)])


@router.put("/{name}")
def edit_user(name: str, body: UserEdit, admin=Depends(require_admin)):
    """Description, email, administrator, groups, enabled/disabled."""
    valid_name(name, "username")
    _user_exists(name)
    if body.full_name is not None:
        full = check_full_name(body.full_name)
        if DEV:
            next(u for u in _DEV_USERS if u["name"] == name)["full_name"] = full
        else:
            run(["usermod", "-c", full, name])
    if body.email is not None:
        from . import account
        email = body.email.strip()
        if email and (len(email) > 254 or not account.EMAIL_RE.fullmatch(email)):
            raise HTTPException(400, "that doesn't look like an email address")
        with account._lock:
            d = account._load()
            d.setdefault(name.lower(), {})["email"] = email
            account._save_all(d)
    want = None
    if body.groups is not None:
        allowed = _editable_groups()
        bad = [g for g in body.groups if g not in allowed]
        if bad:
            raise HTTPException(400, f"unknown group: {', '.join(bad)}")
        want = set(body.groups)
    if body.admin is not None:
        want = set(want if want is not None else _groups_of(name) if not DEV else
                   next(u for u in _DEV_USERS if u["name"] == name)["groups"])
        (want.add if body.admin else want.discard)("cairnstone-admin")
    if want is not None:
        if name == admin["user"] and "cairnstone-admin" not in want and admin.get("admin"):
            raise HTTPException(400, "you can't take away your own administrator rights")
        want.add("users")
        if DEV:
            next(u for u in _DEV_USERS if u["name"] == name)["groups"] = sorted(want)
        else:
            extra = [g for g in _groups_of(name) if g not in _editable_groups()]   # (system groups stay)
            run(["usermod", "-G", ",".join(sorted(want | set(extra))), name])
        _refresh_privileges()
    if body.disabled is not None:
        if body.disabled and name == admin["user"]:
            raise HTTPException(400, "you can't disable your own account")
        if DEV:
            next(u for u in _DEV_USERS if u["name"] == name)["disabled"] = body.disabled
        elif body.disabled:
            run(["usermod", "-L", "-e", "1", name])
            run(["smbpasswd", "-d", name], check=False)
            from .auth import end_sessions
            end_sessions(name)
        else:
            run(["usermod", "-U", "-e", "", name])
            run(["smbpasswd", "-e", name], check=False)
        from . import auth
        auth._ACTIVE.pop(name, None)
        _mail_sync()
    return {"ok": True}


@router.delete("/{name}")
def delete_user(name: str, _=Depends(require_admin)):
    valid_name(name, "username")
    if name in ("root", "admin"):
        raise HTTPException(400, "cannot delete built-in account")
    run(["smbpasswd", "-x", name], check=False)
    run(["userdel", name])
    from .auth import end_sessions
    end_sessions(name)
    from .fileservices import remove_user       # (their rsync account and sharing links go too)
    remove_user(name)
    from . import ncsync, passkeys, sharelinks
    sharelinks.remove_user(name)
    passkeys.remove_user(name)
    ncsync.remove_user(name)
    from . import dav
    dav.remove_user(name)
    from . import photos
    photos.remove_user(name)
    _refresh_privileges()
    if DEV:
        _DEV_USERS[:] = [u for u in _DEV_USERS if u["name"] != name]
    _mail_sync()
    return {"ok": True}


if __name__ == "__main__":
    import getpass
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "reset-password":
        user = sys.argv[2]
        valid_name(user, "username")
        try:
            pwd.getpwnam(user)
        except KeyError:
            sys.exit(f"no such user: {user}")
        pw = getpass.getpass(f"New password for {user}: ")
        if pw != getpass.getpass("Again: "):
            sys.exit("the passwords don't match")
        try:
            apply_password(user, pw)
        except HTTPException as e:
            sys.exit(e.detail)
        print(f"Password of {user} changed (they are signed out everywhere).")
    else:
        sys.exit("usage: python3 -m cairnstone.users reset-password USER")
