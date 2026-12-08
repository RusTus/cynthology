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
KERNEL_FS = {"xfs": "ro,norecovery,nouuid,nodev,nosuid,noexec", "vfat": "ro,nodev,nosuid,noexec,uid=0,gid=0,umask=077",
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

def assemble(repo, chunks: list[str], size: int, rel: str, verify: bool = False, progress=None) -> str:
    """Write a disk image to the work folder (<repo.work>/<rel>: root-only, outside every shared folder) from its
    pieces - reflinked when possible. verify: check each piece's checksum (a restore does; browsing doesn't need to).
    -> its full path."""
    import hashlib

    from .vmware import CHUNK
    if size < 0 or size > len(chunks) * CHUNK:
        raise RuntimeError("damaged backup (the file is larger than its pieces)")
    full = repo.work_path(rel)
    parent = os.path.dirname(rel)
    if parent:
        repo.work.mkdir(parent)
    pfd, name = safepath.open_parent(repo.work.root, full)
    try:
        if safepath.lstat_at(pfd, name) is not None:
            safepath.remove_at(pfd, name)
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=pfd)
    finally:
        os.close(pfd)
    try:
        os.ftruncate(out, size)
        reflink = not verify
        for i, h in enumerate(chunks):
            if h.startswith("0:"):
                if not re.fullmatch(r"0:\d{1,8}", h) or int(h[2:]) > CHUNK:
                    raise RuntimeError("damaged backup (bad piece name)")
                continue                                    # (a hole)
            if not re.fullmatch(r"[0-9a-f]{64}", h):
                raise RuntimeError("damaged backup (bad piece name)")
            if repo.crypto:                                 # (encrypted pieces: decrypted and checked, never reflinked)
                data = repo.get(h)
                if i * CHUNK + len(data) > size + CHUNK:
                    raise RuntimeError(f"damaged backup (piece {h[:12]}… isn't a piece)")
                os.pwrite(out, data, i * CHUNK)
                if progress:
                    progress(min(size, (i + 1) * CHUNK), size)
                continue
            src = safepath.open_file(repo.root, os.path.join(repo.root, repo.base, "chunks", h[:2], h), os.O_RDONLY | os.O_NONBLOCK)
            try:
                st = os.fstat(src)
                n = st.st_size
                if not stat.S_ISREG(st.st_mode) or n > CHUNK or i * CHUNK + n > size + CHUNK:
                    raise RuntimeError(f"damaged backup (piece {h[:12]}… isn't a piece)")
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
                    data = os.pread(src, n, 0)
                    if verify and hashlib.sha256(data).hexdigest() != h:
                        raise RuntimeError(f"damaged backup: piece {h[:12]}… doesn't match its checksum")
                    os.pwrite(out, data, i * CHUNK)
            finally:
                os.close(src)
            if progress:
                progress(min(size, (i + 1) * CHUNK), size)
        os.ftruncate(out, size)
        os.fsync(out)
    except BaseException:
        os.close(out)
        repo.work.remove(rel)
        raise
    os.close(out)
    return full


# ---------- VMFS6 snapshot deltas (SE-sparse) ----------
# Read-only, after QEMU's reader (block/vmdk.c). ESXi 8 sets a header field QEMU calls reserved and refuses; it
# doesn't change where the data is, so it's accepted here (and noted in the log).
SE_CONST, SE_VOLATILE = 0xCAFEBABE, 0xCAFECAFE
GRAIN = 4096                       # (8 sectors)
GT_ENTRIES = 4096                  # (64 sectors of 8-byte entries: a grain table covers 16 MiB)


def sesparse_apply(src: int, out: int, capacity: int, log=lambda x: None, progress=None) -> int:
    """Write the grains a SE-sparse delta holds (src: its open file) over the image (out). Grains it doesn't hold
    stay as they are (they come from the disks below it). -> bytes written."""
    import struct
    h = struct.unpack("<26Q", os.pread(src, 208, 0))
    (magic, version, cap_sectors, grain_size, gt_size, flags, r1, r2, r3, r4, vol_off, _vs, _jho, _jhs, _jo, _js,
     gd_off, gd_size, gt_off, _gts, _fbo, _fbs, _bmo, _bms, grains_off, _gs) = h
    if magic != SE_CONST:
        raise RuntimeError("not a SE-sparse file (bad header)")
    if version != 0x0000000200000001 or grain_size != 8 or gt_size != 64 or flags != 0:
        raise RuntimeError(f"unsupported SE-sparse variant (version {version:#x}, grain {grain_size}, table {gt_size}, flags {flags:#x})")
    if r1 or r2 or r3 or r4:
        log(f"note: SE-sparse header has newer fields set ({r1:#x} {r2:#x} {r3:#x} {r4:#x}) - read as usual")
    vmagic, _free, _txn, replay = struct.unpack("<4Q", os.pread(src, 32, vol_off * 512))
    if vmagic != SE_VOLATILE:
        raise RuntimeError("SE-sparse: bad volatile header")
    if replay:
        raise RuntimeError("SE-sparse: the file has an unfinished journal (the VM wasn't shut down cleanly in its snapshot)")
    if cap_sectors * 512 > capacity:
        raise RuntimeError("SE-sparse: larger than the disk")
    fsize = os.fstat(src).st_size
    n_gd = min(gd_size * 512 // 8, -(-capacity // (GT_ENTRIES * GRAIN)))      # (only the entries the disk can use)
    if gd_off * 512 + n_gd * 8 > fsize:
        raise RuntimeError("SE-sparse: its grain directory lies outside the file")
    gd = struct.unpack(f"<{n_gd}Q", os.pread(src, n_gd * 8, gd_off * 512))
    written = 0
    zero = bytes(GRAIN)
    for i, e in enumerate(gd):
        if progress:
            progress(i, len(gd))
        if e == 0:
            continue
        if (e & 0xFFFFFFFF00000000) != 0x1000000000000000:
            raise RuntimeError(f"SE-sparse: bad grain directory entry {i}")
        gt_pos = (gt_off + (e & 0xFFFFFFFF) * gt_size) * 512
        if gt_pos + GT_ENTRIES * 8 > fsize:
            raise RuntimeError("SE-sparse: a grain table lies outside the file")
        gt = struct.unpack(f"<{GT_ENTRIES}Q", os.pread(src, GT_ENTRIES * 8, gt_pos))
        run = None                                   # (virtual start, physical start, count): contiguous grains in one read
        for j, v in enumerate(gt + (0,)):
            kind = v & 0xF000000000000000
            vpos = (i * GT_ENTRIES + j) * GRAIN
            if j < GT_ENTRIES and v and vpos + GRAIN > capacity:
                raise RuntimeError("SE-sparse: a grain beyond the disk's end")
            phys = None
            if j < GT_ENTRIES and kind == 0x3000000000000000:
                idx = ((v & 0x0FFF000000000000) >> 48) | ((v & 0x0000FFFFFFFFFFFF) << 12)
                phys = (grains_off + idx * 8) * 512
            if run and phys is not None and phys == run[1] + run[2] * GRAIN and vpos == run[0] + run[2] * GRAIN and run[2] < 4096 \
                    and phys + GRAIN <= fsize:
                run[2] += 1
                continue
            if run:
                data = os.pread(src, run[2] * GRAIN, run[1])
                if len(data) != run[2] * GRAIN:
                    raise RuntimeError("SE-sparse: file shorter than its tables say")
                os.pwrite(out, data, run[0])
                written += len(data)
                run = None
            if j == GT_ENTRIES:
                break
            if phys is not None:
                if phys + GRAIN > fsize:
                    raise RuntimeError("SE-sparse: a grain lies outside the file")
                run = [vpos, phys, 1]
            elif kind in (0x1000000000000000, 0x2000000000000000):          # (unmapped / zeroed)
                os.pwrite(out, zero, vpos)
                written += GRAIN
            elif v != 0:
                raise RuntimeError(f"SE-sparse: bad grain table entry ({v:#x})")
    return written


def _extent_kind(text: str) -> str:
    m = re.search(r'^\s*(?:RW|RDONLY)\s+\d+\s+(\S+)\s+"', text, re.M)
    return m.group(1).upper() if m else ""


def chain_descriptor(text: str, extents: dict[str, str], parent: str | None) -> str:
    """A chain link's descriptor for qemu-img: its extents only the chain's own files (by their names here - anything
    else, e.g. an absolute path to a NAS file or device, is refused), its parent the previous link or none."""
    out = []
    for line in text.splitlines():
        t = line.strip()
        m = re.match(r'^(RW|RDONLY|NOACCESS)\s+(\d+)\s+(\S+)\s+"([^"]*)"(.*)$', t)
        if m:
            if m.group(4) not in extents:
                raise RuntimeError(f"the disk's descriptor names a file that isn't part of the backup ({m.group(4)[:60]})")
            if m.group(5).strip() not in ("", "0"):
                raise RuntimeError("the disk's descriptor uses an extent offset - not supported")
            out.append(f'{m.group(1)} {m.group(2)} {m.group(3)} "{extents[m.group(4)]}"' + (" 0" if m.group(5).strip() == "0" else ""))
            continue
        if re.match(r"^(RW|RDONLY|NOACCESS)\b", t):
            raise RuntimeError("the disk's descriptor has an extent line that can't be read")
        if re.match(r"^(parentFileNameHint|changeTrackPath)\s*=", t):
            continue
        if re.match(r"^parentCID\s*=", t):
            if parent is None:
                out.append("parentCID=ffffffff")
            else:
                out.append(line)
                out.append(f'parentFileNameHint="{parent}"')         # (where VMware and qemu put it)
                parent = ""
            continue
        out.append(line)
    if parent:
        raise RuntimeError("a snapshot file's descriptor has no parent - can't merge it")
    return "\n".join(out) + "\n"


def flatten(repo, m: dict, d: dict, rel: str, log=lambda x: None, verify: bool = False, step=None) -> str:
    """A disk with a snapshot chain (its base file and the deltas of the VM's own snapshots) as one plain raw image in
    the work folder (root-only). VMFS6 deltas (SE-sparse) are applied here over the base disk; other kinds are read by
    qemu-img from the chain's files, put next to each other in the work folder. -> the image's full path."""
    step = step or (lambda what: (lambda done, total: None))          # (step("…") -> a progress(done, total) callback for that step)
    by_path = {f["path"]: f for f in m["files"]}
    texts = [b"".join(repo.blocks(by_path[link["descriptor"]]["chunks"])).decode("utf-8", "replace") for link in d["chain"]]
    base = by_path[d["chain"][0]["extents"][0]]
    if (len(d["chain"][0]["extents"]) == 1 and _extent_kind(texts[0]) in ("VMFS", "FLAT")
            and all(_extent_kind(t) == "SESPARSE" and len(link["extents"]) == 1 for t, link in zip(texts[1:], d["chain"][1:]))):
        log("merging the disk's snapshot files")
        full = assemble(repo, base["chunks"], base["size"], rel, verify, step("putting the base disk together"))
        work = f"{rel}.delta"
        try:
            out = os.open(full, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                n = len(d["chain"]) - 1
                for k, link in enumerate(d["chain"][1:], 1):
                    f = by_path[link["extents"][0]]
                    dpath = assemble(repo, f["chunks"], f["size"], work, verify, step(f"putting snapshot {k} of {n} together"))
                    src = os.open(dpath, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                    try:
                        sesparse_apply(src, out, base["size"], log, step(f"applying snapshot {k} of {n}"))
                    finally:
                        os.close(src)
                os.fsync(out)
            finally:
                os.close(out)
        except BaseException:
            repo.work.remove(rel)
            raise
        finally:
            repo.work.remove(work)
        return full
    if not shutil.which("qemu-img"):
        raise RuntimeError("qemu-img isn't installed (sudo apt install qemu-utils)")
    from .m365 import safe_name
    work = f"{rel}.chain"
    top = parent = None
    try:
        for i, link in enumerate(d["chain"]):
            ext = {}
            for e in link["extents"]:
                f = by_path[e]
                name = f"{i}-{safe_name(f['name'])}"
                assemble(repo, f["chunks"], f["size"], f"{work}/{name}", verify, step(f"putting {f['name']} together"))
                ext[f["name"]] = name
            df = by_path[link["descriptor"]]
            name = f"{i}-{safe_name(df['name'])}"
            data = chain_descriptor(texts[i], ext, parent).encode()
            repo.work.write(f"{work}/{name}", lambda w, x=data: (w(x), len(x))[1])
            parent = top = name
        full = repo.work_path(rel)
        log("merging the disk's snapshot files")
        step("merging the snapshot files (qemu-img)")(0, 0)
        _sh(["qemu-img", "convert", "-f", "vmdk", "-O", "raw", "-S", "4k", "-t", "none", "-U",
             os.path.join(repo.work_path(work), top), full], timeout=24 * 3600)
    except BaseException:
        repo.work.remove(rel)
        raise
    finally:
        repo.work.remove(work)
    return full


# ---------- attaching and mounting ----------

def _blkid(dev: str) -> dict:
    out = _sh(["blkid", "-p", "-o", "export", dev], check=False)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def _private_dir(path: str) -> None:
    """MNT and below: root-only (other NAS users - e.g. over SFTP - mustn't reach a guest's files)."""
    for d in (os.path.dirname(MNT), MNT, path):
        os.makedirs(d, mode=0o700, exist_ok=True)
    for d in (MNT, os.path.dirname(path), path):
        if d.startswith(MNT):
            os.chown(d, 0, 0)
            os.chmod(d, 0o700)


def _mount(dev: str, fs: str, where: str) -> None:
    _private_dir(where)
    if fs in ("ext2", "ext3", "ext4") and shutil.which("fuse2fs"):
        _sh(["fuse2fs", dev, where, "-o", "ro,fakeroot"])          # (writes: refused by fuse2fs, and by the read-only loop device below it)
    elif fs == "ntfs" and shutil.which("ntfs-3g"):
        _sh(["ntfs-3g", "-o", "ro,nodev,nosuid,noexec,uid=0,gid=0,umask=077,no_def_opts", dev, where])
    elif fs in KERNEL_FS:
        _sh(["mount", "-t", fs, "-o", KERNEL_FS[fs], dev, where])
    else:
        raise RuntimeError(f"can't read a {fs or 'unknown'} file system")


UDEV_RULE = "/etc/udev/rules.d/61-cynthology-vmbrowse.rules"


def _udev_rule() -> None:
    """Backed-up disks attached for browsing: udev mustn't assemble RAID or activate LVM found on them (the NAS
    would treat a guest's array or volume group as its own) - their partitions get no file system type."""
    text = ('# Managed by Cairnstone: disks from VMware backups, attached read-only for browsing\n'
            'SUBSYSTEM=="block", KERNEL=="loop*", ATTRS{loop/backing_file}=="*/.cynthology-work/*", '
            'ENV{ID_FS_TYPE}="", ENV{ID_FS_USAGE}="", ENV{SYSTEMD_READY}="0"\n')
    try:
        with open(UDEV_RULE) as f:
            if f.read() == text:
                return
    except OSError:
        pass
    with open(UDEV_RULE + ".tmp", "w") as f:
        f.write(text)
    os.replace(UDEV_RULE + ".tmp", UDEV_RULE)
    subprocess.run(["udevadm", "control", "--reload"], capture_output=True)


def _host_vgs() -> set[str]:
    out = _sh(["vgs", "--noheadings", "-o", "vg_name"], check=False)
    return {x.strip() for x in out.split() if x.strip()}


def _attach(st: dict) -> None:
    """Attach st['image'] read-only and mount what's on it (partitions, LVM inside) read-only."""
    host_vgs = _host_vgs()                     # (before the image is attached: its own groups aren't the NAS's)
    _udev_rule()
    st["loop"] = _sh(["losetup", "--find", "--show", "--read-only", "--partscan", st["image"]]).strip()
    _save(st)
    _sh(["udevadm", "settle", "-t", "10"], check=False)
    base = os.path.basename(st["loop"])
    devs = sorted(f"/dev/{n}" for n in os.listdir("/sys/class/block") if re.fullmatch(rf"{base}p\d+", n)) or [st["loop"]]
    st["devs"] = devs
    _save(st)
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
            where = os.path.join(MNT, st["id"], str(n))
            try:
                _mount(p["dev"], p["fs"], where)
                part["mount"] = where
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                part["error"] = str(e)
        elif not part["error"]:
            part["error"] = "swap" if p["fs"] == "swap" else "no file system found"
        st["parts"].append(part)
        _save(st)


def open_image(image: str, ident: str, meta: dict) -> dict:
    """Open a disk image that is kept (e.g. one rebuilt from a Clonezilla image): like open_disk, but closing
    detaches it without deleting the file."""
    if DEV:
        raise HTTPException(400, "not available in development mode")
    close()
    st = {"id": ident, "image": image, "keep_image": True, "loop": "", "vgs": [], "parts": [], "opened": int(time.time()),
          "seen": int(time.time()), **meta}
    _save(st)
    try:
        _attach(st)
        return st
    except Exception as e:  # noqa: BLE001
        close()
        raise HTTPException(400, f"couldn't open the disk: {getattr(e, 'detail', None) or e}")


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
        rel = f"browse/{ident}.img"
        st["image"] = repo.work_path(rel)
        _save(st)
        st["image"] = flatten(repo, m, d, rel) if chained else assemble(repo, ext[0]["chunks"], ext[0]["size"], rel)
        _save(st)
        _attach(st)
        return st
    except Exception as e:  # noqa: BLE001 - (whatever went wrong - a damaged backup too: nothing stays attached)
        close()
        raise HTTPException(400, f"couldn't open the disk: {getattr(e, 'detail', None) or e}")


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
    for dev in st.get("devs", []):                  # (and any group of the image something else activated)
        subprocess.run(["vgchange", "-an", "--devices", dev], capture_output=True)
    if os.path.isdir(MNT):                          # (mounts a crash didn't get to record)
        for line in open("/proc/self/mounts").read().splitlines():
            where = line.split()[1].replace("\\040", " ")
            if where.startswith(os.path.join(MNT, st.get("id", "_")) + "/"):
                subprocess.run(["umount", "-l", where], capture_output=True)
    if st.get("loop"):
        subprocess.run(["losetup", "-d", st["loop"]], capture_output=True)
    if st.get("image") and not st.get("keep_image"):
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
