"""File Station: extract archives (ZIP, 7z, ISO, RAR*, tar, tar.gz/.bz2/.xz) into a shared folder, and
compress files and folders into a .zip, .7z or .tar.gz.

How it stays safe:
  - the archive is opened once, without following links, and the user must be allowed to read it; 7-Zip and
    tarfile read that open file (/dev/fd/N), so swapping the path for a link afterwards changes nothing
  - the list of entries is checked first: absolute paths and ".." are refused, and the unpacked size must fit
    in the free space (with a margin) - an archive bomb stops before it starts
  - unpacking happens in a root-only work folder outside every shared folder (<pool>/.cynthology-work/extract),
    never inside the destination, where a share user could swap folders for links while it runs
  - links, devices and pipes from the archive are dropped, setuid/setgid bits never survive; the result is
    copied into the destination as the signed-in user's (on Btrfs the copy shares the blocks: no second copy)
  - nothing existing is overwritten: names that are taken get " (2)", " (3)"...

Compressing works the other way round: the chosen items are first copied (on Btrfs: sharing the blocks, so
instantly and without using space) into the root-only work folder, walking open folders without following links
and leaving out links, devices and hidden items - 7-Zip then only ever sees that private copy, never the shared
folder a user could be changing underneath it. The archive is copied into the destination under a free name.

* RAR needs Debian's non-free 7zip-rar; without it RAR archives report that they can't be opened.
"""
import os
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import safepath
from .files import FILES_USER, _owner_ids, resolve
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/files/extract", tags=["files"])
SEVEN = ("zip", "7z", "iso", "rar", "cab", "wim", "img", "dmg", "jar", "apk", "lzh", "arj", "cpio", "rpm", "deb")
TARS = ("tar", "tar.gz", "tgz", "tar.bz2", "tbz2", "tar.xz", "txz")
MARGIN = 1 << 30                 # (leave at least 1 GiB free)
MAX_JOBS_PER_USER = 2
JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def kind(name: str) -> tuple[str, str] | None:
    """("7z" | "tar", format) for an archive name, None for anything else (pure; unit tested)."""
    n = name.lower()
    for ext in TARS:
        if n.endswith("." + ext):
            return "tar", ext
    ext = n.rsplit(".", 1)[-1] if "." in n else ""
    return ("7z", ext) if ext in SEVEN else None


def stem(name: str) -> str:
    """The folder name for 'extract to a folder': the name without its archive extension(s)."""
    n = name
    for ext in TARS + SEVEN:
        if n.lower().endswith("." + ext):
            n = n[: -len(ext) - 1]
            break
    return n.strip() or "extracted"


def bad_member(path: str) -> bool:
    p = path.replace("\\", "/")
    return p.startswith("/") or bool(re.match(r"^[A-Za-z]:", p)) or ".." in p.split("/")


def parse_7z_list(out: str) -> tuple[list[str], int]:
    """`7z l -slt -ba` -> (paths, unpacked bytes) (pure; unit tested)."""
    paths, total = [], 0
    for ln in out.splitlines():
        if ln.startswith("Path = "):
            paths.append(ln[7:])
        elif ln.startswith("Size = "):
            try:
                total += int(ln[7:] or 0)
            except ValueError:
                pass
    return paths, total


def _seven() -> str | None:
    return shutil.which("7z") or shutil.which("7zz")


def _work_base(dest_real: str) -> str:
    """<pool>/.cynthology-work/extract: root-only, on the same pool as the destination."""
    if DEV:
        base = os.path.join(STATE_DIR, "extract-work")
    else:
        from .storage import load_pools
        mounts = sorted((p.get("mount") or "" for p in load_pools()), key=len, reverse=True)
        mount = next((m for m in mounts if m and dest_real.startswith(m.rstrip("/") + "/")), None)
        if not mount:
            raise HTTPException(400, "the destination isn't on a storage pool")
        top = os.path.join(mount, ".cynthology-work")
        os.makedirs(top, mode=0o700, exist_ok=True)
        st = os.lstat(top)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0:
            raise HTTPException(500, f"{top} isn't a folder of the system")
        os.chmod(top, 0o700)
        base = os.path.join(top, "extract")
    os.makedirs(base, mode=0o700, exist_ok=True)
    return base


def _free(path: str) -> int:
    s = os.statvfs(path)
    return s.f_bavail * s.f_frsize


def _clean(root: str) -> int:
    """Drop links, devices, pipes and sockets; strip setuid/setgid/sticky. Returns how many were dropped."""
    dropped = 0
    for dp, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for n in dirs + files:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            if stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode):
                os.chmod(p, (stat.S_IMODE(st.st_mode) & 0o777) | (0o700 if stat.S_ISDIR(st.st_mode) else 0o600))
            else:
                os.unlink(p)
                dropped += 1
        dirs[:] = [d for d in dirs if os.path.isdir(os.path.join(dp, d)) and not os.path.islink(os.path.join(dp, d))]
    return dropped


def _unique(dfd: int, name: str) -> str:
    """The first free one of name, "name (2)"... right now (only a suggestion: publish() makes it certain)."""
    for cand in safepath.names(name):
        if safepath.lstat_at(dfd, cand) is None:
            return cand
    raise HTTPException(409, f"too many items called {name}")


def _typ(fmt: str) -> list[str]:
    """7-Zip reads /dev/fd/N (no file name to go by): name the type when the extension says it."""
    return [f"-t{fmt}"] if fmt in ("zip", "7z", "iso", "rar", "cab", "wim") else []


PCT = re.compile(r"(\d{1,3})%")


def _watch(job: dict, p, path: str, floor: int) -> threading.Thread:
    """Kill 7-Zip when the pool's free space falls to floor: an archive that unpacks to more than its listing
    said (or whose sizes it doesn't list at all) never fills the pool."""
    def run():
        while p.poll() is None:
            try:
                if _free(path) < floor:
                    job["overflow"] = True
                    p.kill()
                    return
            except OSError:
                pass
            time.sleep(0.1)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _seven_run(job: dict, cmd: list[str], password: str | None, cwd: str | None, pass_fds=(), watch: str | None = None,
               base: int = 0, span: int = 100) -> tuple[int, str]:
    """Run 7-Zip with progress into job["percent"] (base..base+span). The password goes in through 7-Zip's
    prompt on stdin, never on the command line (where every local process could read it); stderr goes to a
    file, so a flood of messages can't stall it."""
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.PIPE, pass_fds=pass_fds)
        job["proc"] = p
        try:
            p.stdin.write((password or "").encode() + b"\n")
            p.stdin.close()
        except OSError:
            pass                                  # (no prompt: 7-Zip may already be done or not read it)
        if watch:
            _watch(job, p, watch, MARGIN // 2)
        buf = b""
        while True:
            c = p.stdout.read(256)
            if not c:
                break
            buf = (buf + c)[-512:]
            m = PCT.findall(buf.decode("ascii", "replace"))
            if m:
                job["percent"] = max(job.get("percent", 0), min(99, base + int(m[-1]) * span // 100))
        p.wait()
        if watch:
            try:
                if _free(watch) < MARGIN // 2:            # (went past the floor between two looks)
                    job["overflow"] = True
            except OSError:
                pass
        err.seek(0)
        return p.returncode, err.read(1 << 20).decode("utf-8", "replace")


def _password_error(err: str, password: str) -> bool:
    return any(x in err for x in ("Wrong password", "Can not open encrypted archive", "Break signaled")) or "encrypted" in err.lower()


def _run_7z(job: dict, fd: int, fmt: str, out: str, password: str) -> None:
    cmd = [_seven(), "x", *_typ(fmt), "-y", "-bsp1", "-bso0", "-bb0", f"-o{out}", "--", f"/dev/fd/{fd}"]
    rc, err = _seven_run(job, cmd, password, None, pass_fds=(fd,), watch=out)
    if job.get("overflow"):
        raise HTTPException(507, "stopped: the archive unpacks to more than the free space (it didn't say how big it is)")
    if job.get("cancel"):
        raise HTTPException(499, "stopped")
    errs = [ln for ln in err.splitlines() if "ERROR" in ln]
    if rc == 2 and errs and all("Dangerous link" in ln for ln in errs):
        job["links_refused"] = len(errs)          # (7-Zip itself refused links pointing outside: fine)
        return
    if rc != 0:
        if _password_error(err, password):
            raise HTTPException(401, "this archive is protected by a password" + (" - the password is wrong" if password else ""))
        if "Can not open the file as archive" in err or "Unsupported" in err:
            raise HTTPException(400, "this archive type can't be opened here" +
                                (" (RAR needs the optional 7zip-rar package)" if fmt == "rar" else ""))
        raise HTTPException(500, (err.strip().splitlines() or [f"7-Zip exit {rc}"])[-1][:300])


def _list_7z(fd: int, fmt: str, password: str) -> tuple[list[str], int]:
    r = subprocess.run([_seven(), "l", "-slt", "-ba", *_typ(fmt), "--", f"/dev/fd/{fd}"], capture_output=True, text=True,
                       errors="replace", input=(password or "") + "\n", pass_fds=(fd,), timeout=600)
    if r.returncode != 0:
        if _password_error(r.stderr, password):
            raise HTTPException(401, "this archive is protected by a password" + (" - the password is wrong" if password else ""))
        raise HTTPException(400, "this archive can't be opened" + (" (RAR needs the optional 7zip-rar package)" if fmt == "rar" else "") +
                            ": " + ((r.stderr.strip().splitlines() or ["unknown error"])[-1])[:200])
    return parse_7z_list(r.stdout)


MAX_ENTRIES = 500_000                 # (more than this in one archive: refused, not read into memory)


def _tar_members(tf: tarfile.TarFile) -> tuple[list[str], int, int]:
    """-> (the paths that would leave the folder, total size, entries). Streamed: tarfile's own list of
    members is emptied as it goes, so an archive of millions of tiny entries can't fill the memory."""
    bad, total, count = [], 0, 0
    for m in tf:
        count += 1
        if count > MAX_ENTRIES:
            raise HTTPException(400, f"refused: the archive has more than {MAX_ENTRIES:,} entries")
        if bad_member(m.name) and len(bad) < 5:
            bad.append(m.name)
        if m.isfile():
            total += m.size
        tf.members = []
    return bad, total, count


def _work(job: dict, user: dict, fd: int, kind_: tuple[str, str], dest: str, droot: str, folder: str | None, password: str) -> None:
    stage = None
    try:
        # 1. look before unpacking
        if kind_[0] == "7z":
            if not _seven():
                raise HTTPException(500, "7-Zip isn't installed (apt install 7zip)")
            names, total = _list_7z(fd, kind_[1], password)
            bad, count = [n for n in names if bad_member(n)], len(names)
        else:
            with tarfile.open(fileobj=os.fdopen(os.dup(fd), "rb"), mode="r:*") as tf:
                bad, total, count = _tar_members(tf)
        if bad:
            raise HTTPException(400, f"refused: the archive contains paths that leave the folder ({bad[0][:120]})")
        job.update(total=total, files=count)
        base = _work_base(droot)
        need = total * (1 if _fstype(base) == "btrfs" else 2) + MARGIN   # (Btrfs: the copy into place shares the blocks)
        if need > _free(base):
            raise HTTPException(507, f"not enough free space: unpacked it needs {total / 1e9:.1f} GB")
        # 2. unpack where nobody else can reach
        stage = os.path.join(base, secrets.token_hex(8))
        os.mkdir(stage, 0o700)
        if kind_[0] == "7z":
            _run_7z(job, fd, kind_[1], stage, password)
        else:
            os.lseek(fd, 0, 0)
            with tarfile.open(fileobj=os.fdopen(os.dup(fd), "rb"), mode="r:*") as tf:
                done = 0
                for m in tf:
                    if job.get("cancel"):
                        raise HTTPException(499, "stopped")
                    if not (m.isfile() or m.isdir()):
                        continue                             # (links, devices: never)
                    if _free(stage) < MARGIN // 2:
                        raise HTTPException(507, "stopped: the archive unpacks to more than the free space")
                    tf.extract(m, stage, filter="data")
                    tf.members = []                          # (don't keep every entry in memory)
                    done += m.size
                    job["percent"] = min(99, int(done * 100 / total)) if total else 50
        if job.get("cancel"):
            raise HTTPException(499, "stopped")
        dropped = _clean(stage)
        # 3. into the destination, as the user's: built under a hidden name, then given its real name without
        #    ever replacing anything (whatever appears there meanwhile); a failure removes only the hidden part
        job["state"] = "copying"

        def stop_check(_n):
            if job.get("cancel"):
                raise HTTPException(499, "stopped")
        ids = _owner_ids(user)
        made = []
        dfd = safepath.open_dir(droot, dest)
        tmp = safepath.tmp_name("extract")
        try:
            os.mkdir(tmp, 0o700, dir_fd=dfd)
            tfd = os.open(tmp, safepath.DIR_FLAGS, dir_fd=dfd)
            sfd = os.open(stage, safepath.DIR_FLAGS)
            try:
                for n in sorted(os.listdir(sfd)):
                    safepath.copy_at(sfd, n, tfd, n, owner=ids, progress=stop_check)
                if folder is not None:
                    os.fchmod(tfd, 0o755)
                    if ids:
                        os.fchown(tfd, *ids)
                    folder = safepath.publish(dfd, tmp, dfd, folder)
                else:
                    for n in sorted(os.listdir(tfd)):
                        made.append(safepath.publish(tfd, n, dfd, n))
            finally:
                os.close(sfd)
                os.close(tfd)
        except BaseException:
            safepath._discard(dfd, tmp)
            raise
        finally:
            if folder is None:
                safepath._discard(dfd, tmp)            # (emptied by now: everything has its real name)
            os.close(dfd)
        job.update(state="done", percent=100, folder=folder, made=made[:50], dropped=dropped, finished=int(time.time()))
    except HTTPException as e:
        job.update(state="failed", error=str(e.detail), code=e.status_code, finished=int(time.time()))
    except Exception as e:  # noqa: BLE001
        job.update(state="failed", error=str(e)[:300], finished=int(time.time()))
    finally:
        os.close(fd)
        job.pop("proc", None)
        if stage:
            shutil.rmtree(stage, ignore_errors=True)


ACTIVE = ("checking", "extracting", "copying", "preparing", "compressing", "moving")


def _prune(now: float | None = None) -> None:
    """Forget jobs that finished over an hour ago (call with _LOCK held)."""
    now = now or time.time()
    for k in [k for k, j in JOBS.items() if j.get("finished") and now - j["finished"] > 3600]:
        JOBS.pop(k, None)


def _active(user: dict, transfers: bool = False) -> list[dict]:
    """The user's running jobs: extractions and compressions, or with transfers=True also copies and moves."""
    return [j for j in JOBS.values() if j["user"] == user["user"] and j["state"] in ACTIVE
            and (transfers or j.get("kind") != "transfer")]


class Extract(BaseModel):
    path: str                                  # the archive
    dest: str | None = None                    # folder to extract into (default: the archive's folder)
    folder: bool = True                        # into a new folder named after the archive
    password: str = Field("", max_length=512, pattern=r"^[^\r\n]*$")


@router.post("")
def start(body: Extract, user=Depends(FILES_USER)):
    share, full = resolve(user, body.path, entry=True)
    k = kind(os.path.basename(full))
    if not k:
        raise HTTPException(400, "not an archive this can extract (zip, 7z, iso, rar, tar, tar.gz, tar.bz2, tar.xz)")
    dest_path = body.dest if body.dest is not None else body.path.rstrip("/").rsplit("/", 1)[0]
    dshare, dest = resolve(user, dest_path, write=True)
    droot = os.path.realpath(dshare["path"])
    if not os.path.isdir(dest):
        raise HTTPException(400, "the destination is not a folder")
    with _LOCK:
        mine = _active(user)
        if len(mine) >= MAX_JOBS_PER_USER:
            raise HTTPException(429, "wait for your other extractions or compressions to finish")
    pfd, name = safepath.open_parent(share["path"], full)
    try:
        # (non-blocking: a FIFO named like an archive must not hang this request)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=pfd)
    except OSError:
        raise HTTPException(404, "the archive is gone or isn't a file")
    finally:
        os.close(pfd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HTTPException(400, "not a file")
    os.set_blocking(fd, True)
    os.set_inheritable(fd, True)
    jid = secrets.token_hex(8)
    job = {"id": jid, "user": user["user"], "kind": "extract", "name": name, "state": "extracting", "percent": 0, "started": int(time.time())}
    with _LOCK:
        _prune()
        JOBS[jid] = job
    threading.Thread(target=_work, args=(job, user, fd, k, dest, droot, stem(name) if body.folder else None, body.password),
                     daemon=True).start()
    return {"id": jid}


def _public(j: dict) -> dict:
    return {k: v for k, v in j.items() if k not in ("proc", "user", "cancel")}


@router.get("/{jid}")
def status(jid: str, user=Depends(FILES_USER)):
    j = JOBS.get(jid)
    if not j or j["user"] != user["user"]:
        raise HTTPException(404, "no such job")
    return _public(j)


@router.post("/{jid}/stop")
def stop(jid: str, user=Depends(FILES_USER)):
    j = JOBS.get(jid)
    if not j or j["user"] != user["user"]:
        raise HTTPException(404, "no such job")
    j["cancel"] = True
    p = j.get("proc")
    if p:
        p.terminate()
    return {"ok": True}


# ---------- compressing ----------

crouter = APIRouter(prefix="/api/files/compress", tags=["files"])
FORMATS = ("zip", "7z", "tar.gz")
MAX_ITEMS = 1000


def archive_name(name: str, fmt: str) -> str:
    """A safe file name for the new archive (pure; unit tested)."""
    n = re.sub(r"[/\\\x00-\x1f]", "_", (name or "").strip())[:200].strip()
    if n.lower().endswith("." + fmt):
        n = n[: -len(fmt) - 1]
    n = n.lstrip(".").strip() or "archive"
    return f"{n}.{fmt}"


def _fstype(path: str) -> str:
    best, typ = "", ""
    try:
        with open("/proc/self/mounts") as f:
            for ln in f:
                parts = ln.split()
                if len(parts) < 3:
                    continue
                m = parts[1].replace("\\040", " ")
                if (path == m or path.startswith(m.rstrip("/") + "/")) and len(m) > len(best):
                    best, typ = m, parts[2]
    except OSError:
        pass
    return typ


def _measure(pfd: int, name: str) -> tuple[int, int]:
    """(bytes, items) of what _stage_copy would copy."""
    st = safepath.lstat_at(pfd, name)
    if st is None:
        return 0, 0
    if stat.S_ISREG(st.st_mode):
        return st.st_size, 1
    if not stat.S_ISDIR(st.st_mode):
        return 0, 0
    total, count = 0, 1
    top = os.open(name, safepath.DIR_FLAGS, dir_fd=pfd)
    try:
        for _dp, dirs, fnames, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
            dirs[:] = [d for d in dirs if not _hidden(d)]
            count += len(dirs)
            for f in fnames:
                if _hidden(f):
                    continue
                fst = safepath.lstat_at(dfd, f)
                if fst and stat.S_ISREG(fst.st_mode):
                    total += fst.st_size
                    count += 1
    finally:
        os.close(top)
    return total, count


def _hidden(n: str) -> bool:
    return n.startswith(".") or n in ("#recycle", "@eaDir")


def _stage_copy(job: dict, sfd: int, name: str, dfd: int) -> None:
    """Copy one item into the work folder: files and folders only (no links, devices, hidden items), every
    folder opened relative to its parent without following links."""
    if job.get("cancel"):
        raise HTTPException(499, "stopped")
    st = safepath.lstat_at(sfd, name)
    if st is None:
        return
    if stat.S_ISREG(st.st_mode):
        safepath._copy_file(sfd, name, dfd, name, st)
        job["done"] = job.get("done", 0) + st.st_size
        if job.get("total"):
            job["percent"] = min(20, int(job["done"] * 20 / job["total"]))
    elif stat.S_ISDIR(st.st_mode):
        os.mkdir(name, 0o700, dir_fd=dfd)
        s2 = os.open(name, safepath.DIR_FLAGS, dir_fd=sfd)
        try:
            d2 = os.open(name, safepath.DIR_FLAGS, dir_fd=dfd)
            try:
                for n in sorted(os.listdir(s2)):
                    if not _hidden(n):
                        _stage_copy(job, s2, n, d2)
                os.utime(d2, ns=(st.st_atime_ns, st.st_mtime_ns))
            finally:
                os.close(d2)
        finally:
            os.close(s2)


def _run_7z_add(job: dict, fmt: str, src: str, out: str, names: list[str], password: str) -> None:
    cmd = [_seven(), "a", f"-t{fmt}", "-bsp1", "-bso0", "-bb0", "-mx=5", "-spd"]   # (-spd + "./": names are never wildcards or @lists)
    if fmt == "zip":
        cmd += ["-mcu=on"]
    if password:                                  # (-p alone: 7-Zip asks, and gets it on stdin - not on the command line)
        cmd += ["-p"] + (["-mem=AES256"] if fmt == "zip" else ["-mhe=on"])
    cmd += ["--", out] + ["./" + n for n in names]
    rc, err = _seven_run(job, cmd, password, src, watch=src, base=20, span=79)
    if job.get("overflow"):
        raise HTTPException(507, "stopped: the pool is almost full")
    if job.get("cancel"):
        raise HTTPException(499, "stopped")
    if rc != 0:
        raise HTTPException(500, (err.strip().splitlines() or [f"7-Zip exit {rc}"])[-1][:300])


def _tar_gz(job: dict, src: str, out: str, names: list[str]) -> None:
    def info(path: str, arc: str) -> tarfile.TarInfo:
        ti = tarfile.TarInfo(arc)
        st = os.lstat(path)
        ti.mtime = int(st.st_mtime)
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        if stat.S_ISDIR(st.st_mode):
            ti.type, ti.mode = tarfile.DIRTYPE, 0o755
        else:
            ti.size, ti.mode = st.st_size, 0o644 | (0o111 if st.st_mode & 0o100 else 0)
        return ti
    total, done = job.get("total") or 0, 0

    def add(rel: str, f=None):
        nonlocal done
        if job.get("cancel"):
            raise HTTPException(499, "stopped")
        full = os.path.join(src, rel)
        if f is None:
            tf.addfile(info(full, rel))
            return
        with open(full, "rb") as fh:
            tf.addfile(info(full, rel), fh)
        done += os.path.getsize(full)
        if total:
            job["percent"] = min(99, 20 + done * 79 // total)

    with tarfile.open(out, "w:gz", compresslevel=6, format=tarfile.PAX_FORMAT) as tf:
        for top in names:
            if os.path.isfile(os.path.join(src, top)):
                add(top, True)
                continue
            for dp, dirs, fnames in os.walk(os.path.join(src, top)):
                dirs.sort()
                rel = os.path.relpath(dp, src)
                add(rel)
                for n in sorted(fnames):
                    add(os.path.join(rel, n), True)


def _cwork(job: dict, user: dict, sroot: str, parent: str, names: list[str], dest: str, droot: str,
           fname: str, fmt: str, password: str) -> None:
    stage = None
    try:
        pfd = safepath.open_dir(sroot, parent)
        try:
            total = count = 0
            for n in names:
                b, c = _measure(pfd, n)
                total, count = total + b, count + c
            job.update(total=total, files=count)
            base = _work_base(os.path.realpath(parent))
            need = total * (1 if _fstype(base) == "btrfs" else 2) + MARGIN   # (the archive is at most about as big)
            if need > _free(base):
                raise HTTPException(507, f"not enough free space: this needs up to {total / 1e9:.1f} GB while compressing")
            stage = os.path.join(base, secrets.token_hex(8))
            os.mkdir(stage, 0o700)
            os.mkdir(os.path.join(stage, "in"), 0o700)
            os.mkdir(os.path.join(stage, "out"), 0o700)
            ifd = os.open(os.path.join(stage, "in"), safepath.DIR_FLAGS)
            try:
                for n in names:
                    _stage_copy(job, pfd, n, ifd)
            finally:
                os.close(ifd)
        finally:
            os.close(pfd)
        job.update(state="compressing", percent=max(job.get("percent", 0), 20))
        out = os.path.join(stage, "out", "archive." + fmt)
        if fmt == "tar.gz":
            _tar_gz(job, os.path.join(stage, "in"), out, names)
        else:
            if not _seven():
                raise HTTPException(500, "7-Zip isn't installed (apt install 7zip)")
            _run_7z_add(job, fmt, os.path.join(stage, "in"), out, names, password)
        size = os.path.getsize(out)
        job["state"] = "copying"
        dfd = safepath.open_dir(droot, dest)
        try:
            if os.statvfs(dest).f_fsid != os.statvfs(stage).f_fsid and size + MARGIN > _free(dest):
                raise HTTPException(507, f"not enough free space in the destination for the {size / 1e9:.1f} GB archive")
            ofd = os.open(os.path.join(stage, "out"), safepath.DIR_FLAGS)
            try:                  # (built under a hidden name, then a free real name: never replaces anything)
                target = safepath.copy_into(ofd, "archive." + fmt, dfd, fname, owner=_owner_ids(user))
            finally:
                os.close(ofd)
        finally:
            os.close(dfd)
        job.update(state="done", percent=100, name=target, size=size, finished=int(time.time()))
    except HTTPException as e:
        job.update(state="failed", error=str(e.detail), code=e.status_code, finished=int(time.time()))
    except Exception as e:  # noqa: BLE001
        job.update(state="failed", error=str(e)[:300], finished=int(time.time()))
    finally:
        job.pop("proc", None)
        if stage:
            shutil.rmtree(stage, ignore_errors=True)


class Compress(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=MAX_ITEMS)   # items in one folder
    dest: str | None = None                    # where the archive goes (default: that folder)
    name: str = Field("", max_length=255)      # without extension (default: the item's or the folder's name)
    format: str = "zip"
    password: str = Field("", max_length=512, pattern=r"^[^\r\n]*$")


@crouter.post("")
def compress(body: Compress, user=Depends(FILES_USER)):
    if body.format not in FORMATS:
        raise HTTPException(400, "format must be zip, 7z or tar.gz")
    if body.password and body.format == "tar.gz":
        raise HTTPException(400, "a .tar.gz can't have a password - choose .zip or .7z")
    found = [resolve(user, p, entry=True) for p in body.paths]
    parents = {os.path.dirname(f) for _, f in found}
    roots = {os.path.realpath(sh["path"]) for sh, _ in found}
    if len(parents) != 1 or len(roots) != 1:
        raise HTTPException(400, "choose items that are in the same folder")
    parent, sroot = parents.pop(), roots.pop()
    names = sorted({os.path.basename(f) for _, f in found})
    if any(n in ("", ".", "..") for n in names) or parent == os.path.dirname(sroot):
        raise HTTPException(400, "choose items inside a shared folder")
    first = body.paths[0].rstrip("/")
    dest_path = body.dest if body.dest is not None else first.rsplit("/", 1)[0]
    dshare, dest = resolve(user, dest_path, write=True)
    droot = os.path.realpath(dshare["path"])
    if not os.path.isdir(dest):
        raise HTTPException(400, "the destination is not a folder")
    default = (os.path.splitext(names[0])[0] or names[0] if os.path.isfile(os.path.join(parent, names[0])) else names[0]) if len(names) == 1 \
        else (os.path.basename(parent) or "archive")
    fname = archive_name(body.name or default, body.format)
    with _LOCK:
        _prune()
        if len(_active(user)) >= MAX_JOBS_PER_USER:
            raise HTTPException(429, "wait for your other extractions or compressions to finish")
        jid = secrets.token_hex(8)
        job = {"id": jid, "user": user["user"], "kind": "compress", "name": fname, "state": "preparing", "percent": 0,
               "started": int(time.time())}
        JOBS[jid] = job
    threading.Thread(target=_cwork, args=(job, user, sroot, parent, names, dest, droot, fname, body.format, body.password),
                     daemon=True).start()
    return {"id": jid}


@crouter.get("/{jid}")
def cstatus(jid: str, user=Depends(FILES_USER)):
    return status(jid, user)


@crouter.post("/{jid}/stop")
def cstop(jid: str, user=Depends(FILES_USER)):
    return stop(jid, user)
