"""Shared folders: Btrfs subvolumes exported over SMB (Samba) and optionally NFS.

Cairnstone owns /etc/samba/cyn-shares.conf (included from smb.conf) and
/etc/exports.d/cyn.exports, regenerating both from shares.json on every change.
"""
import json
import re
import os
import stat
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import current_user, require_admin
from .storage import load_pools
from .util import DEV, one_line, read_only, run, STATE_DIR, valid_name, valid_nfs_clients, valid_principal, write_atomic, write_json

router = APIRouter(prefix="/api/shares", tags=["shares"])
SHARES_FILE = os.path.join(STATE_DIR, "shares.json")
SHARES_META = ".cynthology-shares.json"   # copy on each volume, so importing the pool restores its shares
SMB_CONF = os.path.join(STATE_DIR, "cyn-shares.conf") if DEV else "/etc/samba/cyn-shares.conf"
AVAHI_FILE = os.path.join(STATE_DIR, "avahi-timemachine.service") if DEV else "/etc/avahi/services/cairnstone-timemachine.service"
NFS_CONF = os.path.join(STATE_DIR, "cyn.exports") if DEV else "/etc/exports.d/cyn.exports"


class Share(BaseModel):
    name: str
    pool_id: int
    description: str = ""
    smb: bool = True
    nfs: bool = False
    nfs_clients: str = ""                  # empty = this NAS's own subnet(s)
    recycle_bin: bool = True
    read_users: list[str] = []
    write_users: list[str] = ["@users"]
    quota_gb: int = 0                  # 0 = no limit (Btrfs pools)
    encrypted: bool = False            # gocryptfs; needs password at creation
    password: str = ""                 # only used to create an encrypted folder, never stored
    auto_unlock: bool = False          # store the key on the NAS and unlock at boot
    hidden: bool = False               # not listed when browsing the NAS (\\nas\<name> still works)
    hide_unreadable: bool = False      # users only see the folders and files they may open


def renamed_admins(shares: list[dict]) -> list[dict]:
    """Shares written before the rename name the administrators' group @cynthology-admin."""
    for s in shares if isinstance(shares, list) else []:
        for k in ("read_users", "write_users"):
            if isinstance(s, dict) and isinstance(s.get(k), list):
                s[k] = ["@cairnstone-admin" if e == "@cynthology-admin" else e for e in s[k]]
    return shares


def load() -> list[dict]:
    try:
        with open(SHARES_FILE) as f:
            return renamed_admins(json.load(f))
    except (OSError, ValueError):
        return []


NO_XATTR_FS = ("exfat", "vfat")       # USB filesystems without extended attributes
FRUIT = ["   fruit:metadata = stream", "   fruit:model = MacSamba", "   fruit:posix_rename = yes",
         "   fruit:veto_appledouble = no", "   fruit:nfs_aces = no", "   fruit:wipe_intentionally_left_blank_rfork = yes",
         "   fruit:delete_empty_adfiles = yes"]


def _smb_names(entries: list[str]) -> list[str]:
    """Samba wants names with spaces quoted: @"CORP\\Domain Users"."""
    out = []
    for e in entries:
        at, name = ("@", e[1:]) if e.startswith("@") else ("", e)
        out.append(f'{at}"{name}"' if " " in name else e)
    return out


def smb_block(s: dict) -> str:
    """One share's smb.conf section (pure; unit tested)."""
    # Apple's SMB extensions (fruit) must be loaded on EVERY share once any share uses them (Time Machine).
    streams = "streams_depot" if s.get("fstype") in NO_XATTR_FS else "streams_xattr"
    snaps = not s.get("usb") and not s.get("encrypted")
    vfs = ["catia", "fruit", streams] + (["btrfs", "shadow_copy2"] if snaps else []) + (["recycle"] if s.get("recycle_bin") else []) + \
        (["full_audit"] if s.get("audit") else [])
    block = [f"[{s['name']}]", f"   path = {s['path']}", f"   comment = {one_line(s.get('description', ''))}",
             f"   browseable = {'no' if s.get('hidden') else 'yes'}", "   read only = yes",
             f"   valid users = {' '.join(_smb_names(s['read_users'] + s['write_users']))}",
             f"   write list = {' '.join(_smb_names(s['write_users']))}",
             "   vfs objects = " + " ".join(vfs), *FRUIT, "   hide dot files = yes"]
    from .privileges import smb_hosts_allow, smb_invalid_users
    invalid, hosts = smb_invalid_users(), smb_hosts_allow()
    if invalid:
        block.append("   invalid users = " + " ".join(invalid))
    from .shield import smb_lines          # (Ransomware Shield: a computer/account cut off, or the folder frozen)
    shield_lines, shield_ro, shield_users = smb_lines(s["name"], hosts)
    if hosts and not shield_lines:
        block.append("   hosts allow = " + " ".join(hosts))
    block += shield_lines
    if shield_ro:           # (nobody writes here until an administrator releases it)
        block = [x if not x.startswith("   write list =") else "   write list =" for x in block]
    if shield_users:
        block = [x for x in block if not x.startswith("   invalid users =")]
        block.append("   invalid users = " + " ".join(sorted(set(invalid) | set(_smb_names(shield_users)))))
    if s.get("hide_unreadable"):
        # people without access don't see the folder in the share list, nor the items inside they can't open
        block += ["   access based share enum = yes", "   hide unreadable = yes"]
    if snaps:
        # snapshots (see snapshots.py) appear as Windows "Previous Versions"
        block += ["   shadow:snapdir = .snapshots", "   shadow:sort = desc", "   shadow:format = @GMT-%Y.%m.%d-%H.%M.%S"]
    if s.get("recycle_bin"):
        block += ["   recycle:repository = #recycle", "   recycle:keeptree = yes", "   recycle:versions = yes",
                  "   recycle:touch = yes", "   recycle:exclude_dir = .snapshots"]
    if s.get("audit"):      # Log Center > File access (syslog identifier smbd_audit)
        block += ["   full_audit:prefix = %u|%I|%S", "   full_audit:success = openat renameat unlinkat mkdirat",
                  "   full_audit:failure = none", "   full_audit:facility = LOCAL5", "   full_audit:priority = NOTICE"]
    if s.get("_fast_sync"):
        # (like DSM: a program's "flush to disk" doesn't wait for the drives - much faster for programs
        # that flush all the time, e.g. robocopy /Z; the last seconds of writes are at risk in a power cut)
        block.append("   strict sync = no")
    if s.get("time_machine"):
        block += ["   fruit:time machine = yes", "   durable handles = yes", "   kernel oplocks = no",
                  "   kernel share modes = no", "   posix locking = no"]
        if int(s.get("tm_max_gb") or 0) > 0:
            block.append(f"   fruit:time machine max size = {int(s['tm_max_gb'])}G")
    return "\n".join(block)


def _local_subnets() -> list[str]:
    try:
        from .vpn import lan_networks
        return lan_networks()
    except Exception:
        return []


def write_configs(shares: list[dict]) -> None:
    from . import settings
    fast = bool(settings.get("smb_fast_sync"))
    smb, nfs = [], []
    for s in shares:
        s = {**s, "_fast_sync": fast}
        if (s.get("encrypted") and not unlocked(s)) or s.get("converting"):
            continue                      # locked, or being encrypted/decrypted: nothing to share meanwhile
        if s.get("homes"):
            smb.append(homes_smb_block(s))
            continue
        if s["smb"]:
            smb.append(smb_block(s))
        if s["nfs"]:
            # NFS (sec=sys) trusts the user IDs a client claims: only the local network by default
            clients = s.get("nfs_clients") or " ".join(_local_subnets()) or "192.168.0.0/16"
            try:
                clients = valid_nfs_clients(clients)
            except HTTPException:
                continue                  # (never write an export line we did not validate)
            for c in clients.split():
                nfs.append(f"{s['path']} {c}(rw,sync,no_subtree_check,root_squash)")
    os.makedirs(os.path.dirname(SMB_CONF), exist_ok=True)
    write_atomic(SMB_CONF, "# Managed by Cairnstone - do not edit\n\n" + "\n\n".join(smb) + "\n")
    os.makedirs(os.path.dirname(NFS_CONF), exist_ok=True)
    write_atomic(NFS_CONF, "# Managed by Cairnstone - do not edit\n" + "\n".join(nfs) + "\n")
    write_json(SHARES_FILE, shares, indent=2)
    _save_volume_copies(shares)
    try:
        from .fileservices import write_rsyncd
        write_rsyncd()                     # rsync server modules follow the shared folders
    except Exception as e:
        print("rsyncd.conf:", e)
    try:
        from .apps import refresh_media_apps
        refresh_media_apps()               # (Jellyfin/Plex set to "all shared folders" get a new folder too)
        from .spk import media_share_access_bg
        media_share_access_bg()            # (and media server packages may read it)
    except Exception as e:  # noqa: BLE001
        print("media apps:", e)
    if os.path.exists(AVAHI_FILE):   # older versions announced Time Machine themselves; Samba does it now
        os.remove(AVAHI_FILE)
    run(["smbcontrol", "all", "reload-config"], check=False)
    run(["exportfs", "-ra"], check=False)


def homes_smb_block(s: dict) -> str:
    """User homes: //nas/home (and //nas/<username>) is each user's own folder."""
    base = {**s, "name": "home", "path": f"{s['path']}/%U", "read_users": [], "write_users": ["%U"], "description": "Your home folder"}
    home = smb_block(base)
    homes = smb_block({**base, "name": "homes", "path": f"{s['path']}/%S", "write_users": ["%S"]}).replace(
        "   browseable = yes", "   browseable = no")
    return home + "\n\n" + homes


def _save_volume_copies(shares: list[dict]) -> None:
    if DEV:
        return
    for p in load_pools():
        if not os.path.ismount(p["mount"]):
            continue
        mine = [{k: v for k, v in s.items() if k not in ("path", "pool_id")} for s in shares
                if s.get("pool_id") == p["id"] and not s.get("usb")]
        try:
            write_json(os.path.join(p["mount"], SHARES_META), mine, indent=1)
        except OSError:
            pass


META_FIELDS = {"name", "description", "smb", "nfs", "nfs_clients", "recycle_bin", "read_users", "write_users", "quota_gb",
               "encrypted", "auto_unlock", "hidden", "hide_unreadable", "cipher", "tm_max_gb", "time_machine", "audit", "compress"}


def _read_meta(path: str):
    """A shares/pool metadata file on a volume: only a plain file (no link, no pipe), at most 1 MB."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 1 << 20:
            return None
        return json.loads(os.read(fd, 1 << 20))
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def adopt_pool_shares(pool: dict, only: list[str] | None = None) -> list[str]:
    """After importing a pool: bring back its shared folders (saved settings, or every top-level folder).
    only: just these folders (a volume taken over from a Synology - chosen on the page)."""
    mount = pool["mount"] if not DEV else os.path.join(STATE_DIR, "root", pool["mount"].lstrip("/"))
    # a volume taken over from another NAS: nothing on it is trusted - its folders become plain, admins-only shares
    saved = None if only is not None else renamed_admins(_read_meta(os.path.join(mount, SHARES_META)))
    if saved is None:
        saved = []
        for name in sorted(os.listdir(mount)) if os.path.isdir(mount) else []:
            if name.startswith((".", "@", "#")) or name == "lost+found" or not os.path.isdir(os.path.join(mount, name)):
                continue
            try:
                valid_name(name)
            except HTTPException:
                continue
            if name.lower() in ("home", "homes"):
                continue                               # (reserved names - e.g. DSM's own "homes" folder)
            extra = {"write_users": ["@cairnstone-admin"]} if only is not None else {}
            saved.append(Share(name=name, pool_id=pool["id"], description="Imported", **extra).model_dump())
    shares = load()
    have = {s["name"].lower() for s in shares}
    added = []
    clean = []
    for s in saved if isinstance(saved, list) else []:
        # the metadata file comes from disks we did not set up: validate it like user input
        try:
            # (only the settings a shared folder has - never "homes", conversion state, keys or paths from the drive)
            s = {k: v for k, v in s.items() if k in META_FIELDS and isinstance(v, (str, int, float, bool, list, dict, type(None)))}
            if s.get("name", "").lower() in ("home", "homes"):
                continue
            s["tm_max_gb"] = int(s.get("tm_max_gb") or 0)
            valid_name(s.get("name", ""), "share name")
            for u in list(s.get("read_users", [])) + list(s.get("write_users", [])):
                valid_principal(u)
            s["description"] = one_line(s.get("description", ""))
            s["nfs_clients"] = valid_nfs_clients(s.get("nfs_clients", ""))
            if s.get("cipher") and s["cipher"] != f"{pool['mount']}/@enc/{s['name']}":
                continue
        except (HTTPException, AttributeError, TypeError):
            continue
        clean.append(s)
    for s in clean:
        path = os.path.join(mount, s["name"])
        if s["name"].lower() in have or not os.path.isdir(path) or os.path.islink(path):
            continue
        if only is not None and s["name"] not in only:
            continue
        shares.append({**Share(name=s["name"], pool_id=pool["id"]).model_dump(), **s, "pool_id": pool["id"], "path": path})
        added.append(s["name"])
    write_configs(shares)
    return added


@router.get("")
def list_shares(user=Depends(current_user)):
    out = [{**s, "locked": bool(s.get("encrypted")) and not unlocked(s)} for s in load()]
    if user.get("admin"):
        return out
    from .files import access          # others: only the folders they can use, without the user lists
    return [{k: v for k, v in s.items() if k not in ("read_users", "write_users", "user_quota", "cipher")}
            for s in out if access(user, s)]


@router.post("")
def create_share(body: Share, _=Depends(require_admin)):
    valid_name(body.name, "share name")
    body.description = one_line(body.description)
    body.nfs_clients = valid_nfs_clients(body.nfs_clients)
    for u in body.read_users + body.write_users:
        valid_principal(u)
    if body.name.lower() in ("home", "homes"):
        raise HTTPException(400, "'home' and 'homes' are used by the user home service - choose another name")
    shares = load()
    if any(s["name"].lower() == body.name.lower() for s in shares):
        raise HTTPException(409, "share already exists")
    pool = next((p for p in load_pools() if p["id"] == body.pool_id), None)
    if not pool:
        raise HTTPException(400, "no such volume")
    if body.quota_gb < 0:
        raise HTTPException(400, "quota must be 0 (no limit) or more")
    if body.encrypted:
        check_password(body.password)
    path = f"{pool['mount']}/{body.name}"
    if DEV:  # real folder under the dev state dir so File Station can be tried out
        path = os.path.join(STATE_DIR, "root", pool["mount"].lstrip("/"), body.name)
        os.makedirs(path, exist_ok=True)
    rec = {**body.model_dump(exclude={"password"}), "path": path}
    recovery = None
    if body.encrypted:
        rec["cipher"] = f"{pool['mount']}/@enc/{body.name}"
        recovery = encrypt_init(rec, body.password)
    else:
        _make_dir(path)
    if body.quota_gb:
        set_quota(rec["cipher"] if body.encrypted else path, body.quota_gb)
    # the permission lists on disk right away, not only at the next restart: SFTP, rsync and NFS only see the
    # file system - a new folder is 2775 root:users (every user may write) until its lists are applied
    if not DEV and (not body.encrypted or unlocked(rec)):
        apply_acls(path, {}, rec)
    shares.append(rec)
    write_configs(shares)
    return {**shares[-1], "recovery_key": recovery}


def _make_dir(path: str) -> None:
    """Btrfs subvolume when the volume is Btrfs (snapshot-able), plain directory otherwise.
    A folder that already exists there (e.g. created by hand, or left by an earlier setup) is
    adopted as it is - its contents are kept."""
    if os.path.isdir(path) and not os.path.islink(path):
        run(["chgrp", "users", path], check=False)
        return
    parent_fs = read_only(["stat", "-f", "-c", "%T", os.path.dirname(path)]).strip()
    if parent_fs == "btrfs":
        run(["btrfs", "subvolume", "create", path])
    else:
        run(["mkdir", "-p", path])
    run(["chgrp", "users", path])
    run(["chmod", "2775", path])


def ensure_share(name: str, rw_users: list[str], description: str = "Created by a package",
                 write_users: list[str] | None = None) -> str:
    """Used by packages (conf/resource data-share): create the share if missing, grant rw via ACL.
    write_users: who may write to it when it is created (default: all users)."""
    valid_name(name, "share name")
    shares = load()
    share = next((s for s in shares if s["name"].lower() == name.lower()), None)
    if not share:
        pools = load_pools()
        if not pools:
            raise HTTPException(400, "no volume to create shared folder on")
        extra = {"write_users": write_users} if write_users else {}
        share = create_share(Share(name=name, pool_id=pools[0]["id"], description=description, **extra))
    for u in rw_users:
        valid_name(u, "user")
        setfacl_tree(["-m", f"u:{u}:rwX,d:u:{u}:rwX"], share["path"])
    return share["path"]


@router.delete("/{name}")
def delete_share(name: str, delete_data: bool = False, _=Depends(require_admin)):
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share:
        raise HTTPException(404, "no such share")
    if delete_data:
        from .snapshots import locked_snaps
        if locked_snaps(share):
            raise HTTPException(423, "this folder has locked (immutable) snapshots - its data can't be deleted until the locks run out")
    if share.get("encrypted"):
        lock(share)
        if delete_data:
            run(["btrfs", "subvolume", "delete", share["cipher"]], check=False)
            run(["chattr", "-i", share["path"]], check=False)      # (the guard on the empty mount point)
            run(["rmdir", share["path"]], check=False)
            _forget_key(share)
    elif delete_data:
        run(["btrfs", "subvolume", "delete", share["path"]])
    write_configs([s for s in shares if s["name"] != name])
    return {"ok": True}


# ---------- Time Machine ----------

class TimeMachine(BaseModel):
    enabled: bool
    share: str = "TimeMachine"
    max_gb: int = 0           # 0 = no limit
    pool_id: int | None = None


@router.get("/timemachine/status")
def tm_status(_=Depends(current_user)):
    s = next((x for x in load() if x.get("time_machine")), None)
    return {"enabled": bool(s), "share": s["name"] if s else None, "max_gb": int(s.get("tm_max_gb") or 0) if s else 0}


@router.put("/timemachine/config")
def tm_config(body: TimeMachine, _=Depends(require_admin)):
    import uuid
    items = load()
    for x in items:                 # one Time Machine share at a time
        x.pop("time_machine", None)
    if body.enabled:
        valid_name(body.share, "share name")
        if not 0 <= body.max_gb <= 1_000_000:
            raise HTTPException(400, "size limit out of range")
        target = next((x for x in items if x["name"].lower() == body.share.lower()), None)
        if target and target.get("usb"):
            raise HTTPException(400, "pick a shared folder on a storage pool, not a USB drive")
        if not target:
            write_configs(items)
            pools = load_pools()
            if not pools:
                raise HTTPException(400, "create a storage pool first")
            create_share(Share(name=body.share, pool_id=body.pool_id or pools[0]["id"], description="Time Machine backups for Macs",
                               recycle_bin=False, write_users=["@users"]))
            items = load()
            target = next(x for x in items if x["name"] == body.share)
        target["time_machine"] = True
        target["tm_max_gb"] = body.max_gb
        target.setdefault("tm_uuid", str(uuid.uuid4()).upper())
        target["smb"] = True
    write_configs(items)
    # Samba announces Time Machine shares on Bonjour (_adisk._tcp) itself, but only when it starts
    run(["systemctl", "try-restart", "smbd"], check=False)
    return tm_status(None)


# ---------- quotas (Btrfs qgroups) ----------
# One qgroup per subvolume. "Simple quotas" (kernel 6.7+) are used when available: they cost
# almost nothing; classic qgroups otherwise.

def _fs_mount(path: str) -> str:
    return read_only(["findmnt", "-n", "-o", "TARGET", "-T", path]).strip()


def _fs_type(path: str) -> str:
    return read_only(["stat", "-f", "-c", "%T", path]).strip()


def set_quota(path: str, gb: int) -> None:
    if DEV:
        return
    if _fs_type(path) != "btrfs":
        raise HTTPException(400, "size limits need the shared folder to be on a Btrfs pool")
    mnt = _fs_mount(path)
    if subprocess.run(["btrfs", "qgroup", "show", mnt], capture_output=True).returncode != 0:
        if subprocess.run(["btrfs", "quota", "enable", "--simple", mnt], capture_output=True).returncode != 0:
            run(["btrfs", "quota", "enable", mnt])
    run(["btrfs", "qgroup", "limit", str(gb * 1000 ** 3) if gb else "none", path])


def quota_usage(path: str) -> dict | None:
    """{"used": bytes, "limit": bytes|None} from the folder's qgroup, or None without quotas."""
    if DEV or not os.path.isdir(path) or _fs_type(path) != "btrfs":
        return None
    rootid = read_only(["btrfs", "inspect-internal", "rootid", path]).strip()
    out = read_only(["btrfs", "qgroup", "show", "--raw", "-re", _fs_mount(path)])
    for line in out.splitlines():
        f = line.split()
        if f and f[0] == f"0/{rootid}" and len(f) >= 4:
            return {"used": int(f[1]) if f[1].isdigit() else 0, "limit": int(f[3]) if f[3].isdigit() else None}
    return None


class Quota(BaseModel):
    quota_gb: int


@router.put("/{name}/quota")
def put_quota(name: str, body: Quota, _=Depends(require_admin)):
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share:
        raise HTTPException(404, "no such share")
    if body.quota_gb < 0:
        raise HTTPException(400, "quota must be 0 (no limit) or more")
    set_quota(share.get("cipher") or share["path"], body.quota_gb)
    share["quota_gb"] = body.quota_gb
    write_configs(shares)
    return {"ok": True}


@router.get("/usage/all")
def usage_all(user=Depends(current_user)):
    from .files import access
    return {s["name"]: quota_usage(s.get("cipher") or s["path"]) for s in load()
            if not s.get("usb") and (user.get("admin") or access(user, s))}


# ---------- encrypted shared folders (gocryptfs) ----------
# The data lives encrypted in <volume>/@enc/<name> (a Btrfs subvolume: snapshots and replication
# only ever see ciphertext); while unlocked, the readable view is mounted at <volume>/<name>.

KEYDIR = os.path.join(STATE_DIR, "keys") if DEV else "/etc/cairnstone/keys"
_dev_unlocked: set[str] = set()


def unlocked(s: dict) -> bool:
    if not s.get("encrypted"):
        return True
    return s["name"] in _dev_unlocked if DEV else os.path.ismount(s["path"])


def _passfile(secret: str) -> str:
    import tempfile
    fd, p = tempfile.mkstemp(prefix="cyn-", dir="/run" if os.path.isdir("/run") and not DEV else None)
    with os.fdopen(fd, "w") as f:
        f.write(secret)
    os.chmod(p, 0o600)
    return p


def _keyfile(s: dict) -> str:
    return os.path.join(KEYDIR, f"{s['name']}.key")


def _forget_key(s: dict) -> None:
    if os.path.exists(_keyfile(s)):
        os.remove(_keyfile(s))


# Password -> key: scrypt with N = 2^17, r = 8, p = 1 (128 MiB of memory and ~0.3 s of CPU per attempt): what makes
# guessing passwords slow for someone holding the drives. gocryptfs's default is 2^16.
SCRYPT_LOGN = 17
MIN_PASSWORD = 12


def check_password(pw: str) -> None:
    if len(pw) < MIN_PASSWORD:
        raise HTTPException(400, f"the encryption password needs at least {MIN_PASSWORD} characters - several random words are easiest")


def init_store(cipher: str, password: str) -> str:
    """Create an empty encrypted store (a Btrfs subvolume when possible) without mounting it; returns the
    recovery (master) key."""
    import shutil
    import re as _re
    if not shutil.which("gocryptfs"):
        raise HTTPException(400, "encryption needs gocryptfs - update Cairnstone (Control Panel > Update)")
    os.makedirs(os.path.dirname(cipher), mode=0o700, exist_ok=True)
    _make_dir(cipher)
    run(["chmod", "700", cipher])
    pf = _passfile(password)
    try:
        run(["gocryptfs", "-init", "-q", "-scryptn", str(SCRYPT_LOGN), "-passfile", pf, cipher])
    finally:
        os.remove(pf)
    # gocryptfs only shows the master key on a terminal; gocryptfs-xray reads it with the password
    r = subprocess.run(["gocryptfs-xray", "-dumpmasterkey", os.path.join(cipher, "gocryptfs.conf")],
                       input=password + "\n", capture_output=True, text=True)
    hexkey = _re.sub(r"[^0-9a-f]", "", r.stdout.lower())
    return "-".join(hexkey[i:i + 8] for i in range(0, 64, 8)) if len(hexkey) == 64 else ""


def remember_key(s: dict, password: str) -> None:
    os.makedirs(KEYDIR, mode=0o700, exist_ok=True)
    fd = os.open(_keyfile(s), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(password)


def encrypt_init(rec: dict, password: str) -> str:
    """Create the encrypted store and unlock it; returns the recovery (master) key."""
    if DEV:
        os.makedirs(rec["path"], exist_ok=True)
        _dev_unlocked.add(rec["name"])
        return "a1b2c3d4-e5f60718-293a4b5c-6d7e8f90-a1b2c3d4-e5f60718-293a4b5c-6d7e8f90"
    m = init_store(rec["cipher"], password)
    os.makedirs(rec["path"], exist_ok=True)
    unlock(rec, password, remember=rec.get("auto_unlock", False))
    run(["chgrp", "users", rec["path"]])
    run(["chmod", "2775", rec["path"]])
    return m


def acls_enforced(s: dict) -> bool:
    """An unlocked encrypted folder: was it opened with its permissions (ACLs) enforced (-acl)? Folders unlocked
    before that came in keep plain owner/group/other checks until they're locked and unlocked once."""
    if DEV or not s.get("encrypted"):
        return True
    r = subprocess.run(["systemctl", "show", _mount_unit(s), "-p", "ExecStart", "--value"], capture_output=True, text=True)
    return " -acl " in f" {r.stdout} "


def _mount_unit(s: dict) -> str:
    import hashlib
    return "cyn-crypt-" + hashlib.sha256(s["path"].encode()).hexdigest()[:12]


def _guard_mountpoint(path: str) -> None:
    """The folder an encrypted share is mounted on is made immutable while nothing is mounted on it: if the
    encryption process ever stopped, nothing (Samba, an app) could write files there unencrypted."""
    if not os.path.ismount(path):
        subprocess.run(["chattr", "+i", path], capture_output=True)


def unlock(s: dict, secret: str, remember: bool = False) -> None:
    """Mount the readable view. secret = the password or the recovery key.
    gocryptfs runs in its own systemd unit (cyn-crypt-...), not in the web service: restarting the web
    (-acl: the folder's permissions (ACLs) are enforced, as in any other shared folder - without it gocryptfs keeps
    them but only checks the plain owner/group/other bits.)
    service (every update does) must not take the folder away."""
    if DEV:
        _dev_unlocked.add(s["name"])
        return
    if unlocked(s):
        return
    import re as _re
    import time as _time
    if not os.path.isdir(s["path"]):
        os.makedirs(s["path"], exist_ok=True)
    _guard_mountpoint(s["path"])
    if not secret.strip():
        raise HTTPException(400, "enter the password or the recovery key")
    keyhex = _re.sub(r"[\s-]", "", secret.strip().lower())
    is_key = bool(_re.fullmatch(r"[0-9a-f]{64}", keyhex))
    unit = _mount_unit(s)
    subprocess.run(["systemctl", "stop", unit], capture_output=True)
    subprocess.run(["systemctl", "reset-failed", unit], capture_output=True)
    sf = _passfile(keyhex if is_key else secret)      # (root-only file in /run, removed once mounted)
    try:
        if is_key:
            cmd = ["sh", "-c", 'exec gocryptfs -fg -q -allow_other -acl -masterkey=stdin "$1" "$2" < "$3"', "sh", s["cipher"], s["path"], sf]
        else:
            cmd = ["gocryptfs", "-fg", "-q", "-allow_other", "-acl", "-passfile", sf, s["cipher"], s["path"]]
        r = subprocess.run(["systemd-run", f"--unit={unit}", "--description", f"Cairnstone: encrypted shared folder {s['name']}",
                            "--property=Type=simple", "--property=LimitCORE=0", *cmd], capture_output=True, text=True)
        if r.returncode != 0:
            raise HTTPException(500, "could not unlock: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        for _ in range(240):         # (the key derivation is deliberately slow: seconds on small CPUs)
            if os.path.ismount(s["path"]):
                break
            out = subprocess.run(["systemctl", "show", unit, "-p", "ActiveState", "-p", "ExecMainStatus"],
                                 capture_output=True, text=True).stdout
            state = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
            if state.get("ActiveState") in ("failed", "inactive"):
                code = state.get("ExecMainStatus", "?")
                subprocess.run(["systemctl", "reset-failed", unit], capture_output=True)
                raise HTTPException(400, "wrong password or recovery key" if code == "12" else f"could not unlock (gocryptfs exit {code})")
            _time.sleep(0.25)
        else:
            subprocess.run(["systemctl", "stop", unit], capture_output=True)
            raise HTTPException(500, "could not unlock: the folder didn't appear in time")
    finally:
        try:
            os.remove(sf)
        except OSError:
            pass
    if remember and not is_key:
        remember_key(s, secret)


def holders(path: str, proc: str = "/proc") -> list[str]:
    """Names of the programs with a file, folder or working directory inside `path` ("smbd (1234)")."""
    path = path.rstrip("/")
    found = []
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        base = f"{proc}/{pid}"
        links = [f"{base}/cwd", f"{base}/root"]
        try:
            links += [f"{base}/fd/{fd}" for fd in os.listdir(f"{base}/fd")]
        except OSError:
            pass
        for link in links:
            try:
                t = os.readlink(link)
            except OSError:
                continue
            if t == path or t.startswith(path + "/"):
                try:
                    with open(f"{base}/comm") as f:
                        found.append(f"{f.read().strip()} ({pid})")
                except OSError:
                    found.append(pid)
                break
    return found


def _unmount(path: str) -> bool:
    return subprocess.run(["fusermount3", "-u", path], capture_output=True).returncode == 0


def lock(s: dict, force: bool = False) -> None:
    """Unmount the decrypted view. A computer connected over SMB keeps the folder open even with its
    window closed, so those connections are closed first. Anything else still using it: a 409 naming
    the programs - or with force, the folder is detached anyway and they lose access to it."""
    if DEV:
        _dev_unlocked.discard(s["name"])
        return
    if os.path.ismount(s["path"]) and not _unmount(s["path"]):
        subprocess.run(["smbcontrol", "smbd", "close-share", s["name"]], capture_output=True)
        import time as _time
        for _ in range(10):
            _time.sleep(0.5)
            if _unmount(s["path"]):
                break
        else:
            if not force:
                who = holders(s["path"])
                raise HTTPException(409, "the folder is in use" + (f" by: {', '.join(who[:6])}" if who else
                                    " (open files or a connected computer)") + " - close them and try again")
            # lazy detach: gone from view now; stopping gocryptfs below cuts off whatever still has it open
            subprocess.run(["fusermount3", "-uz", s["path"]], capture_output=True)
    subprocess.run(["systemctl", "stop", _mount_unit(s)], capture_output=True)
    _guard_mountpoint(s["path"])


class NewPassword(BaseModel):
    old: str
    new: str


@router.post("/{name}/password")
def change_password(name: str, body: NewPassword, _=Depends(require_admin)):
    """A new password for an encrypted folder (locked or not). The data isn't re-encrypted: the folder's key is
    stored again under the new password - with today's stronger key derivation. The recovery key stays valid."""
    s = next((x for x in load() if x["name"] == name and x.get("encrypted")), None)
    if not s:
        raise HTTPException(404, "no such encrypted shared folder")
    check_password(body.new)
    if DEV:
        return {"ok": True}
    pf = _passfile(body.old)
    try:
        r = subprocess.run(["gocryptfs", "-passwd", "-scryptn", str(SCRYPT_LOGN), "-passfile", pf, s["cipher"]],
                           input=body.new + "\n", capture_output=True, text=True, timeout=300)
    finally:
        os.remove(pf)
    if r.returncode != 0:
        raise HTTPException(400, "wrong current password" if r.returncode == 12 else
                            "could not change the password: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    if os.path.exists(_keyfile(s)):           # (unlocks at start-up: with the new password from now on)
        remember_key(s, body.new)
    return {"ok": True}


class Unlock(BaseModel):
    secret: str
    remember: bool = False


@router.post("/{name}/unlock")
def unlock_api(name: str, body: Unlock, _=Depends(require_admin)):
    shares = load()
    share = next((s for s in shares if s["name"] == name and s.get("encrypted")), None)
    if not share:
        raise HTTPException(404, "no such encrypted shared folder")
    unlock(share, body.secret, body.remember)
    share["auto_unlock"] = body.remember or share.get("auto_unlock", False)
    write_configs(shares)
    return {"ok": True}


@router.post("/{name}/lock")
def lock_api(name: str, forget_key: bool = True, force: bool = False, _=Depends(require_admin)):
    shares = load()
    share = next((s for s in shares if s["name"] == name and s.get("encrypted")), None)
    if not share:
        raise HTTPException(404, "no such encrypted shared folder")
    lock(share, force)
    if forget_key:
        _forget_key(share)
        share["auto_unlock"] = False
    write_configs(shares)
    return {"ok": True}


def unlock_at_boot() -> list[str]:
    """cairnstone-unlock.service: unlock encrypted folders whose key is stored on the NAS."""
    done = []
    shares = load()
    for s in shares:
        if s.get("encrypted") and s.get("auto_unlock") and os.path.exists(_keyfile(s)) and not unlocked(s):
            try:
                unlock(s, open(_keyfile(s)).read())
                done.append(s["name"])
            except HTTPException as e:
                print(f"{s['name']}: {e.detail}")
    if shares:
        write_configs(shares)
    return done


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["unlock-at-boot"]:
        print("unlocked:", ", ".join(unlock_at_boot()) or "none")


# ---------- user homes ("homes" shared folder, one private subvolume per user) ----------

def homes_share() -> dict | None:
    return next((s for s in load() if s.get("homes")), None)


def home_path(user: str) -> str | None:
    h = homes_share()
    if not h:
        return None
    path = os.path.join(h["path"], user)
    if os.path.islink(path) or os.path.islink(h["path"]):
        return None                                    # (a home is never a link - it could point anywhere)
    return path


def ensure_home(user: str) -> str | None:
    """Create the user's home folder if the home service is on (idempotent)."""
    h = homes_share()
    if not h:
        return None
    valid_name(user, "user")
    path = os.path.join(h["path"], user)
    if os.path.islink(path):
        raise HTTPException(409, f"{user}'s home folder is a link - refusing to use it")
    if not os.path.isdir(path):
        if DEV:
            os.makedirs(path, exist_ok=True)
        else:
            _make_dir(path)           # a subvolume of its own: per-user size limit possible
            run(["chown", f"{user}:users", path])
            run(["chmod", "700", path])
            run(["mkdir", "-p", os.path.join(path, ".snapshots")])   # now, while there's room (quota)
        gb = (h.get("user_quota") or {}).get(user, h.get("default_user_quota_gb", 0))
        if gb:
            set_quota(path, gb)
    return path


class HomesBody(BaseModel):
    enabled: bool
    pool_id: int | None = None
    default_user_quota_gb: int = 0


@router.get("/homes/status")
def homes_status(_=Depends(require_admin)):
    h = homes_share()
    if not h:
        return {"enabled": False}
    users = {}
    for u in sorted(os.listdir(h["path"])) if os.path.isdir(h["path"]) else []:
        if not u.startswith((".", "#", "@")):
            users[u] = {"quota_gb": (h.get("user_quota") or {}).get(u, h.get("default_user_quota_gb", 0)),
                        "usage": quota_usage(os.path.join(h["path"], u))}
    return {"enabled": True, "path": h["path"], "pool_id": h["pool_id"], "default_user_quota_gb": h.get("default_user_quota_gb", 0),
            "users": users}


@router.put("/homes")
def set_homes(body: HomesBody, _=Depends(require_admin)):
    shares = load()
    h = next((s for s in shares if s.get("homes")), None)
    if not body.enabled:
        if h:
            write_configs([s for s in shares if not s.get("homes")])   # folders are kept
        return {"ok": True}
    if h:
        h["default_user_quota_gb"] = max(0, body.default_user_quota_gb)
        write_configs(shares)
    else:
        if any(s["name"].lower() == "homes" for s in shares):
            raise HTTPException(409, "a shared folder called 'homes' already exists")
        pool = next((p for p in load_pools() if p["id"] == (body.pool_id or load_pools()[0]["id"] if load_pools() else None)), None)
        if not pool:
            raise HTTPException(400, "create a storage pool first")
        path = os.path.join(pool["mount"], "homes") if not DEV else os.path.join(STATE_DIR, "root", pool["mount"].lstrip("/"), "homes")
        if not os.path.isdir(path):
            if DEV:
                os.makedirs(path, exist_ok=True)
            else:
                _make_dir(path)
        run(["chown", "root:root", path])
        run(["chmod", "711", path])            # users can reach their own folder but not list the others
        shares.append({**Share(name="homes", pool_id=pool["id"], description="User home folders").model_dump(exclude={"password"}),
                       "path": path, "homes": True, "smb": True, "read_users": [], "write_users": ["@cairnstone-admin"],
                       "default_user_quota_gb": max(0, body.default_user_quota_gb), "user_quota": {}})
        write_configs(shares)
    import pwd
    users = [p.pw_name for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000] if not DEV else ["admin", "alice"]
    for u in users:
        ensure_home(u)
    return {"ok": True}


class UserQuota(BaseModel):
    quota_gb: int


@router.put("/homes/quota/{user}")
def set_user_quota(user: str, body: UserQuota, _=Depends(require_admin)):
    valid_name(user, "user")
    shares = load()
    h = next((s for s in shares if s.get("homes")), None)
    if not h:
        raise HTTPException(400, "turn on the user home service first")
    path = ensure_home(user)
    set_quota(path, max(0, body.quota_gb))
    h.setdefault("user_quota", {})[user] = max(0, body.quota_gb)
    write_configs(shares)
    return {"ok": True}


# ---------- permissions ----------

class Permissions(BaseModel):
    read_users: list[str] = []
    write_users: list[str] = []


def _acl_spec(entry: str, write: bool) -> str:
    kind, name = ("g", entry[1:]) if entry.startswith("@") else ("u", entry)
    return f"{kind}:{name}:{'rwX' if write else 'rX'}"


def apply_acls(path: str, old: dict, new: dict) -> None:
    """Give the listed users/groups matching POSIX ACLs (plus inherited defaults) on the folder,
    and take them away from entries that were removed. ACLs set by packages are left alone."""
    if DEV:
        return
    before = set(old.get("read_users", [])) | set(old.get("write_users", []))
    after = set(new["read_users"]) | set(new["write_users"])
    for e in before - after - {"@users", "@cairnstone-admin"}:
        kind, name = ("g", e[1:]) if e.startswith("@") else ("u", e)
        setfacl_tree(["-x", f"{kind}:{name},d:{kind}:{name}"], path)
    for e in after - {"@users"}:                       # @users: already the folder's group (2775)
        spec = _acl_spec(e, e in new["write_users"])
        r = subprocess.run(["setfacl", "-m", f"{spec},d:{spec}", path], capture_output=True, text=True)   # (the folder itself first: a bad name fails here)
        if r.returncode != 0:
            raise HTTPException(400, f"{e.lstrip('@')}: no such user or group on this NAS" if "Invalid argument" in r.stderr or "invalid" in r.stderr.lower()
                                else r.stderr.strip().splitlines()[-1])
        setfacl_tree(["-m", f"{spec},d:{spec}"], path)
    sync_group_perms(path, new)


def setfacl_tree(args: list[str], path: str) -> None:
    """setfacl on a shared folder and everything in it - except its snapshots (read-only) - without ever
    following a link: the folder is walked through open folders (os.fwalk) and setfacl only gets
    /proc/<pid>/fd/<n> paths of what was opened. (A list of path names would let a user who can write in the
    folder swap a folder for a link to e.g. /etc between the listing and setfacl - and get an ACL there.)"""
    pid = os.getpid()
    file_args = [a if a.startswith("-") else ",".join(e for e in a.split(",") if not e.startswith("d:")) for a in args]

    def apply(fds: list[int], dirs: bool) -> None:
        a = args if dirs else file_args
        if fds and all(x for x in a):
            subprocess.run(["setfacl", *a, *[f"/proc/{pid}/fd/{fd}" for fd in fds]], capture_output=True)

    root = os.path.realpath(path)
    for dirpath, dirnames, filenames, dfd in os.fwalk(root, follow_symlinks=False):
        if dirpath == root and ".snapshots" in dirnames:
            dirnames.remove(".snapshots")
        apply([dfd], True)
        batch: list[int] = []
        try:
            for n in filenames:
                try:
                    st = os.stat(n, dir_fd=dfd, follow_symlinks=False)
                    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                        continue                      # (links, devices, sockets: never)
                    batch.append(os.open(n, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd))
                except OSError:
                    continue
                if len(batch) >= 500:
                    apply(batch, False)
                    for fd in batch:
                        os.close(fd)
                    batch = []
            apply(batch, False)
        finally:
            for fd in batch:
                os.close(fd)


def _group_perm(lists: dict) -> str:
    """What the folder's own group ('users' = every NAS user) may do, from the permission lists."""
    if "@users" in lists.get("write_users", []):
        return "rwx"
    if "@users" in lists.get("read_users", []):
        return "r-x"
    return "---"


def sync_group_perms(path: str, lists: dict, force: bool = True) -> None:
    """Make the file system agree with the lists, so SFTP, rsync and NFS (which only see the file
    system) allow exactly what SMB and File Station allow. Without this, every folder stays 2775
    root:users and any NAS user could write to it over SFTP even when the list says otherwise."""
    if DEV or not os.path.isdir(path):
        return
    want = _group_perm(lists)
    if not force:
        acl = read_only(["getfacl", "-cp", path])
        cur = re.search(r"^group::(\S+)", acl, re.M)
        other = re.search(r"^other::(\S+)", acl, re.M)
        if cur and cur.group(1) == want and other and other.group(1) == "---":
            return
    spec = want.replace("x", "X")
    # "other" gets nothing: accounts outside the users group (www-data, package and service accounts, domain
    # users) must not read folders by the back door - those that need a folder get a named entry instead
    setfacl_tree(["-m", f"g::{spec},d:g::{spec},o::---,d:o::---"], path)


@router.put("/{name}/permissions")
def put_permissions(name: str, body: Permissions, _=Depends(require_admin)):
    for e in body.read_users + body.write_users:
        valid_principal(e)
    if not body.write_users and not body.read_users:
        raise HTTPException(400, "give at least one user or group access")
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share or share.get("homes"):
        raise HTTPException(404, "no such shared folder")
    if share.get("encrypted") and not unlocked(share):
        raise HTTPException(423, "unlock the folder first")
    new = {"read_users": [e for e in dict.fromkeys(body.read_users) if e not in body.write_users],
           "write_users": list(dict.fromkeys(body.write_users))}
    apply_acls(share["path"], share, new)
    share.update(new)
    write_configs(shares)
    return {"ok": True}


class Visibility(BaseModel):
    hidden: bool = False
    hide_unreadable: bool = False


@router.put("/{name}/visibility")
def put_visibility(name: str, body: Visibility, _=Depends(require_admin)):
    """Like DSM: hide the folder in "My Network Places", and sub-folders and files from users without permissions."""
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share or share.get("homes"):
        raise HTTPException(404, "no such shared folder")
    share["hidden"], share["hide_unreadable"] = body.hidden, body.hide_unreadable
    write_configs(shares)
    return {"ok": True}


class Audit(BaseModel):
    enabled: bool


@router.put("/{name}/audit")
def put_audit(name: str, body: Audit, _=Depends(require_admin)):
    """Log Center: record who opens, changes, renames and deletes files in this folder over SMB."""
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share:
        raise HTTPException(404, "no such shared folder")
    share["audit"] = body.enabled
    write_configs(shares)
    return {"ok": True}


class ShareSettings(BaseModel):
    description: str | None = None
    recycle_bin: bool | None = None
    smb: bool | None = None
    nfs: bool | None = None
    nfs_clients: str | None = None
    compress: bool | None = None          # Btrfs: compress new files (zstd)


def _btrfs_path(path: str) -> bool:
    return not DEV and subprocess.run(["stat", "-f", "-c", "%T", path], capture_output=True, text=True).stdout.strip() == "btrfs"


@router.put("/{name}/settings")
def put_settings(name: str, body: ShareSettings, _=Depends(require_admin)):
    """Control Panel > Shared Folders > Edit: General and Advanced settings in one go."""
    shares = load()
    share = next((s for s in shares if s["name"] == name), None)
    if not share or share.get("usb"):
        raise HTTPException(404, "no such shared folder")
    if body.description is not None:
        share["description"] = one_line(body.description)[:200]
    if body.recycle_bin is not None:
        share["recycle_bin"] = body.recycle_bin
    if body.smb is not None and not share.get("homes"):
        share["smb"] = body.smb
    if body.nfs is not None and not share.get("homes"):
        if body.nfs and share.get("encrypted"):
            raise HTTPException(400, "encrypted folders can't be shared over NFS")
        share["nfs"] = body.nfs
    if body.nfs_clients is not None:
        share["nfs_clients"] = valid_nfs_clients(body.nfs_clients)
    if body.compress is not None and body.compress != bool(share.get("compress")):
        target = share.get("cipher") if share.get("encrypted") else share["path"]
        if body.compress and share.get("encrypted"):
            raise HTTPException(400, "encrypted files don't compress - compression is off for encrypted folders")
        if not DEV:
            if not _btrfs_path(target):
                raise HTTPException(400, "compression needs a Btrfs volume")
            run(["btrfs", "property", "set", target, "compression", "zstd" if body.compress else "none"])
        share["compress"] = body.compress
    write_configs(shares)
    return {"ok": True}
