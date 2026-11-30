"""Single files out of a VMware backup: a backed-up disk is put together as an image file, attached read-only and
its file systems are mounted read-only, to browse and download from (VMware Backup > Versions > Browse files).

- The image is assembled from the backup's pieces with reflinks where the file system allows it (btrfs: instant,
  takes no space), else by copying; empty pieces stay holes.
- The loop device is read-only. ext2/3/4 is read with fuse2fs and NTFS with ntfs-3g (both in user space: a damaged
  or hostile file system in a guest's disk doesn't reach the kernel's file system code); XFS, FAT and btrfs are
  mounted by the kernel read-only without replaying their journals. LVM inside the guest: only its volume groups,
  activated from the image alone (never one with the name of a volume group the NAS has).
- One disk is open at a time; it's closed when you're done or after 30 minutes without use.
- Everything is read through folders opened without following links (safepath): a link inside the guest's file
  system can't lead to the NAS's own files.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import time

from fastapi import HTTPException

from . import safepath
from .util import DEV, STATE_DIR

DIR = os.path.join(STATE_DIR, "vmware")
STATE = os.path.join(DIR, "browse.json")
MNT = "/run/cynthology/vmbrowse"
IDLE = 30 * 60
KERNEL_FS = {"xfs": "ro,norecovery,nouuid,nodev,nosuid,noexec", "vfat": "ro,nodev,nosuid,noexec",
             "btrfs": "ro,rescue=nologreplay,nodev,nosuid,noexec", "ext4": "ro,noload,nodev,nosuid,noexec",
             "ext3": "ro,noload,nodev,nosuid,noexec", "ext2": "ro,nodev,nosuid,noexec"}


def _sh(cmd: list[str], check: bool = True, timeout: int = 120) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"{os.path.basename(cmd[0])}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def state() -> dict | None:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(st: dict | None) -> None:
    if st is None:
        try:
            os.remove(STATE)
        except FileNotFoundError:
            pass
        return
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(STATE + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(STATE + ".tmp", STATE)


# ---------- the image ----------

def assemble(repo, chunks: list[str], size: int, rel: str) -> str:
    """Write the disk image to <repo>/<rel> from its pieces (reflinked when possible). -> its full path."""
    from .vmware import CHUNK
    full = os.path.join(repo.root, repo.base, rel)
    repo.store.mkdir(os.path.dirname(rel))
    pfd, name = safepath.open_parent(repo.root, full)
    try:
        if safepath.lstat_at(pfd, name) is not None:
            safepath.remove_at(pfd, name)
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=pfd)
    finally:
        os.close(pfd)
    try:
        os.ftruncate(out, size)
        reflink = True
        for i, h in enumerate(chunks):
            if h.startswith("0:"):
                continue                                    # (a hole)
            if not re.fullmatch(r"[0-9a-f]{64}", h):
                raise RuntimeError("damaged backup (bad piece name)")
            src = safepath.open_file(repo.root, os.path.join(repo.root, repo.base, "chunks", h[:2], h))
            try:
                n = os.fstat(src).st_size
                done = 0
                if reflink:
                    try:
                        while done < n:
                            k = os.copy_file_range(src, out, n - done, done, i * CHUNK + done)
                            if k <= 0:
                                break
                            done += k
                    except OSError:
                        reflink = False
                        done = 0
                if done < n:
                    os.lseek(src, 0, os.SEEK_SET)
                    data = os.read(src, n)
                    os.pwrite(out, data, i * CHUNK)
            finally:
                os.close(src)
        os.fsync(out)
    finally:
        os.close(out)
    return full


def flatten(repo, m: dict, d: dict, rel: str, log=lambda x: None) -> str:
    """A disk with a snapshot chain (its base file and the deltas of the VM's own snapshots - VMFS sparse or
    SE-sparse) as one plain raw image, read by qemu-img from the chain's files (put next to each other, reflinked
    where possible). -> the image's full path (<repo>/<rel>)."""
    from .vmware import rewrite_descriptor
    if not shutil.which("qemu-img"):
        raise RuntimeError("qemu-img isn't installed (sudo apt install qemu-utils)")
    by_path = {f["path"]: f for f in m["files"]}
    work = f"{rel}.chain"
    top = None
    parent = None
    for i, link in enumerate(d["chain"]):
        ext = {}
        for e in link["extents"]:
            f = by_path[e]
            name = f"{i}-{f['name']}"
            assemble(repo, f["chunks"], f["size"], f"{work}/{name}")
            ext[f["name"]] = name
        df = by_path[link["descriptor"]]
        text = b"".join(repo.blocks(df["chunks"])).decode("utf-8", "replace")
        name = f"{i}-{df['name']}"
        data = rewrite_descriptor(text, ext, parent if i else None).encode()
        repo.store.write(f"{work}/{name}", lambda w, x=data: (w(x), len(x))[1])
        parent, top = name, name
    full = os.path.join(repo.root, repo.base, rel)
    chain_dir = os.path.join(repo.root, repo.base, work)
    try:
        log("merging the disk's snapshot files")
        _sh(["qemu-img", "convert", "-f", "vmdk", "-O", "raw", "-S", "4k", "-t", "none", "-U",
             os.path.join(chain_dir, top), full], timeout=24 * 3600)
    finally:
        repo.store.remove(work)
    return full


# ---------- attaching and mounting ----------

def _blkid(dev: str) -> dict:
    out = _sh(["blkid", "-p", "-o", "export", dev], check=False)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def _mount(dev: str, fs: str, where: str) -> None:
    os.makedirs(where, mode=0o700, exist_ok=True)
    if fs in ("ext2", "ext3", "ext4") and shutil.which("fuse2fs"):
        _sh(["fuse2fs", dev, where, "-o", "ro,fakeroot"])          # (writes: refused by fuse2fs, and by the read-only loop device below it)
    elif fs == "ntfs" and shutil.which("ntfs-3g"):
        _sh(["ntfs-3g", "-o", "ro,nodev,nosuid,noexec", dev, where])
    elif fs in KERNEL_FS:
        _sh(["mount", "-t", fs, "-o", KERNEL_FS[fs], dev, where])
    else:
        raise RuntimeError(f"can't read a {fs or 'unknown'} file system")


def _host_vgs() -> set[str]:
    out = _sh(["vgs", "--noheadings", "-o", "vg_name"], check=False)
    return {x.strip() for x in out.split() if x.strip()}


def open_disk(repo, m: dict, version: str, disk: str, ident: str) -> dict:
    """Attach and mount one disk of a backup. -> the session (see state())."""
    if DEV:
        raise HTTPException(400, "not available in development mode")
    close()
    d = next((x for x in m.get("disks", []) if x["label"] == disk), None)
    if not d:
        raise HTTPException(404, "no such disk in this backup")
    ext = [f for f in m["files"] if f["path"] in d["chain"][0]["extents"]]
    chained = len(d["chain"]) > 1 or len(ext) != 1          # (snapshots of its own, or several files: qemu-img merges them)
    st = {"id": ident, "uuid": m["uuid"], "version": version, "vm": m["vm"], "disk": disk, "image": "", "loop": "",
          "vgs": [], "parts": [], "opened": int(time.time()), "seen": int(time.time())}
    _save(st)
    try:
        st["image"] = os.path.join(repo.root, repo.base, f".browse/{ident}.img")
        _save(st)
        st["image"] = flatten(repo, m, d, f".browse/{ident}.img") if chained else assemble(repo, ext[0]["chunks"], ext[0]["size"], f".browse/{ident}.img")
        _save(st)
        host_vgs = _host_vgs()                     # (before the image is attached: its own groups aren't the NAS's)
        st["loop"] = _sh(["losetup", "--find", "--show", "--read-only", "--partscan", st["image"]]).strip()
        _save(st)
        _sh(["udevadm", "settle", "-t", "10"], check=False)
        base = os.path.basename(st["loop"])
        devs = sorted(f"/dev/{n}" for n in os.listdir("/sys/class/block") if re.fullmatch(rf"{base}p\d+", n)) or [st["loop"]]
        found = []
        for dev in devs:
            info = _blkid(dev)
            if info.get("TYPE") == "LVM2_member":
                lvs = _sh(["vgs", "--devices", dev, "--noheadings", "-o", "vg_name"], check=False).split()
                for vg in lvs:
                    if vg in host_vgs:
                        found.append({"dev": dev, "fs": "lvm", "error": f"its volume group '{vg}' has the name of one on this NAS - can't open it"})
                        continue
                    _sh(["vgchange", "-ay", "--devices", dev, vg])
                    st["vgs"].append([vg, dev])
                    _save(st)
                    for lv in _sh(["lvs", "--devices", dev, "--noheadings", "-o", "lv_name", vg], check=False).split():
                        lvdev = f"/dev/{vg}/{lv}"
                        found.append({"dev": lvdev, "fs": _blkid(lvdev).get("TYPE", ""), "label": f"{vg}/{lv}"})
            else:
                found.append({"dev": dev, "fs": info.get("TYPE", ""), "label": info.get("LABEL", "")})
        for n, p in enumerate(found, 1):
            part = {"name": str(n), "fs": p["fs"], "label": p.get("label", ""), "dev": p["dev"], "mount": "", "error": p.get("error", "")}
            try:
                part["size"] = int(_sh(["blockdev", "--getsize64", p["dev"]], check=False).strip() or 0)
            except ValueError:
                part["size"] = 0
            if not part["error"] and p["fs"] not in ("", "swap", "lvm"):
                where = os.path.join(MNT, ident, str(n))
                try:
                    _mount(p["dev"], p["fs"], where)
                    part["mount"] = where
                except (RuntimeError, subprocess.TimeoutExpired) as e:
                    part["error"] = str(e)
            elif not part["error"]:
                part["error"] = "swap" if p["fs"] == "swap" else "no file system found"
            st["parts"].append(part)
            _save(st)
        return st
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        close()
        raise HTTPException(400, f"couldn't open the disk: {e}")


def close() -> None:
    """Unmount everything of the open disk and remove its image (also tidies up after a crash or restart)."""
    st = state()
    if not st:
        return
    for p in reversed(st.get("parts", [])):
        if p.get("mount") and subprocess.run(["umount", p["mount"]], capture_output=True, timeout=60).returncode != 0:
            subprocess.run(["umount", "-l", p["mount"]], capture_output=True)        # (busy: detached now, gone when idle)
    for vg, dev in st.get("vgs", []):
        subprocess.run(["vgchange", "-an", "--devices", dev, vg], capture_output=True)
    if st.get("loop"):
        subprocess.run(["losetup", "-d", st["loop"]], capture_output=True)
    if st.get("image"):
        try:
            os.remove(st["image"])
        except OSError:
            pass
    shutil.rmtree(os.path.join(MNT, st.get("id", "_")), ignore_errors=True)
    _save(None)


def touch() -> dict:
    st = state()
    if not st:
        raise HTTPException(404, "no disk is open - open one from Versions")
    st["seen"] = int(time.time())
    _save(st)
    return st


def close_if_idle(now: float | None = None) -> bool:
    st = state()
    if st and (now or time.time()) - st.get("seen", 0) > IDLE:
        close()
        return True
    return False


def _part_root(st: dict, part: str) -> str:
    p = next((x for x in st["parts"] if x["name"] == part and x.get("mount")), None)
    if not p:
        raise HTTPException(404, "that partition isn't open")
    return p["mount"]


def _rel(path: str) -> list[str]:
    parts = [x for x in (path or "").split("/") if x]
    if any(x in (".", "..") or "\x00" in x for x in parts):
        raise HTTPException(400, "bad path")
    return parts


def listing(part: str, path: str, offset: int = 0, limit: int = 500) -> dict:
    st = touch()
    root = _part_root(st, part)
    try:
        fd = safepath.open_dir(root, os.path.join(root, *_rel(path)))
    except HTTPException:
        raise HTTPException(404, "no such folder")
    try:
        out = []
        for n in safepath.listdir_now(fd):
            s = safepath.lstat_at(fd, n)
            if s is None:
                continue
            kind = "dir" if stat.S_ISDIR(s.st_mode) else "file" if stat.S_ISREG(s.st_mode) else "link" if stat.S_ISLNK(s.st_mode) else "other"
            out.append({"name": n, "dir": kind == "dir", "kind": kind, "size": s.st_size if kind == "file" else 0, "mtime": int(s.st_mtime)})
    finally:
        os.close(fd)
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    limit = max(1, min(limit, 2000))
    return {"path": path, "items": out[max(0, offset):max(0, offset) + limit], "total": len(out)}


def target(part: str, path: str) -> tuple[str, str]:
    """(mount root, full path) of something on an open partition - checked, for downloading."""
    st = touch()
    root = _part_root(st, part)
    parts = _rel(path)
    return root, os.path.join(root, *parts)
