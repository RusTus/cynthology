"""File Station: extract archives (ZIP, 7z, ISO, RAR*, tar, tar.gz/.bz2/.xz) into a shared folder.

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

* RAR needs Debian's non-free 7zip-rar; without it RAR archives report that they can't be opened.
"""
import os
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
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
    if safepath.lstat_at(dfd, name) is None:
        return name
    base, ext = (name, "") if "." not in name[1:] else (name.rsplit(".", 1)[0], "." + name.rsplit(".", 1)[1])
    for i in range(2, 1000):
        cand = f"{base} ({i}){ext}"
        if safepath.lstat_at(dfd, cand) is None:
            return cand
    raise HTTPException(409, f"too many items called {name}")


def _typ(fmt: str) -> list[str]:
    """7-Zip reads /dev/fd/N (no file name to go by): name the type when the extension says it."""
    return [f"-t{fmt}"] if fmt in ("zip", "7z", "iso", "rar", "cab", "wim") else []


PCT = re.compile(r"(\d{1,3})%")


def _run_7z(job: dict, fd: int, fmt: str, out: str, password: str) -> None:
    cmd = [_seven(), "x", *_typ(fmt), "-y", "-bsp1", "-bso0", "-bb0", f"-o{out}", "-p" + password, "--", f"/dev/fd/{fd}"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, pass_fds=(fd,))
    job["proc"] = p
    buf = b""
    while True:
        c = p.stdout.read(256)
        if not c:
            break
        buf = (buf + c)[-512:]
        m = PCT.findall(buf.decode("ascii", "replace"))
        if m:
            job["percent"] = min(99, int(m[-1]))
    err = p.stderr.read().decode("utf-8", "replace")
    p.wait()
    errs = [ln for ln in err.splitlines() if "ERROR" in ln]
    if p.returncode == 2 and errs and all("Dangerous link" in ln for ln in errs):
        job["links_refused"] = len(errs)          # (7-Zip itself refused links pointing outside: fine)
        return
    if p.returncode != 0:
        if "Wrong password" in err or "Can not open encrypted archive" in err or "encrypted" in err.lower():
            raise HTTPException(401, "this archive is protected by a password" + (" - the password is wrong" if password else ""))
        if "Can not open the file as archive" in err or "Unsupported" in err:
            raise HTTPException(400, "this archive type can't be opened here" +
                                (" (RAR needs the optional 7zip-rar package)" if fmt == "rar" else ""))
        raise HTTPException(500, (err.strip().splitlines() or [f"7-Zip exit {p.returncode}"])[-1][:300])


def _list_7z(fd: int, fmt: str, password: str) -> tuple[list[str], int]:
    r = subprocess.run([_seven(), "l", "-slt", "-ba", *_typ(fmt),
                        "-p" + password, "--", f"/dev/fd/{fd}"], capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL, pass_fds=(fd,), timeout=600)
    if r.returncode != 0:
        if "encrypted" in r.stderr.lower() or "Wrong password" in r.stderr:
            raise HTTPException(401, "this archive is protected by a password" + (" - the password is wrong" if password else ""))
        raise HTTPException(400, "this archive can't be opened" + (" (RAR needs the optional 7zip-rar package)" if fmt == "rar" else "") +
                            ": " + ((r.stderr.strip().splitlines() or ["unknown error"])[-1])[:200])
    return parse_7z_list(r.stdout)


def _tar_members(tf: tarfile.TarFile) -> tuple[list[str], int]:
    names, total = [], 0
    for m in tf.getmembers():
        names.append(m.name)
        if m.isfile():
            total += m.size
    return names, total


def _work(job: dict, user: dict, fd: int, kind_: tuple[str, str], dest: str, droot: str, folder: str | None, password: str) -> None:
    stage = None
    try:
        # 1. look before unpacking
        if kind_[0] == "7z":
            if not _seven():
                raise HTTPException(500, "7-Zip isn't installed (apt install 7zip)")
            names, total = _list_7z(fd, kind_[1], password)
        else:
            with tarfile.open(fileobj=os.fdopen(os.dup(fd), "rb"), mode="r:*") as tf:
                names, total = _tar_members(tf)
        bad = [n for n in names if bad_member(n)]
        if bad:
            raise HTTPException(400, f"refused: the archive contains paths that leave the folder ({bad[0][:120]})")
        job.update(total=total, files=len(names))
        base = _work_base(droot)
        if total + MARGIN > _free(base):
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
                    tf.extract(m, stage, filter="data")
                    done += m.size
                    job["percent"] = min(99, int(done * 100 / total)) if total else 50
        if job.get("cancel"):
            raise HTTPException(499, "stopped")
        dropped = _clean(stage)
        # 3. into the destination, as the user's
        job["state"] = "copying"
        dfd = safepath.open_dir(droot, dest)
        try:
            if folder is not None:
                folder = _unique(dfd, folder)
                os.mkdir(folder, 0o777, dir_fd=dfd)
                ids = _owner_ids(user)
                if ids:
                    safepath.chown_at(dfd, folder, *ids)
                tfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
            else:
                tfd = os.dup(dfd)
            sfd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            made = []
            try:
                for n in sorted(os.listdir(sfd)):
                    target = _unique(tfd, n)
                    safepath.copy_at(sfd, n, tfd, target, owner=_owner_ids(user))
                    made.append(target)
            finally:
                os.close(sfd)
                os.close(tfd)
        finally:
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


class Extract(BaseModel):
    path: str                                  # the archive
    dest: str | None = None                    # folder to extract into (default: the archive's folder)
    folder: bool = True                        # into a new folder named after the archive
    password: str = Field("", max_length=512)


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
        mine = [j for j in JOBS.values() if j["user"] == user["user"] and j["state"] in ("checking", "extracting", "copying")]
        if len(mine) >= MAX_JOBS_PER_USER:
            raise HTTPException(429, "wait for your other extractions to finish")
    pfd, name = safepath.open_parent(share["path"], full)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
    except OSError:
        raise HTTPException(404, "the archive is gone or isn't a file")
    finally:
        os.close(pfd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HTTPException(400, "not a file")
    os.set_inheritable(fd, True)
    jid = secrets.token_hex(8)
    job = {"id": jid, "user": user["user"], "name": name, "state": "extracting", "percent": 0, "started": int(time.time())}
    with _LOCK:
        for k_ in [k_ for k_, j in JOBS.items() if j.get("finished") and time.time() - j["finished"] > 3600]:
            JOBS.pop(k_, None)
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
        raise HTTPException(404, "no such extraction")
    return _public(j)


@router.post("/{jid}/stop")
def stop(jid: str, user=Depends(FILES_USER)):
    j = JOBS.get(jid)
    if not j or j["user"] != user["user"]:
        raise HTTPException(404, "no such extraction")
    j["cancel"] = True
    p = j.get("proc")
    if p:
        p.terminate()
    return {"ok": True}
