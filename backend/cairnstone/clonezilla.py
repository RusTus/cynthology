"""Clonezilla images: browse their files, or turn them into a virtual machine (Disk Images app).

A Clonezilla "device-image" is a folder: `disk` and `parts` name the disks and partitions, `<disk>-pt.sf` is the
partition table (sfdisk), `<disk>-mbr` the boot code, and each partition is a partclone image, compressed and
split: `sda2.ntfs-ptcl-img.zst.aa`, `.ab`, ...

The NAS rebuilds one disk as a sparse raw file (<volume>/.cynthology-work/clonezilla/<id>.img - only the used
blocks take space; on Btrfs the copy into a VM is then cheap): partition table and boot code first, then each
partition restored by partclone. That file is
  - attached read-only and its file systems mounted read-only, to browse and download from (vmbrowse: user-space
    ntfs-3g / fuse2fs, no links followed), or
  - converted into a new VM's disk (Virtual Machine Manager).

The image's contents are untrusted: the decompressor and partclone run as an unprivileged account with memory and
CPU limits; partclone may write only to the one partition device lent to it for the time of the restore.
Encrypted Clonezilla images (ecryptfs) aren't supported (yet), nor partimage/ntfsclone images from Clonezilla
versions before 2008.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_atomic

router = APIRouter(prefix="/api/clonezilla", tags=["clonezilla"])
STATE = os.path.join(STATE_DIR, "clonezilla.json")
PART_RE = re.compile(r"^([a-z][a-z0-9]*?)\.([a-z0-9+]+)-ptcl-img\.(gz|zst|xz|bz2|lz4|lzo|lzma|uncomp)(?:\.([a-z]{2,4}))?$")
DECOMP = {"gz": ["gzip", "-dc"], "zst": ["zstd", "-dc"], "xz": ["xz", "-dc"], "lzma": ["xz", "-dc"], "bz2": ["bzip2", "-dc"],
          "lz4": ["lz4", "-dc"], "lzo": ["lzop", "-dc"], "uncomp": ["cat"]}
SKIP_DIRS = {"#recycle", "@eaDir", ".snapshots", "#snapshot", ".cynthology-work"}
JOBS: dict[str, dict] = {}
_lock = threading.Lock()


# ---------- reading an image folder (pure; unit tested) ----------

def parse_image(files: list[str], disk_txt: str, parts_txt: str) -> dict:
    """{disks: {sda: {parts: [{name, num, fs, comp, chunks}]}}, encrypted, problem} from a folder's file names."""
    disks = disk_txt.split()
    out = {"disks": {d: {"parts": []} for d in disks}, "encrypted": "ecryptfs.info" in files, "problem": ""}
    groups: dict[str, dict] = {}
    for f in files:
        m = PART_RE.match(f)
        if not m:
            continue
        name, fs, comp, suffix = m.groups()
        g = groups.setdefault(name, {"name": name, "fs": fs, "comp": comp, "chunks": []})
        g["chunks"].append(f)
    wanted = parts_txt.split() or sorted(groups)
    for name in wanted:
        g = groups.get(name)
        disk = next((d for d in sorted(disks, key=len, reverse=True) if name.startswith(d)), None)
        if not disk:
            continue
        num = re.search(r"(\d+)$", name[len(disk):])
        if not g:
            if not any(f.startswith(name + ".") for f in files) and not any(f.startswith(f"swappt-{name}") for f in files):
                out["problem"] = out["problem"] or f"{name}: no image of this partition in the folder"
            continue
        g["chunks"].sort()
        out["disks"][disk]["parts"].append({**g, "num": int(num.group(1)) if num else 0})
    if not disks:
        out["problem"] = "the folder has no 'disk' file - it isn't a Clonezilla disk image (a partition-only image?)"
    return out


def disk_size(parted_txt: str, sf_txt: str) -> int:
    """Bytes of the original disk: from '<disk>-pt.parted' (Disk /dev/sda: 976773168s), else from the sfdisk dump
    (GPT last-lba, or the end of the last partition) (pure; unit tested)."""
    m = re.search(r"^Disk /dev/\S+:\s*(\d+)s\s*$", parted_txt, re.M)
    sec = 512
    ms = re.search(r"Sector size \(logical/physical\):\s*(\d+)B", parted_txt)
    if ms:
        sec = int(ms.group(1))
    if m:
        return int(m.group(1)) * sec
    ss = re.search(r"^sector-size:\s*(\d+)", sf_txt, re.M)
    sec = int(ss.group(1)) if ss else 512
    last = re.search(r"^last-lba:\s*(\d+)", sf_txt, re.M)
    if last:
        return (int(last.group(1)) + 34) * sec
    end = 0
    for start, size in re.findall(r"start=\s*(\d+),\s*size=\s*(\d+)", sf_txt):
        end = max(end, int(start) + int(size))
    if not end:
        raise ValueError("no partition table")
    return (end + 2048) * sec


def sf_partitions(sf_txt: str) -> dict[int, tuple[int, int]]:
    """{partition number: (start byte, size bytes)} from an sfdisk dump (pure; unit tested)."""
    ss = re.search(r"^sector-size:\s*(\d+)", sf_txt, re.M)
    sec = int(ss.group(1)) if ss else 512
    out = {}
    for num, start, size in re.findall(r"^\S*?(\d+)\s*:\s*start=\s*(\d+),\s*size=\s*(\d+)", sf_txt, re.M):
        out[int(num)] = (int(start) * sec, int(size) * sec)
    return out


def uefi_disk(sf_txt: str) -> bool:
    return bool(re.search(r"^label:\s*gpt", sf_txt, re.M))


# ---------- finding images ----------

def _shares() -> list[dict]:
    from . import shares
    return [s for s in shares.load() if not s.get("usb") and os.path.isdir(s.get("path", "")) and
            not (s.get("encrypted") and not shares.unlocked(s))]


def _is_image(d: str, names: list[str]) -> bool:
    return "disk" in names and ("clonezilla-img" in names or any(PART_RE.match(n) for n in names))


def find_images(max_depth: int = 4) -> list[dict]:
    out = []
    for s in _shares():
        root = s["path"]
        stack = [(root, 0)]
        while stack and len(out) < 500:
            d, depth = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            names = [e.name for e in entries]
            if _is_image(d, names):
                out.append({"share": s["name"], "rel": os.path.relpath(d, root), "path": d})
                continue
            if depth < max_depth:
                for e in entries:
                    if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS and not e.name.startswith("."):
                        stack.append((e.path, depth + 1))
    return out


def _read(path: str, limit: int = 1 << 20) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return ""
    try:
        return os.read(fd, limit).decode("utf-8", "replace")
    finally:
        os.close(fd)


def describe(img: dict) -> dict:
    d = img["path"]
    files = sorted(os.listdir(d))
    info = parse_image(files, _read(os.path.join(d, "disk")), _read(os.path.join(d, "parts")))
    sizes = {f: os.path.getsize(os.path.join(d, f)) for f in files if PART_RE.match(f)}
    disks = []
    for name, x in info["disks"].items():
        sf = _read(os.path.join(d, f"{name}-pt.sf"))
        try:
            size = disk_size(_read(os.path.join(d, f"{name}-pt.parted")), sf)
        except ValueError:
            size = 0
        key = _key(img, name)
        built = _state().get(key, {})
        disks.append({"name": name, "size": size, "uefi": uefi_disk(sf), "key": key,
                      "parts": [{"name": p["name"], "fs": p["fs"], "comp": p["comp"], "stored": sum(sizes.get(c, 0) for c in p["chunks"])}
                                for p in x["parts"]],
                      "prepared": bool(built.get("image")) and os.path.exists(built.get("image", "")),
                      "prepared_size": _used(built.get("image", "")), "job": JOBS.get(key)})
    when = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(d))
    return {"share": img["share"], "rel": img["rel"], "name": os.path.basename(d), "date": when.group(1) if when else "",
            "encrypted": info["encrypted"], "problem": info["problem"], "disks": disks,
            "info": _read(os.path.join(d, "Info-img-id.txt"), 2000) or _read(os.path.join(d, "clonezilla-img"), 2000)}


def _used(path: str) -> int:
    try:
        return os.stat(path).st_blocks * 512
    except OSError:
        return 0


def _key(img: dict, disk: str) -> str:
    return hashlib.sha256(f"{img['share']}/{img['rel']}#{disk}".encode()).hexdigest()[:14]


def _state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    write_atomic(STATE, json.dumps(st))


def _find(share: str, rel: str) -> dict:
    img = next((x for x in find_images() if x["share"] == share and x["rel"] == rel), None)
    if not img:
        raise HTTPException(404, "that Clonezilla image wasn't found any more")
    return img


# ---------- rebuilding a disk ----------

def _work_dir(img_path: str) -> str:
    from .storage import load_pools
    pool = next((p for p in load_pools() if img_path.startswith(p["mount"] + "/")), None)
    if not pool:
        raise HTTPException(400, "the image isn't on a storage pool")
    d = os.path.join(pool["mount"], ".cynthology-work", "clonezilla")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(os.path.dirname(d), 0o700)
    return d


def _jail() -> list[str]:
    import pwd
    nobody = pwd.getpwnam("nobody")
    return ["setpriv", f"--reuid={nobody.pw_uid}", f"--regid={nobody.pw_gid}", "--clear-groups", "--no-new-privs",
            "--", "prlimit", "--as=4294967296", "--", "nice", "-n", "10"]


def _restore_part(folder: str, part: dict, dev: str, log) -> None:
    """chunks (opened by root, no links followed) -> decompressor (nobody) -> partclone (nobody) -> dev."""
    import pwd
    nobody = pwd.getpwnam("nobody")
    os.chown(dev, nobody.pw_uid, 0)
    try:
        dec = subprocess.Popen(_jail() + DECOMP[part["comp"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        pc = subprocess.Popen(_jail() + ["partclone.restore", "-q", "-L", "/dev/null", "-s", "-", "-o", dev],
                              stdin=dec.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        dec.stdout.close()
        try:
            for c in part["chunks"]:
                fd = os.open(os.path.join(folder, c), os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as f:
                    while True:
                        b = f.read(4 << 20)
                        if not b:
                            break
                        dec.stdin.write(b)
            dec.stdin.close()
        except BrokenPipeError:
            pass
        perr = pc.communicate(timeout=48 * 3600)[1].decode("utf-8", "replace")
        derr = dec.stderr.read().decode("utf-8", "replace")
        dec.wait()
        if pc.returncode != 0:
            raise RuntimeError(f"partclone couldn't restore {part['name']}: {(perr or derr).strip()[-300:]}")
    finally:
        os.chown(dev, 0, 6)       # (back to root:disk)


def build(img: dict, disk: str, key: str) -> str:
    """Rebuild one disk of the image as a sparse raw file. -> its path."""
    folder = img["path"]
    files = sorted(os.listdir(folder))
    info = parse_image(files, _read(os.path.join(folder, "disk")), _read(os.path.join(folder, "parts")))
    if info["encrypted"]:
        raise RuntimeError("this image is encrypted - not supported yet")
    if disk not in info["disks"]:
        raise RuntimeError("no such disk in the image")
    parts = info["disks"][disk]["parts"]
    sf = _read(os.path.join(folder, f"{disk}-pt.sf"))
    size = disk_size(_read(os.path.join(folder, f"{disk}-pt.parted")), sf)
    out = os.path.join(_work_dir(folder), f"{key}.img")
    tmp = out + ".building"
    log = JOBS[key]
    loop = ""
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.ftruncate(fd, size)
        os.close(fd)
        run(["chattr", "+C", tmp], check=False)
        log["step"] = "partition table"
        if sf.strip():
            r = subprocess.run(["sfdisk", "--no-reread", "--no-tell-kernel", "-q", tmp], input=sf, capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("sfdisk: " + r.stderr.strip()[-200:])
        mbr = os.path.join(folder, f"{disk}-mbr")
        if os.path.isfile(mbr) and not os.path.islink(mbr) and not uefi_disk(sf):
            with open(mbr, "rb") as src, open(tmp, "r+b") as dst:
                dst.write(src.read(446))                       # (boot code only: the table stays sfdisk's)
        hidden = os.path.join(folder, f"{disk}-hidden-data-after-mbr")
        if os.path.isfile(hidden) and not os.path.islink(hidden) and not uefi_disk(sf):
            with open(hidden, "rb") as src, open(tmp, "r+b") as dst:
                dst.seek(512)
                dst.write(src.read(2047 * 512))
        from .vmbrowse import _udev_rule
        _udev_rule()
        table = sf_partitions(sf)
        for i, p in enumerate(parts, 1):
            log["step"] = f"{p['name']} ({p['fs']}) - {i} of {len(parts)}"
            if p["num"] not in table:
                raise RuntimeError(f"partition {p['num']} isn't in the partition table")
            off, length = table[p["num"]]
            # (each partition on a loop device of its own, at its place in the file: no partition scanning needed)
            loop = subprocess.run(["losetup", "--find", "--show", "--offset", str(off), "--sizelimit", str(length), tmp],
                                  capture_output=True, text=True, check=True).stdout.strip()
            try:
                _restore_part(folder, p, loop, log)
            finally:
                subprocess.run(["losetup", "-d", loop], capture_output=True)
                loop = ""
        os.replace(tmp, out)
        return out
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    finally:
        if loop:
            subprocess.run(["losetup", "-d", loop], capture_output=True)


def _ensure_tools() -> None:
    if DEV:
        return
    missing = [p for p, b in (("partclone", "partclone.restore"), ("zstd", "zstd"), ("lz4", "lz4"), ("lzop", "lzop"))
               if not shutil.which(b)]
    if missing:
        run(["apt-get", "install", "-y", "-q", "--no-install-recommends", *missing])


def start_build(img: dict, disk: str, then=None) -> str:
    key = _key(img, disk)
    with _lock:
        if JOBS.get(key, {}).get("state") == "running":
            return key
        JOBS[key] = {"state": "running", "step": "starting", "started": int(time.time())}

    def go():
        try:
            _ensure_tools()
            path = build(img, disk, key)
            st = _state()
            st[key] = {"image": path, "share": img["share"], "rel": img["rel"], "disk": disk, "built": int(time.time())}
            _save_state(st)
            if then:
                JOBS[key]["step"] = "creating the virtual machine"
                then(path)
            JOBS[key].update(state="done", step="ready", finished=int(time.time()))
        except Exception as e:  # noqa: BLE001
            JOBS[key].update(state="failed", step=str(getattr(e, "detail", e))[:400], finished=int(time.time()))
    threading.Thread(target=go, daemon=True).start()
    return key


# ---------- API ----------

@router.get("")
def list_images(_=Depends(require_admin)):
    out = []
    for img in find_images():
        try:
            out.append(describe(img))
        except OSError as e:
            out.append({"share": img["share"], "rel": img["rel"], "name": os.path.basename(img["path"]), "problem": str(e), "disks": []})
    from . import vmbrowse
    st = vmbrowse.state()
    return {"images": out, "open": _public(st)}


def _public(st: dict | None) -> dict | None:
    if not st or st.get("kind") != "clonezilla":
        return None
    return {"name": st.get("name"), "disk": st.get("disk"), "key": st.get("key"),
            "parts": [{k: p.get(k) for k in ("name", "fs", "label", "size", "error")} | {"open": bool(p.get("mount"))} for p in st.get("parts", [])]}


class Pick(BaseModel):
    share: str = Field(max_length=200)
    rel: str = Field(max_length=2000)
    disk: str = Field(max_length=40)


@router.post("/prepare")
def prepare(b: Pick, _=Depends(require_admin)):
    img = _find(b.share, b.rel)
    return {"key": start_build(img, b.disk)}


@router.post("/open")
def open_files(b: Pick, _=Depends(require_admin)):
    import secrets
    from . import vmbrowse
    img = _find(b.share, b.rel)
    key = _key(img, b.disk)
    built = _state().get(key, {})
    if not built.get("image") or not os.path.exists(built["image"]):
        raise HTTPException(409, "prepare the disk first")
    st = vmbrowse.open_image(built["image"], secrets.token_hex(6),
                             {"kind": "clonezilla", "name": os.path.basename(img["path"]), "disk": b.disk, "key": key})
    return _public(st)


@router.post("/close")
def close_files(_=Depends(require_admin)):
    from . import vmbrowse
    st = vmbrowse.state()
    if st and st.get("kind") == "clonezilla":
        vmbrowse.close()
    return {"ok": True}


@router.get("/browse/list")
def browse_list(part: str, path: str = "", offset: int = 0, _=Depends(require_admin)):
    from . import vmbrowse
    st = vmbrowse.state()
    if not st or st.get("kind") != "clonezilla":
        raise HTTPException(404, "no Clonezilla disk is open")
    return vmbrowse.listing(part, path, offset)


class Get(BaseModel):
    part: str = Field(max_length=10)
    paths: list[str] = Field(min_length=1, max_length=1000)


_TICKETS: dict[str, tuple[float, str, list[str]]] = {}


@router.post("/browse/download")
def browse_ticket(b: Get, _=Depends(require_admin)):
    import secrets
    from . import vmbrowse
    st = vmbrowse.state()
    if not st or st.get("kind") != "clonezilla":
        raise HTTPException(404, "no Clonezilla disk is open")
    for p in b.paths:
        vmbrowse.target(b.part, p)
    now = time.time()
    for k in [k for k, v in _TICKETS.items() if v[0] < now]:
        del _TICKETS[k]
    t = secrets.token_urlsafe(24)
    _TICKETS[t] = (now + 60, b.part, b.paths)
    return {"url": f"/api/clonezilla/browse/file?ticket={t}"}


@router.get("/browse/file")
def browse_file(ticket: str):
    from .vmware import _BTICKETS, browse_file as vmw_file
    exp, part, paths = _TICKETS.pop(ticket, (0, "", []))
    if exp < time.time():
        raise HTTPException(403, "download link expired - try again")
    import secrets
    t = secrets.token_urlsafe(24)
    _BTICKETS[t] = (exp, part, paths)          # (the same streaming as VMware Backup's single-file restore)
    return vmw_file(t)


class MakeVM(Pick):
    name: str = Field(min_length=1, max_length=40)
    os: str = "windows"
    cpus: int = Field(2, ge=1, le=64)
    memory_mb: int = Field(4096, ge=256, le=1024 * 1024)
    location: str = ""
    network: str = "lan"


@router.post("/vm")
def make_vm(b: MakeVM, user=Depends(require_admin)):
    """Rebuild the disk (if not done yet) and create a VM from it."""
    from . import vmm
    img = _find(b.share, b.rel)
    if b.name in vmm.list_vms():
        raise HTTPException(409, "a VM with this name exists")
    sf = _read(os.path.join(img["path"], f"{b.disk}-pt.sf"))
    size = disk_size(_read(os.path.join(img["path"], f"{b.disk}-pt.parted")), sf)
    body = vmm.Create(name=b.name, os=b.os, cpus=b.cpus, memory_mb=b.memory_mb, disk_gb=max(1, -(-size // (1 << 30))),
                      uefi=uefi_disk(sf), network=b.network, location=b.location, start=False)

    def create(path: str):
        vmm.create_vm(body, user, from_raw=path)
        vmm.vm_log(b.name, f"created from Clonezilla image {os.path.basename(img['path'])} ({b.disk})", user)
    key = _key(img, b.disk)
    built = _state().get(key, {})
    if built.get("image") and os.path.exists(built["image"]):
        with _lock:
            JOBS[key] = {"state": "running", "step": "creating the virtual machine", "started": int(time.time())}

        def go():
            try:
                create(built["image"])
                JOBS[key].update(state="done", step="ready", finished=int(time.time()))
            except Exception as e:  # noqa: BLE001
                JOBS[key].update(state="failed", step=str(getattr(e, "detail", e))[:400], finished=int(time.time()))
        threading.Thread(target=go, daemon=True).start()
    else:
        start_build(img, b.disk, then=create)
    return {"key": key}


@router.delete("/prepared/{key}")
def remove_prepared(key: str, _=Depends(require_admin)):
    if not re.fullmatch(r"[0-9a-f]{14}", key):
        raise HTTPException(400, "bad key")
    from . import vmbrowse
    st = vmbrowse.state()
    if st and st.get("key") == key:
        vmbrowse.close()
    s = _state()
    rec = s.pop(key, None)
    if rec and rec.get("image", "").endswith(f"/.cynthology-work/clonezilla/{key}.img"):
        try:
            os.remove(rec["image"])
        except OSError:
            pass
    _save_state(s)
    return {"ok": True}


@router.get("/jobs")
def jobs(_=Depends(require_admin)):
    return JOBS
