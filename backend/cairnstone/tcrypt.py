"""TrueCrypt / VeraCrypt: open an encrypted container file or drive and browse it as a shared folder.

Uses cryptsetup's own TrueCrypt/VeraCrypt support (`cryptsetup open --type tcrypt`) - no VeraCrypt program.
A container file goes through a loop device; a drive is used as it is. Read-only unless asked otherwise (then the
loop device, the decrypted device and the filesystem are all read-only, so nothing on the container can change).
Nothing here ever formats, partitions or repairs anything; a wrong password changes nothing.

Opened volume n: /dev/mapper/cyn-tc<n>, mounted at /volumeCrypt<n>, shared as "VeraCrypt<n>" (administrators only).
Closed by the Close button, when its drive is unplugged, and by a restart (the decrypted device doesn't survive one;
the share is dropped at startup).
"""
import json
import os
import re
import shutil
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import shares as shares_mod
from .auth import require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/tcrypt", tags=["tcrypt"])
STATE = os.path.join(STATE_DIR, "tcrypt.json")
ROOT = os.path.join(STATE_DIR, "root") if DEV else "/"
ADMINS = "@cairnstone-admin"
# partitions that are never a TrueCrypt/VeraCrypt volume even though they show no filesystem
NOT_DATA = {"21686148-6449-6e6f-744e-656564454649",     # BIOS boot
            "e3c9e316-0b5c-4db8-817d-f92df00215ae",     # Microsoft reserved
            "0x5", "0xf", "0x85"}                       # (MBR extended partitions)
IN_USE_FS = {"linux_raid_member", "LVM2_member", "crypto_LUKS", "zfs_member", "bcache", "swap", "btrfs", "ext4",
             "ext3", "ext2", "xfs", "vfat", "exfat", "ntfs", "iso9660", "udf", "squashfs"}


def _load() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"open": {}}


def _save(s: dict) -> None:
    write_json(STATE + ".tmp", s, indent=2)
    os.replace(STATE + ".tmp", STATE)


def _lsblk() -> list[dict]:
    out = subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,KNAME,PATH,SIZE,TYPE,TRAN,FSTYPE,PARTTYPE,MOUNTPOINT,MODEL,VENDOR,LABEL"],
                         capture_output=True, text=True).stdout
    return json.loads(out or '{"blockdevices":[]}')["blockdevices"]


def _holders(kname: str) -> list[str]:
    try:
        return os.listdir(f"/sys/class/block/{kname}/holders")
    except OSError:
        return []


def _busy(dev: dict, holders=_holders) -> bool:
    """Anything on this disk/partition in use: mounted, held (RAID, LVM, an opened volume) or a known filesystem."""
    return bool(dev.get("mountpoint")) or bool(holders(dev.get("kname") or dev["name"])) or \
        (dev.get("fstype") or "") in IN_USE_FS or any(_busy(c, holders) for c in dev.get("children") or [])


def candidates(disks: list[dict] | None = None, holders=_holders) -> list[dict]:
    """Drives and partitions that might hold a TrueCrypt/VeraCrypt volume: no filesystem anyone recognises (the
    volume looks like random data), not mounted, not used by anything. A disk with anything in use on it - a pool
    member, the system disk - is left out entirely."""
    out = []
    for d in (disks if disks is not None else _lsblk()):
        if d.get("type") != "disk" or (d.get("name") or "").startswith(("loop", "sr", "zram", "md", "dm-", "nbd", "ram")):
            continue
        if _busy(d, holders):
            continue
        model = " ".join(x for x in ((d.get("vendor") or "").strip(), (d.get("model") or "").strip()) if x)
        kids = d.get("children") or []
        items = [d] if not kids else [c for c in kids if c.get("type") == "part"]
        for p in items:
            if p.get("fstype") or (p.get("parttype") or "").lower() in NOT_DATA or int(p.get("size") or 0) < (1 << 20):
                continue
            out.append({"device": p["name"], "disk": d["name"], "size": int(p.get("size") or 0), "model": model,
                        "usb": d.get("tran") == "usb", "whole_disk": p is d})
    return out


class OpenBody(BaseModel):
    path: str | None = Field(None, max_length=4096)       # a container file, "<share>/<path>"
    device: str | None = Field(None, pattern=r"^[a-z][a-z0-9]{1,15}$")   # or a drive / partition (lsblk name)
    password: str = Field("", max_length=512)
    keyfiles: list[str] = Field(default_factory=list, max_length=8)       # File Station paths
    pim: int | None = Field(None, ge=1, le=2_147_468)
    hidden: bool = False
    system: bool = False                  # a Windows system drive encrypted with TrueCrypt/VeraCrypt
    writable: bool = False


def open_args(mapper: str, src: str, body: OpenBody, keyfiles: list[str]) -> list[str]:
    """The cryptsetup command (pure; unit tested). The password goes in on stdin, never on the command line."""
    cmd = ["cryptsetup", "open", "--type", "tcrypt", "--veracrypt"]
    if body.pim:
        cmd.append(f"--veracrypt-pim={body.pim}")
    if body.hidden:
        cmd.append("--tcrypt-hidden")
    if body.system:
        cmd.append("--tcrypt-system")
    if not body.writable:
        cmd.append("--readonly")
    for k in keyfiles:
        cmd.append(f"--key-file={k}")                  # (TrueCrypt/VeraCrypt keyfiles, used together with the password)
    return cmd + [src, mapper]


def mount_args(fstype: str, dev: str, mp: str, writable: bool) -> list[str]:
    """How to mount what's inside (pure; unit tested): Windows filesystems readable by the users group; read-only
    really read-only (ext: no journal replay either)."""
    if fstype in ("vfat", "exfat", "ntfs", "ntfs3"):
        ft = "ntfs3" if fstype.startswith("ntfs") else fstype
        opts = "noatime,nosuid,nodev,noexec,uid=0,gid=100,fmask=0007,dmask=0007,iocharset=utf8"
    elif fstype in ("ext4", "ext3", "ext2", "btrfs", "xfs"):
        ft, opts = fstype, "noatime,nosuid,nodev,noexec" + ("" if writable else (",noload" if fstype.startswith("ext") else
                                                                                   ",norecovery" if fstype == "xfs" else ""))
    elif fstype == "hfsplus":
        ft, opts, writable = "hfsplus", "nosuid,nodev,noexec", False
    else:
        raise ValueError(fstype)
    return ["mount", "-t", ft, "-o", ("rw," if writable else "ro,") + opts, dev, mp]


def _number(state: dict) -> int:
    used = {int(k) for k in state["open"]}
    return next(n for n in range(1, 100) if n not in used)


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _need_cryptsetup() -> None:
    if not shutil.which("cryptsetup"):
        r = _run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "cryptsetup-bin"], timeout=600)
        if r.returncode != 0 or not shutil.which("cryptsetup"):
            raise HTTPException(500, "couldn't install cryptsetup (it's needed to open TrueCrypt/VeraCrypt volumes)")


def _publish(n: int, mp: str, writable: bool, label: str) -> str:
    name = f"VeraCrypt{n}"
    shares = [s for s in shares_mod.load() if s["name"] != name]
    shares.append({"name": name, "pool_id": 0, "path": mp, "smb": True, "nfs": False, "nfs_clients": "",
                   "recycle_bin": False, "read_users": [] if writable else [ADMINS], "write_users": [ADMINS] if writable else [],
                   "usb": True, "tcrypt": True, "description": f"Opened: {label}"[:200]})
    shares_mod.write_configs(shares)
    return name


@router.get("")
def list_open(_=Depends(require_admin)):
    prune()
    st = _load()
    return {"open": [{"n": int(k), **{x: v[x] for x in ("share", "label", "writable", "source", "kind")}} for k, v in sorted(st["open"].items())],
            "drives": [] if DEV else candidates(), "cryptsetup": bool(shutil.which("cryptsetup")) or DEV}


@router.post("/open")
def open_volume(body: OpenBody, user=Depends(require_admin)):
    from . import files
    if bool(body.path) == bool(body.device):
        raise HTTPException(400, "pick a container file or a drive")
    if not body.password and not body.keyfiles:
        raise HTTPException(400, "enter the password (or pick its keyfiles)")
    keyfiles = []
    for k in body.keyfiles:
        _s, kf = files.resolve(user, k)
        if os.path.islink(kf) or not os.path.isfile(kf):
            raise HTTPException(400, f"{k} isn't a file")
        keyfiles.append(kf)
    if body.path:
        _s, src = files.resolve(user, body.path, write=body.writable)
        if os.path.islink(src) or not os.path.isfile(src):
            raise HTTPException(400, "that isn't a container file")
        if os.path.getsize(src) < 256 * 1024:
            raise HTTPException(400, "that file is too small to be a TrueCrypt/VeraCrypt container")
        label, kind = body.path.strip("/").split("/")[-1], "file"
    else:
        c = next((x for x in ([] if DEV else candidates()) if x["device"] == body.device), None)
        if not c:
            raise HTTPException(400, "that drive is in use or isn't there - only drives nothing else is using can be opened")
        src, label, kind = f"/dev/{body.device}", f"{c['model'] or 'drive'} ({body.device})", "drive"
    st = _load()
    if any(v["source"] == (body.path or body.device) for v in st["open"].values()):
        raise HTTPException(409, "that one is already open")
    n = _number(st)
    mapper, mp = f"cyn-tc{n}", os.path.join(ROOT, f"volumeCrypt{n}")
    if DEV:
        os.makedirs(mp, exist_ok=True)
        st["open"][str(n)] = {"share": _publish(n, mp, body.writable, label), "label": label, "writable": body.writable,
                              "source": body.path or body.device, "kind": kind, "mapper": mapper, "loop": "", "mp": mp}
        _save(st)
        return {"ok": True, "share": st["open"][str(n)]["share"]}
    _need_cryptsetup()
    loop = ""
    try:
        if kind == "file":
            r = _run(["losetup", "--find", "--show", *([] if body.writable else ["--read-only"]), src])
            if r.returncode != 0:
                raise HTTPException(500, "couldn't attach the container: " + r.stderr.strip()[-200:])
            loop = src = r.stdout.strip()
        # (VeraCrypt tries every hash: on a small processor this takes a while)
        r = _run(open_args(mapper, src, body, keyfiles), input=body.password + "\n", timeout=600)
        if r.returncode != 0:
            raise HTTPException(400, "wrong password, keyfile or settings (PIM, hidden volume)" if r.returncode in (1, 2)
                                else "couldn't open it: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        dev = f"/dev/mapper/{mapper}"
        fstype = _run(["blkid", "-o", "value", "-s", "TYPE", dev]).stdout.strip()
        try:
            margs = mount_args(fstype, dev, mp, body.writable)
        except ValueError:
            _run(["cryptsetup", "close", mapper])
            raise HTTPException(400, f"it opened, but what's inside ({fstype or 'nothing recognisable'}) can't be shown - "
                                     "FAT, exFAT, NTFS, ext4, btrfs, XFS and HFS+ can")
        os.makedirs(mp, exist_ok=True)
        r = _run(margs)
        if r.returncode != 0 and fstype.startswith("ntfs"):        # (NTFS not closed cleanly: the FUSE driver copes)
            r = _run(["mount", "-t", "ntfs-3g", "-o", ("rw" if body.writable else "ro") + ",uid=0,gid=100,umask=0007", dev, mp])
        if r.returncode != 0:
            _run(["cryptsetup", "close", mapper])
            raise HTTPException(500, "it opened, but couldn't be mounted: " + r.stderr.strip()[-200:])
    except BaseException:
        if loop:
            _run(["losetup", "-d", loop])
        raise
    st["open"][str(n)] = {"share": _publish(n, mp, body.writable, label), "label": label, "writable": body.writable,
                          "source": body.path or body.device, "kind": kind, "mapper": mapper, "loop": loop, "mp": mp}
    _save(st)
    return {"ok": True, "share": st["open"][str(n)]["share"]}


def _close(n: str, v: dict, force: bool = False) -> None:
    shares_mod.write_configs([s for s in shares_mod.load() if s["name"] != v["share"]])
    if DEV:
        return
    _run(["sync"])
    if os.path.ismount(v["mp"]):
        r = _run(["umount", *(["-l"] if force else []), v["mp"]])
        if r.returncode != 0:
            raise HTTPException(409, "it's in use - close the files open on it (or stop the app using it), then try again")
    _run(["cryptsetup", "close", v["mapper"]])
    if v.get("loop"):
        _run(["losetup", "-d", v["loop"]])
    try:
        os.rmdir(v["mp"])
    except OSError:
        pass


@router.post("/{n}/close")
def close_volume(n: int, _=Depends(require_admin)):
    st = _load()
    v = st["open"].get(str(n))
    if not v:
        raise HTTPException(404, "nothing open with that number")
    try:
        _close(str(n), v)
    except HTTPException:
        _publish(n, v["mp"], v["writable"], v["label"])
        raise
    del st["open"][str(n)]
    _save(st)
    return {"ok": True}


def prune() -> None:
    """Drop volumes that are gone: after a restart (the decrypted device is gone) or when their drive was pulled -
    then unmount (lazily: the drive isn't there to flush to), close and drop the share."""
    if DEV:
        return
    st = _load()
    changed = False
    for n, v in list(st["open"].items()):
        alive = os.path.exists(f"/dev/mapper/{v['mapper']}") and (v["kind"] != "drive" or os.path.exists(f"/dev/{v['source']}"))
        if not alive:
            try:
                _close(n, v, force=True)
            except HTTPException:
                pass
            del st["open"][n]
            changed = True
    if changed:
        _save(st)
    # (shares left from before a restart, the state file aside)
    live = {v["share"] for v in st["open"].values()}
    stale = [s for s in shares_mod.load() if s.get("tcrypt") and s["name"] not in live]
    if stale:
        names = {s["name"] for s in stale}
        shares_mod.write_configs([s for s in shares_mod.load() if s["name"] not in names])


def looks_like(name: str) -> bool:
    """A file File Station offers to open as a container: the usual extensions, or no extension at all (TrueCrypt
    containers are often just "secret" or "data")."""
    return bool(re.search(r"\.(tc|hc|vc|tcrypt|veracrypt)$", name, re.I)) or "." not in name.lstrip(".")
