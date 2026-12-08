"""Btrfs snapshots of shared folders: on demand and on a schedule, with retention.

Snapshots live in <share>/.snapshots/@GMT-YYYY.MM.DD-HH.MM.SS (UTC). That name is Samba's
shadow_copy2 default, so Windows shows them under "Previous Versions" on the SMB share.
A systemd timer runs `python3 -m cynthology.snapshots` hourly to take due snapshots and prune.
"""
import datetime
import errno
import json
import os
import time
import re
import subprocess
import contextlib
import stat

from . import safepath
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import shares as shares_mod
from .auth import current_user, require_admin
from .util import DEV, read_only, run, STATE_DIR, write_json

router = APIRouter(prefix="/api/snapshots", tags=["snapshots"])
SNAPDIR = ".snapshots"
FMT = "@GMT-%Y.%m.%d-%H.%M.%S"
NAME_RE = re.compile(r"^@GMT-\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\Z")
INTERVAL_H = {"hourly": 1, "daily": 24, "weekly": 24 * 7}
LOCKS = os.path.join(STATE_DIR, "snapshot-locks.json")


# ---------- immutable snapshots ----------
# A shared folder can lock each new snapshot for N days: until then nothing in Cairnstone deletes it -
# not the Delete button, not retention, not deleting the shared folder with its data. (The lock is
# set when the snapshot is taken; shortening the setting later doesn't shorten existing locks.)

def _locks() -> dict:
    try:
        return json.load(open(LOCKS))
    except (OSError, ValueError):
        return {}


def lock_until(share: dict, name: str) -> int | None:
    until = _locks().get(f"{share['name']}/{name}")
    return until if until and until > time.time() else None


def locked_snaps(share: dict) -> list[str]:
    return [n for n in list_snaps(share, shield=True) if lock_until(share, n)] if os.path.isdir(share["path"]) else []


def _set_lock(share: dict, name: str, days: int) -> None:
    locks = {k: v for k, v in _locks().items() if v > time.time()}       # (forget expired ones)
    locks[f"{share['name']}/{name}"] = int(time.time()) + days * 86400
    write_json(LOCKS + ".new", locks)
    os.replace(LOCKS + ".new", LOCKS)


def _share(name: str) -> dict:
    s = next((x for x in shares_mod.load() if x["name"] == name), None)
    if not s:
        raise HTTPException(404, "no such shared folder")
    return s


def supported(share: dict) -> bool:
    if DEV:
        return True
    return bool(read_only(["btrfs", "subvolume", "show", share["path"]]))


@contextlib.contextmanager
def _snapdir(folder: str, create: bool = False):
    """<folder>/.snapshots, opened without following links and only if it is a real folder owned by root
    (users may write to the folder above it: they could swap .snapshots for a link to another share's
    snapshots - then pruning would delete those - or to a folder of their own). Yields a /proc/<pid>/fd path
    that keeps pointing at what was checked, or None when there is none (yet)."""
    if DEV:
        d = os.path.join(folder, SNAPDIR)
        if create:
            os.makedirs(d, exist_ok=True)
        yield d if os.path.isdir(d) else None
        return
    top = os.open(os.path.realpath(folder), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fd = None
    try:
        try:
            fd = os.open(SNAPDIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=top)
        except FileNotFoundError:
            if not create:
                yield None
                return
            os.mkdir(SNAPDIR, 0o755, dir_fd=top)
            fd = os.open(SNAPDIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=top)
        except OSError:
            raise HTTPException(409, f"{folder}/{SNAPDIR} isn't a folder (replaced by a link?) - remove it so snapshots can work again")
        st = os.fstat(fd)
        if st.st_uid != 0:
            raise HTTPException(409, f"{folder}/{SNAPDIR} doesn't belong to the system - remove it so snapshots can work again")
        yield f"/proc/{os.getpid()}/fd/{fd}"
    finally:
        if fd is not None:
            os.close(fd)
        os.close(top)


def list_snaps(share: dict, shield: bool = False) -> list[str]:
    """The folder's snapshots. The ransomware shield's rolling ones are left out unless asked for: they don't
    count for the folder's own schedule, retention or replication."""
    with _snapdir(share["path"]) as d:
        names = sorted(n for n in os.listdir(d) if NAME_RE.match(n)) if d else []
    if shield or not names:
        return names
    from .shield import shield_snaps
    mine = set(shield_snaps(share["name"])) if share.get("name") else set()
    return [n for n in names if n not in mine]


def snap_time(name: str) -> datetime.datetime:
    return datetime.datetime.strptime(name, FMT).replace(tzinfo=datetime.timezone.utc)


def take(share: dict) -> str:
    if not supported(share):
        raise HTTPException(400, "snapshots need a Btrfs volume")
    name = datetime.datetime.now(datetime.timezone.utc).strftime(FMT)
    for _ in range(3):         # (names are per second: the shield's and the schedule's may meet)
        if name not in list_snaps(share, shield=True):
            break
        time.sleep(1.05)
        name = datetime.datetime.now(datetime.timezone.utc).strftime(FMT)
    d = os.path.join(share["path"], SNAPDIR)
    if DEV:   # no Btrfs in dev mode: a plain copy stands in for the snapshot
        import shutil
        shutil.copytree(share["path"], os.path.join(d, name), ignore=shutil.ignore_patterns(SNAPDIR, "#recycle"))
        if int(share.get("snap_lock_days") or 0) > 0:
            _set_lock(share, name, int(share["snap_lock_days"]))
        return name
    with _snapdir(share["path"], create=True) as sd:
        run(["btrfs", "subvolume", "snapshot", "-r", share["path"], os.path.join(sd, name)])
    for sub in _home_subvolumes(share):     # user homes are subvolumes of their own (not in the snapshot above)
        # (never let one user's full home stop the others' snapshots - nor a .snapshots the user replaced)
        try:
            with _snapdir(sub, create=True) as sd:
                run(["btrfs", "subvolume", "snapshot", "-r", sub, os.path.join(sd, name)], check=False)
        except (HTTPException, OSError) as e:
            print(f"{sub}: no snapshot: {getattr(e, 'detail', e)}")
    if int(share.get("snap_lock_days") or 0) > 0:
        _set_lock(share, name, int(share["snap_lock_days"]))
    return name


def _home_subvolumes(share: dict) -> list[str]:
    if not share.get("homes") or DEV:
        return []
    out = []
    for u in sorted(os.listdir(share["path"])):
        p = os.path.join(share["path"], u)
        if not u.startswith((".", "#", "@")) and os.path.isdir(p) and read_only(["btrfs", "subvolume", "show", p]):
            out.append(p)
    return out


def delete(share: dict, name: str) -> None:
    if not NAME_RE.match(name):
        raise HTTPException(400, "bad snapshot name")
    until = lock_until(share, name)
    if until:
        raise HTTPException(423, "this snapshot is locked (immutable) until " +
                            datetime.datetime.fromtimestamp(until).strftime("%Y-%m-%d %H:%M") + " - it can't be deleted before then")
    with _snapdir(share["path"]) as sd:
        path = os.path.join(sd, name) if sd else None
        if not path or not os.path.isdir(path) or os.path.islink(path):
            raise HTTPException(404, "no such snapshot")
        if DEV:
            os.rmdir(path)
            return
        run(["btrfs", "subvolume", "delete", path])
    for sub in _home_subvolumes(share):
        try:
            with _snapdir(sub) as sd:
                p = os.path.join(sd, name) if sd else None
                if p and os.path.isdir(p) and not os.path.islink(p):
                    run(["btrfs", "subvolume", "delete", p], check=False)
        except (HTTPException, OSError):
            pass


# Smart retention (like Time Machine): every snapshot of the last day, then one per day for a month, one per
# week for 12 weeks and one per month for a year. The oldest snapshot in each period is the one kept, so a
# snapshot that is kept stays kept as it ages (it doesn't get swapped for a newer one of the same period).
SMART_TIERS = [(86400, 0), (30 * 86400, 86400), (84 * 86400, 7 * 86400), (365 * 86400, 30 * 86400)]
SMART_LABEL = "every snapshot of the last 24 hours, one a day for 30 days, one a week for 12 weeks, one a month for a year"


def smart_keep(times: list[float], now: float) -> set[float]:
    """Which of these snapshot times (epoch seconds) smart retention keeps (pure; unit tested)."""
    keep: set[float] = set()
    if not times:
        return keep
    keep.add(max(times))                                # (the newest always stays)
    seen: dict[tuple[int, int], float] = {}
    for t in sorted(times):
        age = now - t
        for i, (window, bucket) in enumerate(SMART_TIERS):
            if age <= window:
                if bucket == 0:
                    keep.add(t)
                else:
                    k = (i, int(t // bucket))
                    if k not in seen:                    # (oldest of its period)
                        seen[k] = t
                        keep.add(t)
                break
    return keep


def prune(share: dict, now: float | None = None) -> int:
    snaps = list_snaps(share)
    if share.get("snap_retention") == "smart":
        times = {n: snap_time(n).timestamp() for n in snaps}
        kept = smart_keep(list(times.values()), now or time.time())
        drop = [n for n in snaps if times[n] not in kept]
    else:
        keep = int(share.get("snap_keep") or 0)
        if keep <= 0 or len(snaps) <= keep:
            return 0
        drop = snaps[:-keep]
    gone = 0
    for name in drop:
        if lock_until(share, name):        # (locked ones stay until their lock runs out)
            continue
        delete(share, name)
        gone += 1
    return gone


def run_due(now: datetime.datetime | None = None) -> list[str]:
    """Take snapshots that are due and prune. Called hourly by cynthology-snapshots.timer."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    done, failed = [], []
    for s in shares_mod.load():
        hours = INTERVAL_H.get(s.get("snap_schedule") or "off")
        if not hours or not os.path.isdir(s["path"]) or not supported(s):
            continue
        try:                                    # (one share failing mustn't stop the others' snapshots)
            snaps = list_snaps(s)
            # 5 minutes of slack so an hourly timer doesn't skip a beat
            if not snaps or now - snap_time(snaps[-1]) >= datetime.timedelta(hours=hours, minutes=-5):
                take(s)
                done.append(s["name"])
            prune(s, now.timestamp())
        except Exception as e:  # noqa: BLE001
            failed.append(f"{s['name']}: {getattr(e, 'detail', None) or e}")
    if failed:
        try:
            from .notify import notify
            notify("warning", "Scheduled snapshots failed", "Could not take or clean up snapshots of " + "; ".join(failed))
        except Exception:  # noqa: BLE001
            pass
    return done


def _visible(user: dict, s: dict) -> bool:
    """Administrators see every shared folder; others only the ones they may open."""
    if user.get("admin"):
        return True
    from .files import access
    return access(user, s) is not None


@router.get("")
def overview(user=Depends(current_user)):
    out = []
    for s in shares_mod.load():
        if not _visible(user, s):
            continue
        snaps = list_snaps(s) if os.path.isdir(s["path"]) else []
        out.append({"share": s["name"], "supported": supported(s), "schedule": s.get("snap_schedule") or "off",
                    "keep": s.get("snap_keep") or 0, "lock_days": s.get("snap_lock_days") or 0,
                    "retention": s.get("snap_retention") or "count",
                    "count": len(snaps), "latest": snaps[-1] if snaps else None})
    return out


class Policy(BaseModel):
    schedule: str = "off"
    keep: int = 0
    retention: str = "count"       # count: the newest `keep`; smart: see SMART_TIERS
    lock_days: int = 0             # immutable for this many days after each snapshot (0 = off)


@router.put("/{share}")
def set_policy(share: str, body: Policy, _=Depends(require_admin)):
    if body.schedule not in ("off", *INTERVAL_H):
        raise HTTPException(400, "schedule must be off, hourly, daily or weekly")
    if not 0 <= body.keep <= 1000:
        raise HTTPException(400, "keep must be between 0 (keep all) and 1000")
    items = shares_mod.load()
    s = next((x for x in items if x["name"] == share), None)
    if not s:
        raise HTTPException(404, "no such shared folder")
    if not 0 <= body.lock_days <= 3650:
        raise HTTPException(400, "lock between 0 (off) and 3650 days")
    if body.retention not in ("count", "smart"):
        raise HTTPException(400, "retention must be count or smart")
    s["snap_schedule"], s["snap_keep"], s["snap_lock_days"] = body.schedule, body.keep, body.lock_days
    s["snap_retention"] = body.retention
    shares_mod.write_configs(items)
    prune(s)
    return {"ok": True}


class EnableAll(BaseModel):
    shares: list[str] | None = None     # (None: every folder without snapshots, except "no backup needed" ones)


@router.post("/-/enable")          # (a path no shared folder name can take)
def enable(body: EnableAll, _=Depends(require_admin)):
    """Hourly snapshots with smart retention, in one go (Protection overview's "Turn on snapshots")."""
    try:
        from .protection import exempt
        skip = set(exempt())
    except Exception:  # noqa: BLE001
        skip = set()
    items = shares_mod.load()
    done = []
    for s in items:
        if s.get("usb") or (s.get("snap_schedule") or "off") != "off":
            continue
        if body.shares is not None and s["name"] not in body.shares:
            continue
        if body.shares is None and s["name"] in skip:
            continue
        try:
            if not supported(s):
                continue
        except Exception:  # noqa: BLE001
            continue
        s["snap_schedule"], s["snap_retention"] = "hourly", "smart"
        done.append(s["name"])
    if done:
        shares_mod.write_configs(items)
    return {"enabled": done}


@router.get("/{share}")
def get_snaps(share: str, user=Depends(current_user)):
    s = _share(share)
    if not _visible(user, s):
        raise HTTPException(404, "no such shared folder")
    return [{"name": n, "time": snap_time(n).isoformat(), "locked_until": lock_until(s, n)} for n in reversed(list_snaps(s))]


@router.post("/{share}")
def snapshot_now(share: str, _=Depends(require_admin)):
    s = _share(share)
    name = take(s)
    prune(s)
    return {"snapshot": name}


@router.delete("/{share}/{name}")
def delete_snap(share: str, name: str, _=Depends(require_admin)):
    delete(_share(share), name)
    return {"ok": True}


# ---------- browse & restore ----------

@contextlib.contextmanager
def snap_dir(share: dict, name: str):
    """Open <share>/.snapshots/<name> without following links and make sure it really is one of our
    read-only Btrfs snapshots (users can write to the share's top folder, so .snapshots or the
    snapshot could have been swapped for a link or a folder of their own). Yields a /proc/<pid>/fd
    path that keeps pointing at what was checked while the block runs. Its contents can't change
    (read-only), so a path checked with inside() stays good."""
    if not NAME_RE.match(name):
        raise HTTPException(400, "bad snapshot name")
    fds = []
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            fds.append(os.open(os.path.realpath(share["path"]), os.O_RDONLY | os.O_DIRECTORY))
            fds.append(os.open(SNAPDIR, flags, dir_fd=fds[-1]))
            sd = os.fstat(fds[-1])
            fds.append(os.open(name, flags, dir_fd=fds[-1]))
        except OSError:
            raise HTTPException(404, "no such snapshot")
        st = os.fstat(fds[-1])
        path = f"/proc/{os.getpid()}/fd/{fds[-1]}"
        if not DEV:
            ro = subprocess.run(["btrfs", "property", "get", "-ts", path, "ro"], capture_output=True, text=True).stdout.strip()
            if sd.st_uid != 0 or st.st_ino != 256 or ro != "ro=true":
                raise HTTPException(404, "no such snapshot")
        yield path
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _snap_root(share: dict, name: str) -> str:
    """(Development only / existence check - use snap_dir for anything that reads.)"""
    if not NAME_RE.match(name):
        raise HTTPException(400, "bad snapshot name")
    p = os.path.join(share["path"], SNAPDIR, name)
    if not os.path.isdir(p):
        raise HTTPException(404, "no such snapshot")
    return p


def _inside(root: str, rel: str) -> str:
    """A path inside the (opened, read-only) snapshot at root, with every link in it resolved, as root/<real path>."""
    real_root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root, rel.strip("/")))
    if full != real_root and not full.startswith(real_root + os.sep):
        raise HTTPException(400, "path leaves the snapshot")
    return os.path.join(root, os.path.relpath(full, real_root)) if full != real_root else root


@router.get("/{share}/{name}/browse")
def browse(share: str, name: str, path: str = "", _=Depends(require_admin)):
    s = _share(share)
    with snap_dir(s, name) as root:
        return _browse(s, root, path)


def _browse(s: dict, root: str, path: str) -> list:
    d = _inside(root, path)
    if not os.path.isdir(d):
        raise HTTPException(404, "not a folder")
    items = []
    for n in sorted(os.listdir(d), key=str.lower):
        if n in (SNAPDIR, "#recycle"):
            continue
        full = os.path.join(d, n)
        try:
            st = os.lstat(full)
        except OSError:
            continue
        cur = os.path.join(s["path"], path.strip("/"), n)
        items.append({"name": n, "dir": os.path.isdir(full) and not os.path.islink(full), "size": st.st_size,
                      "mtime": int(st.st_mtime), "exists_now": os.path.lexists(cur),
                      "changed": not os.path.lexists(cur) or (not os.path.isdir(full) and int(os.lstat(cur).st_mtime) != int(st.st_mtime))})
    items.sort(key=lambda i: (not i["dir"], i["name"].lower()))
    return items


class Restore(BaseModel):
    paths: list[str]          # relative to the share root
    to: str = "original"      # original | copy


def _top_fd(s: dict) -> int:
    return os.open(os.path.realpath(s["path"]), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)


@router.post("/{share}/{name}/restore")
def restore(share: str, name: str, body: Restore, _=Depends(require_admin)):
    """Copy files/folders back out of a snapshot (instant on Btrfs: shared blocks).

    Everything is written through folders opened without following links (a user may have planted links in
    the live folder since the snapshot): each item is copied to a temporary name next to its place and then
    renamed into it. Restoring to the original place keeps what is there now as "<name> (before restore ...)"."""
    s = _share(share)
    if not body.paths:
        raise HTTPException(400, "choose files or folders to restore")
    if body.to not in ("original", "copy"):
        raise HTTPException(400, "to must be original or copy")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S")
    restored = 0
    top = _top_fd(s)
    dest = None
    try:
        if body.to == "copy":
            base = f"Restored {snap_time(name).astimezone().strftime('%Y-%m-%d %H.%M')}"
            for i in range(1, 100):          # (a new folder - never one that exists already)
                target = base if i == 1 else f"{base} ({i})"
                try:
                    os.mkdir(target, 0o2775, dir_fd=top)
                    break
                except FileExistsError:
                    continue
            else:
                raise HTTPException(409, "too many restored copies - remove some first")
            dest = os.open(target, safepath.DIR_FLAGS, dir_fd=top)
        else:
            target = ""
            dest = os.dup(top)
        with snap_dir(s, name) as root:
            items = []
            for rel in body.paths:        # (all checked before anything is copied)
                parts = [p for p in rel.strip("/").split("/") if p]
                if not parts or any(p in (".", "..") for p in parts) or parts[0] in (SNAPDIR, "#recycle"):
                    raise HTTPException(400, f"can't restore {rel}")
                # the item's folders are walked without following links; the item itself is copied as it is
                # (a link stays a link)
                try:
                    sfd = safepath._walk(root, parts[:-1])
                except HTTPException:
                    raise HTTPException(404, f"{rel} is not in this snapshot")
                try:
                    if safepath.lstat_at(sfd, parts[-1]) is None:
                        raise HTTPException(404, f"{rel} is not in this snapshot")
                finally:
                    os.close(sfd)
                if body.to == "original":
                    try:
                        live = os.lstat(os.path.join(s["path"], *parts))
                        if stat.S_ISDIR(live.st_mode) and live.st_dev != os.stat(s["path"]).st_dev:
                            raise HTTPException(400, f"{rel} is a subvolume of its own (like a user's home), which this "
                                                     "snapshot only holds as an empty folder - restore what's inside it "
                                                     "from its own snapshots, or restore to a new folder")
                    except FileNotFoundError:
                        pass
                items.append((rel, parts))
            for rel, parts in items:
                pfd = safepath.makedirs_at(dest, "/".join(parts[:-1]), 0o2775)
                sfd, sname = safepath._walk(root, parts[:-1]), parts[-1]
                leaf, tmp = parts[-1], f".restoring-{os.urandom(4).hex()}"
                try:
                    safepath.copy_at(sfd, sname, pfd, tmp)
                    if safepath.lstat_at(pfd, leaf) is not None:
                        stem, dot, ext = leaf.rpartition(".") if "." in leaf[1:] else (leaf, "", "")
                        aside = f"{stem} (before restore {now}){dot}{ext}"
                        os.rename(leaf, aside, src_dir_fd=pfd, dst_dir_fd=pfd)
                    os.rename(tmp, leaf, src_dir_fd=pfd, dst_dir_fd=pfd)
                except OSError as e:
                    raise HTTPException(500, f"restoring {rel} failed: {e.strerror or e}")
                finally:
                    safepath.remove_at(pfd, tmp)
                    os.close(sfd)
                    os.close(pfd)
                restored += 1
    finally:
        if dest is not None:
            os.close(dest)
            if target and not restored:       # (nothing restored: no empty "Restored ..." folder left behind)
                try:
                    os.rmdir(target, dir_fd=top)
                except OSError:
                    pass
        os.close(top)
    return {"ok": True, "restored": restored, "target": os.path.join(s["path"], target) if target else s["path"]}


def nested_subvolumes(s: dict) -> list[str]:
    """Subvolumes inside the shared folder (user homes, buddy accounts, ...). A snapshot holds only an empty
    folder where each of them is, so putting the whole folder back to one would replace them with nothing."""
    out = []
    for ln in read_only(["btrfs", "subvolume", "list", "-o", s["path"]]).splitlines():
        path = ln.split(" path ", 1)[-1].strip() if " path " in ln else ""
        if path and f"/{SNAPDIR}/" not in f"/{path}" and not path.startswith(f"{SNAPDIR}/"):
            out.append(path)
    try:
        dev = os.stat(s["path"]).st_dev
        for e in os.scandir(s["path"]):
            if e.name not in (SNAPDIR, "#recycle") and e.is_dir(follow_symlinks=False) and e.stat(follow_symlinks=False).st_dev != dev:
                out.append(e.name)
    except OSError:
        pass
    return sorted(set(out))


@router.post("/{share}/{name}/revert")
def revert(share: str, name: str, _=Depends(require_admin)):
    """Put the whole shared folder back to a snapshot. A safety snapshot of the current state is taken first.
    The snapshot's contents are copied (instantly, shared blocks) into a new hidden folder through open folders
    - never through links users might have planted - then swapped in for the current top-level items."""
    s = _share(share)
    inner = nested_subvolumes(s)
    if s.get("homes") or inner:
        raise HTTPException(400, "this shared folder holds " + ("the users' home folders" if s.get("homes") else
                            "other subvolumes (" + ", ".join(inner[:3]) + ("…" if len(inner) > 3 else "") + ")") +
                            ", which its snapshots don't include - putting the whole folder back would empty them. "
                            "Restore the files or folders you need instead.")
    with snap_dir(s, name) as root:
        safety = take(s)
        top = _top_fd(s)
        new, old = f".reverting-{os.urandom(4).hex()}", f".reverted-{os.urandom(4).hex()}"
        done = False
        try:
            os.mkdir(new, 0o700, dir_fd=top)
            os.mkdir(old, 0o700, dir_fd=top)
            nfd = os.open(new, safepath.DIR_FLAGS, dir_fd=top)
            sfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)   # (a /proc fd path: itself a link)
            try:
                want = sorted(n for n in os.listdir(sfd) if n not in (SNAPDIR, "#recycle"))
                for n in want:
                    safepath.copy_at(sfd, n, nfd, n)
            finally:
                os.close(sfd)
            # nothing of the current state is touched unless the copy really holds the snapshot's items
            got = sorted(safepath.listdir_now(nfd))
            if got != want:
                raise OSError(errno.EIO, f"the copy of the snapshot is incomplete ({len(got)} of {len(want)} items)")
            ofd = os.open(old, safepath.DIR_FLAGS, dir_fd=top)
            aside, placed = [], []
            try:
                for n in safepath.listdir_now(top):    # the current items go aside...
                    if n not in (SNAPDIR, "#recycle", new, old):
                        os.rename(n, n, src_dir_fd=top, dst_dir_fd=ofd)
                        aside.append(n)
                for n in safepath.listdir_now(nfd):    # ...and the snapshot's take their place
                    os.rename(n, n, src_dir_fd=nfd, dst_dir_fd=top)
                    placed.append(n)
            except OSError:
                # undo: the snapshot's copies go back out, the current items back in - nothing is lost
                for n in placed:
                    os.rename(n, n, src_dir_fd=top, dst_dir_fd=nfd)
                for n in aside:
                    os.rename(n, n, src_dir_fd=ofd, dst_dir_fd=top)
                raise
            finally:
                os.close(ofd)
                os.close(nfd)
            done = True
            st = os.stat(root)
            os.fchmod(top, stat.S_IMODE(st.st_mode))
        except OSError as e:
            raise HTTPException(500, f"revert failed: {e.strerror or e} - the safety snapshot {safety} has the state from before")
        finally:
            safepath.remove_at(top, new)
            try:                                   # (after a failed undo, what was there stays in .reverted-...)
                if not done:
                    fd = os.open(old, safepath.DIR_FLAGS, dir_fd=top)
                    try:
                        done = not safepath.listdir_now(fd)
                    finally:
                        os.close(fd)
                if done:
                    safepath.remove_at(top, old)
            except OSError:
                pass
            os.close(top)
    return {"ok": True, "safety_snapshot": safety}


if __name__ == "__main__":
    taken = run_due()
    try:
        from . import san
        taken += san.snap_due()
    except Exception as e:      # LUN snapshots must never stop shared-folder ones
        print("LUN snapshots failed:", e)
    try:
        from . import vmm                        # (Virtual Machine Manager > Protection)
        taken += [f"VM {n}" for n in vmm.protection_due()]
    except Exception as e:      # VM snapshots must never stop the others either
        print("VM snapshots failed:", e)
    print("snapshots taken:", ", ".join(taken) or "none")
