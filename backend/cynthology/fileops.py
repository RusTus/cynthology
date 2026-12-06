"""File Station: copy and move as background jobs - progress, stop, and name clashes decided up front.

Jobs live with the extract/compress jobs (archive.JOBS), so one list (GET /api/files/jobs) shows everything a
user has running. Everything goes through safepath (open folders, links never followed); a move between
volumes deletes the original only after the copy was checked to hold every file with the same size
(safepath.move_at), and a copy that is stopped or fails is removed again - never left half-made under the name.
"""
import os
import secrets
import stat
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import archive, safepath
from .files import FILES_USER, _owner_ids, _own_at, resolve

router = APIRouter(prefix="/api/files/jobs", tags=["files"])
MAX_TRANSFERS_PER_USER = 4
MARGIN = 1 << 30


def _mount_of(path: str) -> tuple[str, str, str]:
    """(mount point, device, file system type) holding path."""
    best = ("", "", "")
    try:
        with open("/proc/self/mounts") as f:
            for ln in f:
                parts = ln.split()
                if len(parts) < 3:
                    continue
                m = parts[1].replace("\\040", " ")
                if (path == m or path.startswith(m.rstrip("/") + "/")) and len(m) > len(best[0]):
                    best = (m, parts[0], parts[2])
    except OSError:
        pass
    return best


def shares_blocks(a: str, b: str) -> bool:
    """True when copying from a to b shares the data (the same Btrfs file system): no space needed."""
    ma, mb = _mount_of(a), _mount_of(b)
    return ma[2] == "btrfs" and mb[2] == "btrfs" and ma[1] == mb[1]


def measure(pfd: int, name: str) -> tuple[int, int]:
    """(bytes, items) below one entry, everything copy_at copies (hidden files included)."""
    st = safepath.lstat_at(pfd, name)
    if st is None:
        return 0, 0
    if not stat.S_ISDIR(st.st_mode):
        return (st.st_size if stat.S_ISREG(st.st_mode) else 0), 1
    total, count = 0, 1
    top = os.open(name, safepath.DIR_FLAGS, dir_fd=pfd)
    try:
        for _dp, dirs, fnames, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
            count += len(dirs) + len(fnames)
            for f in fnames:
                fst = safepath.lstat_at(dfd, f)
                if fst and stat.S_ISREG(fst.st_mode):
                    total += fst.st_size
    finally:
        os.close(top)
    return total, count


class Transfer(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=5000)
    dest: str
    move: bool = False
    conflict: str = "ask"          # ask | skip | rename (nothing is ever overwritten)


def _check(body: Transfer, user: dict):
    dshare, dest = resolve(user, body.dest, write=True)
    droot = os.path.realpath(dshare["path"])
    if not os.path.isdir(dest):
        raise HTTPException(400, "destination is not a folder")
    items = []
    for p in body.paths:
        sshare, src = resolve(user, p, write=body.move, entry=True)
        sroot = os.path.realpath(sshare["path"])
        if os.path.realpath(src) == sroot or os.path.realpath(src) == droot:
            raise HTTPException(400, "a whole shared folder can't be copied or moved - open it and select its contents")
        target = os.path.join(dest, os.path.basename(src))
        if target == src or (os.path.isdir(src) and (target + os.sep).startswith(src + os.sep)):
            raise HTTPException(400, "can't copy or move a folder into itself")
        if not os.path.lexists(src):
            raise HTTPException(404, f"{os.path.basename(src)} no longer exists")
        items.append((sroot, src))
    return dest, droot, items


@router.post("/transfer")
def start_transfer(body: Transfer, user=Depends(FILES_USER)):
    if body.conflict not in ("ask", "skip", "rename"):
        raise HTTPException(400, "conflict must be ask, skip or rename")
    dest, droot, items = _check(body, user)
    clashes = sorted({os.path.basename(s) for _, s in items if os.path.lexists(os.path.join(dest, os.path.basename(s)))})
    if clashes and body.conflict == "ask":
        return {"conflicts": clashes[:200], "count": len(clashes)}
    with archive._LOCK:
        archive._prune()
        mine = [j for j in archive._active(user, transfers=True) if j.get("kind") == "transfer"]
        if len(mine) >= MAX_TRANSFERS_PER_USER:
            raise HTTPException(429, "wait for your other copies or moves to finish")
        jid = secrets.token_hex(8)
        names = [os.path.basename(s) for _, s in items]
        job = {"id": jid, "user": user["user"], "kind": "transfer", "move": body.move, "state": "preparing", "percent": 0,
               "name": names[0] if len(names) == 1 else f"{len(names)} items", "dest": body.dest.strip("/"),
               "started": int(time.time()), "done": 0, "items_done": 0}
        archive.JOBS[jid] = job
    threading.Thread(target=_work, args=(job, user, items, dest, droot, body.conflict, body.move), daemon=True).start()
    return {"id": jid}


def _work(job: dict, user: dict, items: list, dest: str, droot: str, conflict: str, move: bool) -> None:
    copied, skipped, renamed = [], [], []
    try:
        # how much has to be copied (a move within one volume is a rename: nothing to count)
        dev = os.stat(dest).st_dev
        heavy = [(r, s) for r, s in items if not (move and os.lstat(os.path.dirname(s)).st_dev == dev)]
        total = count = 0
        for sroot, src in heavy:
            pfd, name = safepath.open_parent(sroot, src)
            try:
                b, c = measure(pfd, name)
            finally:
                os.close(pfd)
            total, count = total + b, count + c
            if job.get("cancel"):
                raise HTTPException(499, "stopped")
        job.update(total=total, files=count)
        need = sum(1 for _, s in heavy if not shares_blocks(s, dest))
        if need and total + MARGIN > archive._free(dest):
            raise HTTPException(507, f"not enough free space in the destination: this needs {total / 1e9:.1f} GB")
        job["state"] = "moving" if move else "copying"

        def progress(n: int):
            if job.get("cancel"):
                raise HTTPException(499, "stopped")
            job["done"] += n
            if total:
                job["percent"] = min(99, job["done"] * 100 // total)

        for sroot, src in items:
            if job.get("cancel"):
                raise HTTPException(499, "stopped")
            dfd = safepath.open_dir(droot, dest)
            try:
                sfd, sname = safepath.open_parent(sroot, src)
                try:
                    tname = sname
                    if safepath.lstat_at(dfd, sname) is not None:
                        if conflict == "skip":
                            skipped.append(sname)
                            continue
                        tname = archive._unique(dfd, sname)
                    job["current"] = sname
                    if move:              # (never replaces: a name taken meanwhile fails this item with 409)
                        safepath.move_at(sfd, sname, dfd, tname, progress=progress)
                    else:
                        # built under a hidden name; then the real name - or, with "keep both", the next free
                        # one - without ever replacing anything; a stopped / failed copy is removed
                        try:
                            tname = safepath.copy_into(sfd, sname, dfd, tname, owner=_owner_ids(user), progress=progress,
                                                       unique=conflict == "rename")
                        except FileExistsError:
                            skipped.append(sname)               # ("skip": it appeared meanwhile)
                            continue
                    if tname != sname:
                        renamed.append(tname)
                    _own_at(dfd, tname, user)
                    copied.append(tname)
                    job["items_done"] = len(copied)
                finally:
                    os.close(sfd)
            finally:
                os.close(dfd)
        job.update(state="done", percent=100, finished=int(time.time()))
    except HTTPException as e:
        job.update(state="failed", error=str(e.detail), code=e.status_code, finished=int(time.time()))
    except Exception as e:  # noqa: BLE001
        job.update(state="failed", error=str(e)[:300], finished=int(time.time()))
    finally:
        job.update(copied=copied[:50], copied_count=len(copied), skipped=skipped[:50], renamed=renamed[:50])
        job.pop("current", None)


@router.get("")
def jobs(user=Depends(FILES_USER)):
    """The signed-in user's copies, moves, extractions and compressions: running ones and the last hour's."""
    now = time.time()
    with archive._LOCK:
        archive._prune(now)
        mine = [archive._public(j) for j in archive.JOBS.values() if j["user"] == user["user"]]
    for j in mine:
        j.setdefault("kind", "extract")
    return sorted(mine, key=lambda j: -j["started"])


@router.get("/{jid}")
def job(jid: str, user=Depends(FILES_USER)):
    return archive.status(jid, user)


@router.post("/{jid}/stop")
def stop(jid: str, user=Depends(FILES_USER)):
    return archive.stop(jid, user)
