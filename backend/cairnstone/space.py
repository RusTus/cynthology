"""Space Explorer: what is using the space, and the duplicates you could get back.

A scan walks a shared folder once (low CPU/IO priority, in a transient systemd unit) and keeps:
  - a folder tree with sizes (on-disk size, hard links counted once; .snapshots left out - snapshots
    share their data with the live files),
  - totals by kind of file and by extension, the largest files, and files nobody has changed in years,
  - duplicates: files of the same size (1 MiB and up) whose first and last 64 KB match, then whose full
    contents match (BLAKE2b).

Duplicates can be given back two ways:
  - On Btrfs, "deduplicate": the kernel compares the two files byte for byte itself and, only where they
    are identical, makes them share the same blocks on disk (FIDEDUPERANGE). Both files stay where they are,
    with their own names, owners and permissions; changing one later doesn't change the other
    (copy-on-write). Nothing is deleted - it only frees the space.
  - Delete the extra copies (into the shared folder's recycle bin when it's on).
Files that already share their blocks (deduplicated before, or copied with reflinks) are recognised and not
counted as space you could get back.
"""
import collections
import fcntl
import hashlib
import heapq
import json
import os
import stat
import struct
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import shares as shares_mod
from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_json

router = APIRouter(prefix="/api/space", tags=["space"])
DIR = os.path.join(STATE_DIR, "space")
UNIT = "cyn-space-scan"
DEDUPE_UNIT = "cyn-space-dedupe"
MIN_DUP = 1 << 20              # duplicates: files of 1 MiB and up
EDGE = 64 * 1024               # quick check: the first and last 64 KB
TREE_DEPTH = 8                 # the folder tree keeps this many levels
TREE_KIDS = 40                 # ... and the biggest this-many entries of each folder (the rest summed up)
TOP = 100                      # largest files / oldest big files kept
TREE_NODES = 5000              # the folder tree keeps at most this many entries in all (the biggest ones)
DUP_GROUPS = 500               # duplicate groups kept in the result (the ones with the most to gain)
OLD_YEARS = 3
SKIP = {".snapshots", ".cynthology-work"}

KINDS = {
    "Video": "mp4 mkv avi mov wmv m4v mpg mpeg ts m2ts vob webm flv 3gp iso_video",
    "Photos": "jpg jpeg png gif heic heif bmp tif tiff webp raw cr2 cr3 nef arw dng orf rw2 raf psd",
    "Music": "mp3 flac m4a aac wav ogg opus wma aiff alac ape",
    "Documents": "pdf doc docx xls xlsx ppt pptx odt ods odp txt rtf md csv epub mobi pages numbers key",
    "Archives": "zip rar 7z tar gz tgz bz2 xz zst lz4 cab",
    "Disk images": "iso img vmdk vdi vhd vhdx qcow2 raw_img dmg ova ovf",
    "Backups": "bak backup tib vbk vib vrb pst ost",
    "Code & apps": "py js ts go rs c h cpp java class jar exe dll msi apk deb rpm so bin sh",
}
EXT_KIND = {e: k for k, exts in KINDS.items() for e in exts.split()}


def kind_of(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return EXT_KIND.get(ext, "Other")


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_json(path, obj)


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)


def result_path(share: str) -> str:
    return os.path.join(DIR, _safe(share) + ".json")


STATUS = os.path.join(DIR, "status.json")
DEDUPE_STATUS = os.path.join(DIR, "dedupe.json")


# ---------- the scan (pure-ish: works on any folder; unit tested) ----------

class _Candidates:
    """Files big enough to be worth comparing, kept on disk (a share can hold millions of them)."""

    def __init__(self):
        os.makedirs(DIR, exist_ok=True)
        fd, self.path = tempfile.mkstemp(prefix=".candidates-", suffix=".db", dir=DIR)
        os.close(fd)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=OFF")
        self.db.execute("PRAGMA synchronous=OFF")
        self.db.execute("CREATE TABLE f (size INTEGER, dev INTEGER, ino INTEGER, rel TEXT)")
        self.batch: list[tuple] = []

    def add(self, size: int, rel: str, dev: int, ino: int) -> None:
        self.batch.append((size, dev, ino, rel))
        if len(self.batch) >= 5000:
            self.flush()

    def flush(self) -> None:
        if self.batch:
            self.db.executemany("INSERT INTO f VALUES (?, ?, ?, ?)", self.batch)
            self.batch = []

    def groups(self):
        """(size, [(rel, dev, ino), ...]) for every size two or more different files share, biggest first."""
        self.flush()
        self.db.execute("CREATE INDEX fs ON f (size)")
        sizes = [r[0] for r in self.db.execute(
            "SELECT size FROM f GROUP BY size HAVING COUNT(DISTINCT dev || ':' || ino) > 1 ORDER BY size DESC")]
        for size in sizes:
            yield size, [(r, d, i) for d, i, r in self.db.execute("SELECT dev, ino, rel FROM f WHERE size = ?", (size,))]

    def close(self) -> None:
        try:
            self.db.close()
        finally:
            try:
                os.remove(self.path)
            except OSError:
                pass


def _count(node: dict) -> int:
    return 1 + sum(_count(k) for k in node.get("c", ()))


def _untag(node: dict) -> None:
    node.pop("_t", None)
    for k in node.get("c", ()):
        _untag(k)


def _trim(node: dict, budget: int) -> None:
    """Keep the biggest budget-many entries below node (a bigger entry's parent is always bigger, so what's kept
    stays connected); what's dropped from a folder is summed up as one 'smaller items' entry."""
    heap, n, keep = [], 0, set()
    for k in node.get("c", ()):
        heapq.heappush(heap, (-k["s"], n, k))
        n += 1
    while heap and len(keep) < budget:
        _, _, k = heapq.heappop(heap)
        keep.add(id(k))
        for c in k.get("c", ()):
            heapq.heappush(heap, (-c["s"], n, c))
            n += 1

    def rebuild(x):
        if "c" not in x:
            return
        kept = [k for k in x["c"] if id(k) in keep]
        gone = [k for k in x["c"] if id(k) not in keep]
        for k in kept:
            rebuild(k)
        if gone and kept:
            kept.append({"n": f"{sum(k.get('items', 1) for k in gone)} smaller items", "s": sum(k["s"] for k in gone),
                         "f": sum(k.get("f", 1) for k in gone), "other": 1, "items": sum(k.get("items", 1) for k in gone)})
        if kept:
            x["c"] = kept
        else:
            x.pop("c")
    rebuild(node)


class _Scan:
    def __init__(self, root: str, progress=None, now: float | None = None):
        self.root = root
        self.now = now or time.time()
        self.progress = progress
        self.seen_inodes: set[tuple[int, int]] = set()
        self.kinds: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
        self.exts: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
        self.largest: list[tuple[int, str, float]] = []
        self.old_top: list[tuple[int, str, float]] = []
        self.ages = {"under 1 year": 0, "1-3 years": 0, "3-5 years": 0, "over 5 years": 0}
        self.cands = _Candidates()
        self.files = 0
        self.dirs = 0
        self.errors = 0
        self.total = 0
        self._last = 0.0

    def tick(self, phase: str, **kw):
        if self.progress and time.time() - self._last > 2:
            self._last = time.time()
            self.progress({"phase": phase, "files": self.files, "bytes": self.total, **kw})

    def file(self, rel: str, name: str, st: os.stat_result) -> int:
        """Counts one regular file; returns its on-disk size (0 for a further hard link to one counted already)."""
        if st.st_nlink > 1:
            key = (st.st_dev, st.st_ino)
            if key in self.seen_inodes:
                return 0
            self.seen_inodes.add(key)
        size = st.st_blocks * 512 if st.st_blocks else st.st_size
        self.files += 1
        self.total += size
        k = self.kinds[kind_of(name)]
        k[0] += size
        k[1] += 1
        ext = name.rsplit(".", 1)[-1].lower() if "." in name and len(name.rsplit(".", 1)[-1]) <= 8 else "(none)"
        e = self.exts[ext]
        e[0] += size
        e[1] += 1
        item = (size, rel, st.st_mtime)
        (heapq.heappush if len(self.largest) < TOP else heapq.heappushpop)(self.largest, item)
        age = (self.now - st.st_mtime) / (365.25 * 86400)
        bucket = "under 1 year" if age < 1 else "1-3 years" if age < 3 else "3-5 years" if age < 5 else "over 5 years"
        self.ages[bucket] += size
        if age >= OLD_YEARS:
            (heapq.heappush if len(self.old_top) < TOP else heapq.heappushpop)(self.old_top, item)
        if st.st_size >= MIN_DUP and not rel.startswith("#recycle/"):   # (the bin's copy is never "the one to keep")
            self.cands.add(st.st_size, rel, st.st_dev, st.st_ino)
        return size

    def _dev(self, dfd: int) -> int:
        if getattr(self, "root_dev", None) is None:
            self.root_dev = os.fstat(dfd).st_dev
        return self.root_dev

    def walk(self, dfd: int, rel: str, depth: int) -> dict:
        """One folder (an open fd, never following links): {n, s, f, c}."""
        self.dirs += 1
        node = {"n": rel.rsplit("/", 1)[-1] if rel else "", "s": 0, "f": 0}
        kids: list = []
        try:
            names = os.listdir(dfd)
        except OSError:
            self.errors += 1
            return node
        rest = {"s": 0, "f": 0, "items": 0}
        seq = 0

        def keep(k):
            nonlocal seq
            seq += 1
            item = (k["s"], seq, k)
            if len(kids) < TREE_KIDS:
                heapq.heappush(kids, item)
                return
            out = heapq.heappushpop(kids, item)[2]      # (only the biggest TREE_KIDS of a folder are held)
            rest["s"] += out["s"]
            rest["f"] += out.get("f", 1)
            rest["items"] += out.get("items", 1)
        for name in names:
            if not rel and name in SKIP:
                continue
            path = f"{rel}/{name}" if rel else name
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                self.errors += 1
                continue
            if stat.S_ISDIR(st.st_mode):
                if st.st_dev != self._dev(dfd):     # (a nested subvolume, a replica or a mount: not this folder's space)
                    continue
                try:
                    sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
                except OSError:
                    self.errors += 1
                    continue
                try:
                    child = self.walk(sub, path, depth + 1)
                finally:
                    os.close(sub)
                node["s"] += child["s"]
                node["f"] += child["f"]
                if depth + 1 >= TREE_DEPTH:
                    child.pop("c", None)
                    child.pop("_t", None)
                keep(child)
            elif stat.S_ISREG(st.st_mode):
                size = self.file(path, name, st)
                node["s"] += size
                node["f"] += 1
                keep({"n": name, "s": size, "file": 1})
            self.tick("scanning")
        if depth < TREE_DEPTH and kids:
            keep_ = [k for _, _, k in sorted(kids, key=lambda x: (-x[0], x[1]))]
            if rest["items"]:
                keep_.append({"n": f"{rest['items']} smaller items", "s": rest["s"], "f": rest["f"], "other": 1,
                              "items": rest["items"]})
            node["c"] = [k for k in keep_ if k["s"] > 0 or k.get("file") is None]
            if not node["c"]:
                node.pop("c")
            elif 1 + sum(k.get("_t", 1) for k in node["c"]) > TREE_NODES:
                _trim(node, TREE_NODES)
                node["_t"] = _count(node)
            else:
                node["_t"] = 1 + sum(k.get("_t", 1) for k in node["c"])
        return node


def _open_file(root: str, rel: str) -> int:
    from . import safepath
    parts = [p for p in rel.split("/") if p]
    pfd = safepath._walk(root, parts[:-1])
    try:
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
    finally:
        os.close(pfd)


def _quick(fd: int, size: int) -> bytes:
    h = hashlib.blake2b(digest_size=16)
    h.update(os.pread(fd, EDGE, 0))
    if size > EDGE:
        h.update(os.pread(fd, EDGE, max(size - EDGE, EDGE)))
    return h.digest()


def _full(fd: int) -> bytes:
    h = hashlib.blake2b(digest_size=20)
    off = 0
    while True:
        b = os.pread(fd, 4 << 20, off)
        if not b:
            break
        h.update(b)
        off += len(b)
    return h.digest()


def _digest(root: str, rel: str, size: int) -> bytes | None:
    """The full hash of a regular file of this size, opened without following links; None if it isn't one now."""
    try:
        fd = _open_file(root, rel)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
            return None
        return _full(fd)
    finally:
        os.close(fd)


def still_identical(root: str, groups: list[dict], want: set) -> list[str]:
    """The paths about to be deleted that are no longer identical to a copy being kept (or the kept copy is gone)."""
    bad = []
    for g in groups:
        drop = [f for f in g["files"] if f in want]
        if not drop:
            continue
        keep = None
        for f in g["files"]:
            if f not in want:
                keep = _digest(root, f, g["size"])
                if keep is not None:
                    break
        for f in drop:
            if keep is None or _digest(root, f, g["size"]) != keep:
                bad.append(f)
    return bad


FS_IOC_FIEMAP = 0xC020660B
FIEMAP_FLAG_SYNC = 1


def first_extent(fd: int) -> int | None:
    """Physical address of a file's first extent (two files with the same one share their blocks)."""
    try:
        buf = bytearray(struct.pack("=QQLLLL", 0, 1 << 62, FIEMAP_FLAG_SYNC, 0, 1, 0) + b"\0" * 56)
        fcntl.ioctl(fd, FS_IOC_FIEMAP, buf)
        mapped = struct.unpack_from("=L", buf, 20)[0]
        if not mapped:
            return None
        _logical, physical = struct.unpack_from("=QQ", buf, 32)
        return physical or None
    except OSError:
        return None


def find_duplicates(root: str, by_size, tick=None, totals: dict | None = None) -> list[dict]:
    """Identical files. by_size: {size: [(rel, dev, ino)]} or a _Candidates. Only the DUP_GROUPS groups with the
    most to gain are returned; totals (if given) gets the count and space of all of them."""
    groups: list = []
    seq = 0
    totals = totals if totals is not None else {}
    totals.update(count=0, reclaim=0)
    pairs = by_size.groups() if hasattr(by_size, "groups") else sorted(by_size.items(), key=lambda kv: -kv[0])
    for size, items in pairs:
        uniq = {}
        for rel, dev, ino in items:                         # (hard links to one file aren't copies)
            uniq.setdefault((dev, ino), rel)
        if len(uniq) < 2:
            continue
        quick: dict[bytes, list[str]] = collections.defaultdict(list)
        for rel in uniq.values():
            try:
                fd = _open_file(root, rel)
            except Exception:  # noqa: BLE001
                continue
            try:
                quick[_quick(fd, size)].append(rel)
            except OSError:
                pass
            finally:
                os.close(fd)
        for same in quick.values():
            if len(same) < 2:
                continue
            full: dict[bytes, list[tuple[str, int | None]]] = collections.defaultdict(list)
            for rel in same:
                try:
                    fd = _open_file(root, rel)
                except Exception:  # noqa: BLE001
                    continue
                try:
                    full[_full(fd)].append((rel, first_extent(fd)))
                except OSError:
                    pass
                finally:
                    os.close(fd)
                if tick:
                    tick()
            for digest, files in full.items():
                if len(files) < 2:
                    continue
                files.sort(key=lambda f: (f[0].count("/"), len(f[0]), f[0]))
                # the space you'd get back: every copy beyond the first that doesn't already share its blocks
                distinct = len({p if p else f"_{i}" for i, (_, p) in enumerate(files)})
                g = {"id": digest.hex()[:16], "size": size, "files": [f for f, _ in files],
                     "copies": len(files), "already_shared": len(files) - distinct, "reclaim": size * (distinct - 1)}
                totals["count"] += 1
                totals["reclaim"] += g["reclaim"]
                seq += 1
                (heapq.heappush if len(groups) < DUP_GROUPS else heapq.heappushpop)(groups, (g["reclaim"], -seq, g))
    return [g for _, _, g in sorted(groups, key=lambda x: (-x[0], -x[1]))]


def scan_folder(root: str, progress=None, now: float | None = None) -> dict:
    started = time.time()
    s = _Scan(root, progress, now)
    try:
        top = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            tree = s.walk(top, "", 0)
        finally:
            os.close(top)
        s.seen_inodes.clear()
        _untag(tree)
        done = [0]

        def tick():
            done[0] += 1
            s.tick("looking for duplicates", checked=done[0])
        s._last = 0
        totals: dict = {}
        dups = find_duplicates(root, s.cands, tick, totals)
    finally:
        s.cands.close()
    return {
        "finished": int(time.time()), "seconds": round(time.time() - started, 1),
        "total": s.total, "files": s.files, "folders": s.dirs, "errors": s.errors, "tree": tree,
        "kinds": sorted(({"kind": k, "bytes": v[0], "files": v[1]} for k, v in s.kinds.items()), key=lambda x: -x["bytes"]),
        "extensions": sorted(({"ext": k, "bytes": v[0], "files": v[1]} for k, v in s.exts.items()), key=lambda x: -x["bytes"])[:25],
        "largest": [{"path": p, "size": z, "mtime": int(m)} for z, p, m in sorted(s.largest, reverse=True)],
        "old": {"years": OLD_YEARS, "ages": s.ages,
                "largest": [{"path": p, "size": z, "mtime": int(m)} for z, p, m in sorted(s.old_top, reverse=True)]},
        "duplicates": {"groups": dups, "count": totals["count"], "reclaim": totals["reclaim"],
                       "min_size": MIN_DUP},
    }


# ---------- deduplicate (Btrfs/XFS: FIDEDUPERANGE) ----------

FIDEDUPERANGE = 0xC0189436
DEDUPE_CHUNK = 16 << 20                                   # (Btrfs does at most 16 MiB per call)
DEDUPE_DIFFERS = 1


def dedupe_pair(src: int, dst: int, size: int) -> tuple[int, str | None]:
    """Make dst share src's blocks where they're identical. -> (bytes now shared, problem or None).
    The kernel locks both files and compares them itself: if anything differs nothing is changed."""
    off, done = 0, 0
    while off < size:
        n = min(DEDUPE_CHUNK, size - off)
        buf = bytearray(struct.pack("=QQHHL", off, n, 1, 0, 0) + struct.pack("=qQQlL", dst, off, 0, 0, 0))
        try:
            fcntl.ioctl(src, FIDEDUPERANGE, buf)
        except OSError as e:
            import errno
            if e.errno in (errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL) and off == 0:
                return done, "this filesystem can't deduplicate (Btrfs can)"
            return done, f"the system refused: {e.strerror}"
        _fd, _doff, deduped, status, _r = struct.unpack_from("=qQQlL", buf, 24)
        if status == DEDUPE_DIFFERS:
            return done, "the files are no longer identical"
        if status < 0:
            return done, os.strerror(-status)
        if deduped == 0:
            return done, "nothing could be shared"
        done += deduped
        off += deduped
    return done, None


def dedupe_group(root: str, files: list[str]) -> dict:
    """Make every file in the group share the first one's blocks."""
    out = {"freed": 0, "files": 0, "problems": []}
    try:
        src = _open_file(root, files[0])
    except Exception as e:  # noqa: BLE001
        out["problems"].append({"path": files[0], "problem": str(e)})
        return out
    try:
        size = os.fstat(src).st_size
        src_ext = first_extent(src)
        for rel in files[1:]:
            try:
                dst = _open_file(root, rel)
            except Exception as e:  # noqa: BLE001
                out["problems"].append({"path": rel, "problem": str(getattr(e, "strerror", None) or e)})
                continue
            try:
                if os.fstat(dst).st_size != size:
                    out["problems"].append({"path": rel, "problem": "the files are no longer the same size"})
                    continue
                if src_ext and first_extent(dst) == src_ext:
                    continue                                 # (already sharing)
                n, problem = dedupe_pair(src, dst, size)
                if problem:
                    out["problems"].append({"path": rel, "problem": problem})
                    if "can't deduplicate" in problem:
                        break
                if n:
                    out["files"] += 1
                    out["freed"] += n
            finally:
                os.close(dst)
    finally:
        os.close(src)
    return out


# ---------- running it ----------

def _shares() -> list[dict]:
    return [s for s in shares_mod.load() if os.path.isdir(s.get("path", ""))
            and not s.get("converting") and (not s.get("encrypted") or shares_mod.unlocked(s))]


def _share(name: str) -> dict:
    s = next((x for x in _shares() if x["name"] == name), None)
    if not s:
        raise HTTPException(404, "no such shared folder (or it's locked)")
    return s


def fs_type(path: str) -> str:
    if DEV:
        return "btrfs"
    r = subprocess.run(["stat", "-f", "-c", "%T", path], capture_output=True, text=True)
    return r.stdout.strip()


def _unit_active(unit: str) -> bool:
    if DEV:
        return any(t.name == unit and t.is_alive() for t in threading.enumerate())
    r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
    return r.stdout.strip() in ("active", "activating")


def _launch(unit: str, args: list[str]) -> None:
    if DEV:
        threading.Thread(target=main, args=(args,), name=unit, daemon=True).start()
        return
    run(["systemd-run", f"--unit={unit}", "--collect", "--property=Nice=15", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.space", *args])


def do_scan(names: list[str]) -> None:
    os.makedirs(DIR, exist_ok=True)
    todo = [s for s in _shares() if s["name"] in names] if names else _shares()
    for i, s in enumerate(todo):
        started = int(time.time())

        def progress(p, s=s, i=i, started=started):
            _write(STATUS, {"state": "running", "share": s["name"], "n": i + 1, "of": len(todo), **p, "started": started})
        progress({"phase": "scanning", "files": 0, "bytes": 0})
        try:
            res = scan_folder(s["path"], progress)
            res["share"] = s["name"]
            res["fs"] = fs_type(s["path"])
            _write(result_path(s["name"]), res)
        except Exception as e:  # noqa: BLE001
            _write(result_path(s["name"]), {**_read(result_path(s["name"]), {}), "error": str(e),
                                                  "share": s["name"], "failed_at": int(time.time())})
    _write(STATUS, {"state": "done", "finished": int(time.time())})


def snapshot_count(share: dict) -> int:
    """Snapshots (the shield's rolling ones too) still hold the blocks a clean-up lets go of: the space only comes
    back when they're gone."""
    try:
        from . import snapshots
        return len(snapshots.list_snaps(share, shield=True)) if snapshots.supported(share) else 0
    except Exception:  # noqa: BLE001
        return 0


def do_dedupe(share: str, ids: list[str]) -> None:
    s = _share(share)
    res = _read(result_path(share), {})
    groups = [g for g in res.get("duplicates", {}).get("groups", []) if g["id"] in ids]
    st = {"state": "running", "share": share, "groups": len(groups), "done": 0, "freed": 0, "files": 0,
          "problems": [], "started": int(time.time()), "snapshots": snapshot_count(s)}
    _write(DEDUPE_STATUS, st)
    for g in groups:
        r = dedupe_group(s["path"], g["files"])
        st["done"] += 1
        st["freed"] += r["freed"]
        st["files"] += r["files"]
        st["problems"] += r["problems"][:20]
        if not r["problems"]:
            g["already_shared"] = g["copies"] - 1
            g["reclaim"] = 0
            g["deduped"] = int(time.time())
        _write(DEDUPE_STATUS, st)
    res.setdefault("duplicates", {})["reclaim"] = sum(g["reclaim"] for g in res.get("duplicates", {}).get("groups", []))
    _write(result_path(share), res)
    _write(DEDUPE_STATUS, {**st, "state": "done", "finished": int(time.time())})


def main(argv: list[str]) -> None:
    if argv[:1] == ["scan"]:
        do_scan(argv[1:])
    elif argv[:1] == ["dedupe"]:
        do_dedupe(argv[1], argv[2:])


# ---------- API ----------

@router.get("")
def overview(_=Depends(require_admin)):
    out = []
    for s in _shares():
        r = _read(result_path(s["name"]), None)
        out.append({"share": s["name"], "scanned": (r or {}).get("finished"), "total": (r or {}).get("total"),
                    "files": (r or {}).get("files"), "reclaim": ((r or {}).get("duplicates") or {}).get("reclaim"),
                    "error": (r or {}).get("error")})
    status = _read(STATUS, {})
    if status.get("state") == "running" and not _unit_active(UNIT):
        status = {"state": "stopped"}
    dd = _read(DEDUPE_STATUS, {})
    if dd.get("state") == "running" and not _unit_active(DEDUPE_UNIT):
        dd["state"] = "stopped"
    return {"shares": out, "status": status, "dedupe": dd}


class ScanReq(BaseModel):
    shares: list[str] = []


@router.post("/scan")
def scan(body: ScanReq, _=Depends(require_admin)):
    if _unit_active(UNIT):
        raise HTTPException(409, "a scan is already running")
    if _unit_active(DEDUPE_UNIT):
        raise HTTPException(409, "wait until deduplicating is done (its results would be overwritten)")
    for n in body.shares:
        _share(n)
    _write(STATUS, {"state": "running", "phase": "starting", "files": 0, "bytes": 0, "started": int(time.time())})
    _launch(UNIT, ["scan", *body.shares])
    return {"ok": True}


@router.post("/stop")
def stop(_=Depends(require_admin)):
    if not DEV and _unit_active(UNIT):
        run(["systemctl", "stop", UNIT], check=False)
    _write(STATUS, {"state": "stopped", "finished": int(time.time())})
    return {"ok": True}


@router.get("/{share}")
def get_result(share: str, _=Depends(require_admin)):
    s = _share(share)
    r = _read(result_path(share), None)
    if not r:
        raise HTTPException(404, "not scanned yet")
    return {**r, "snapshots": snapshot_count(s)}


class DedupeReq(BaseModel):
    groups: list[str]


@router.post("/{share}/dedupe")
def dedupe(share: str, body: DedupeReq, _=Depends(require_admin)):
    s = _share(share)
    if fs_type(s["path"]) not in ("btrfs", "xfs"):
        raise HTTPException(400, "deduplicating needs a Btrfs volume - you can still delete the extra copies")
    if _unit_active(DEDUPE_UNIT):
        raise HTTPException(409, "already deduplicating")
    if _unit_active(UNIT):
        raise HTTPException(409, "wait until the scan is done")
    if not body.groups:
        raise HTTPException(400, "nothing selected")
    _write(DEDUPE_STATUS, {"state": "running", "share": share, "groups": len(body.groups), "done": 0, "freed": 0,
                               "started": int(time.time())})
    _launch(DEDUPE_UNIT, ["dedupe", share, *body.groups])
    return {"ok": True}


class DeleteReq(BaseModel):
    paths: list[str]


@router.post("/{share}/delete")
def delete_copies(share: str, body: DeleteReq, user=Depends(require_admin)):
    """Delete extra copies (into the recycle bin when it's on). Every path must be one of a duplicate group,
    and at least one copy of every group is always kept."""
    from . import files
    s = _share(share)
    res = _read(result_path(share), {})
    groups = res.get("duplicates", {}).get("groups", [])
    want = set(body.paths)
    known = {f for g in groups for f in g["files"]}
    if not want or not want <= known:
        raise HTTPException(400, "only files from the duplicates list can be deleted here")
    for g in groups:
        if set(g["files"]) <= want:
            raise HTTPException(400, "keep at least one copy of every file")
    changed = still_identical(s["path"], groups, want)     # (the scan may be weeks old: check before deleting)
    if changed:
        raise HTTPException(409, "these files changed since the scan, so they may not be copies any more - scan "
                                 "again first: " + ", ".join(changed[:5]) + (" …" if len(changed) > 5 else ""))
    files.delete(files.Paths(paths=[f"{s['name']}/{p}" for p in sorted(want)]), user=user)
    for g in groups:
        g["files"] = [f for f in g["files"] if f not in want]
        n = len(g["files"])
        g["copies"] = n
        g["already_shared"] = min(g.get("already_shared", 0), max(n - 1, 0))
        g["reclaim"] = g["size"] * max(n - 1 - g["already_shared"], 0)
    res["duplicates"]["groups"] = [g for g in groups if g["copies"] >= 2]
    res["duplicates"]["count"] = len(res["duplicates"]["groups"])
    res["duplicates"]["reclaim"] = sum(g["reclaim"] for g in res["duplicates"]["groups"])
    _write(result_path(share), res)
    return {"ok": True, "deleted": len(want), "snapshots": snapshot_count(s)}


if __name__ == "__main__":
    main(sys.argv[1:])
