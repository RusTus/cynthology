"""Offsite copies of VMware backups (VMware Backup > Offsite copy).

The copy itself is an ordinary Backup task (backup.py: restic - encrypted, deduplicated, to a USB drive, another
NAS, a Backup Vault or S3) whose source is the VMware backup folder ("@vmware"). The pieces never change once
written, so each copy only sends what's new. Such a task can run right after each VMware backup job.

- While a copy reads the folder, the VMware clean-up leaves unused pieces alone (they go next time) - see
  copy_hold() / gc_allowed().
- Bringing a version back: its manifest comes from the copy, then only the pieces this NAS doesn't have are
  restored (into the root-only work folder), checked against their SHA-256 and stored like a backup stores them.
  The version then shows up in Backups like any other.
"""
import contextlib
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import time

from .util import DEV, STATE_DIR

SRC = "@vmware"
DIR = os.path.join(STATE_DIR, "vmware")
LOCK = os.path.join(DIR, "copy.lock")
LOG = os.path.join(DIR, "offsite.log")
UNIT = "cyn-vmware-offsite"
MANIFEST_RE = re.compile(r"(.*)/vms/([A-Za-z0-9_.:-]{1,100})/(\d{8}-\d{6})/manifest\.json")


def folder() -> str:
    """The VMware backup folder's full path (what a copy task backs up)."""
    from . import vmware
    c = vmware.config()
    if not c["share"]:
        raise RuntimeError("choose a shared folder for VMware backups first (VMware Backup > Settings)")
    return os.path.join(vmware.backup_root(c), vmware._base(c))


def tasks() -> list[dict]:
    from . import backup
    return [t for t in backup.load_tasks() if SRC in t.get("sources", [])]


# ---------- the copy and the clean-up ----------

@contextlib.contextmanager
def copy_hold():
    """Held (shared) by every copy while it reads the folder."""
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


@contextlib.contextmanager
def gc_allowed():
    """-> True when no copy is reading the folder (held for the clean-up's duration), else False."""
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(LOCK, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def after_backup_job() -> list[str]:
    """Start the copy tasks set to run after each VMware backup. -> their ids."""
    from . import backup
    started = []
    for t in tasks():
        if backup._after_vmware(t) and (t.get("schedule") or {}).get("enabled"):
            try:
                backup.start(t["id"])
                started.append(t["id"])
            except Exception:  # noqa: BLE001 - (already running: it copies what's there)
                pass
    return started


# ---------- what a copy holds ----------

def _task(tid: str) -> dict:
    t = next((x for x in tasks() if x["id"] == tid), None)
    if t is None:
        raise RuntimeError("no such offsite copy")
    return t


def snapshots(tid: str) -> list[dict]:
    from . import backup
    t = _task(tid)
    # (every snapshot in the copy, not only this task's: on a new NAS the task is new, the copy isn't)
    r = backup.restic(t, "snapshots", json_out=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(backup._err(r))
    out = [{"id": s["short_id"], "time": s["time"], "paths": s.get("paths", [])} for s in json.loads(r.stdout or "[]")]
    return sorted(out, key=lambda s: s["time"], reverse=True)


def _dump(t: dict, snap: str, path: str, limit: int = 64 << 20) -> bytes:
    from . import backup
    repo, env = backup.repo_and_env(t)
    cmd = ["restic", "-r", repo]
    if "CYN_SFTP_COMMAND" in env:
        cmd += ["-o", f"sftp.command={env.pop('CYN_SFTP_COMMAND')}"]
    r = subprocess.run(cmd + ["dump", snap, path], env=env, capture_output=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError((r.stderr.decode("utf-8", "replace").strip().splitlines() or ["restic dump failed"])[-1])
    return r.stdout[:limit]


def _manifest(t: dict, snap: str, path: str, repo) -> dict:
    """A manifest from the copy (encrypted ones need this NAS to have the folder's key)."""
    from . import vmcrypt
    mm = MANIFEST_RE.fullmatch(path)
    blob = _dump(t, snap, path)
    if blob.startswith(vmcrypt.MAGIC) and not (repo and repo.crypto):
        raise RuntimeError("this copy holds encrypted VMware backups - unlock them with their password first (VMware Backup > Settings)")
    m = repo.parse_manifest(mm.group(2), mm.group(3), blob) if repo else json.loads(blob)
    if not isinstance(m, dict) or not isinstance(m.get("files"), list):
        raise RuntimeError("that copy's manifest isn't readable")
    return m


def unlock_from_copy(tid: str, snap: str, password: str) -> None:
    """A new NAS: take the copy's repo.json (only into an empty folder) and open it with the password."""
    from . import vmware
    t = _task(tid)
    if not re.fullmatch(r"[0-9a-f]{8,64}|latest", snap):
        raise RuntimeError("bad snapshot")
    adopt_key_file(t, snap, _base(t, snap))
    vmware.unlock_with_password(password)


def adopt_key_file(t: dict, snap: str, base: str) -> bool:
    """On a NAS whose VMware folder is new (no repo.json, no backups): take the copy's repo.json, so the copy's
    encrypted backups can be unlocked here with their password. -> True if one was taken."""
    from . import vmware
    try:
        info = json.loads(_dump(t, snap, f"{base}/repo.json", 64 << 10))
    except (RuntimeError, ValueError):
        return False
    if not isinstance(info, dict) or not info.get("encrypted"):
        return False
    c = vmware.config()
    if c.get("repo_key"):
        return False
    try:
        repo = vmware.Repo(vmware.backup_root(c), vmware._base(c))
    except vmware.VMError:
        return False                                       # (it has an encrypted repo.json already - taken earlier)
    try:
        if repo.info or repo.backups():
            return False
        repo.write_info({**info, "converted": True})
        return True
    finally:
        repo.close()


def _base(t: dict, snap: str) -> str:
    """The VMware folder in a snapshot: the snapshot's one backed-up path (a copy task backs up nothing else).
    Only manifests right under it count - never a look-alike "vms/" folder someone made deeper inside."""
    from . import backup
    r = backup.restic(t, "snapshots", "--json", snap, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(backup._err(r))
    try:
        snaps = json.loads(r.stdout or "[]")
    except ValueError:
        snaps = []
    paths = snaps[0].get("paths", []) if len(snaps) == 1 else []
    if len(paths) != 1 or not paths[0].startswith("/"):
        raise RuntimeError("this copy holds more than the VMware backup folder - it can't be used to bring versions back")
    return paths[0].rstrip("/")


def _manifests_at(t: dict, snap: str) -> tuple[str, list[str]]:
    base = _base(t, snap)
    return base, [p for p in _snapshot_manifests(t, snap) if MANIFEST_RE.fullmatch(p).group(1) == base]


def versions(tid: str, snap: str) -> list[dict]:
    """The VM backup versions in one of the copy's snapshots, newest first (with whether this NAS has them)."""
    from . import vmware
    if not re.fullmatch(r"[0-9a-f]{8,64}|latest", snap):
        raise RuntimeError("bad snapshot")
    t = _task(tid)
    _, paths = _manifests_at(t, snap)
    found = [(p, *MANIFEST_RE.fullmatch(p).group(2, 3)) for p in paths]
    try:
        repo = vmware.open_repo()
    except vmware.VMError as e:
        raise RuntimeError(str(e))
    out = []
    try:
        for path, uuid, ver in sorted(found, key=lambda x: x[2], reverse=True)[:300]:
            m = _manifest(t, snap, path, repo)
            out.append({"uuid": uuid, "version": ver, "vm": m.get("vm", uuid), "size": sum(f.get("size", 0) for f in m["files"]),
                        "here": bool(repo and repo.manifest(uuid, ver))})
    finally:
        if repo:
            repo.close()
    return out


# ---------- bringing a version back ----------

def _status(**kw) -> None:
    from . import vmware
    vmware._write_status(offsite={**(vmware.read_status().get("offsite") or {}), **kw})


def bring_back(tid: str, snap: str, uuid: str, ver: str, log=print) -> dict:
    from . import vmware
    if not re.fullmatch(r"[0-9a-f]{8,64}|latest", snap) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", uuid) or not re.fullmatch(r"\d{8}-\d{6}", ver):
        raise RuntimeError("bad request")
    t = _task(tid)
    with copy_hold():                       # (the clean-up waits: nothing brought back is removed half-way)
        return _bring_back(t, snap, uuid, ver, log)


def _bring_back(t: dict, snap: str, uuid: str, ver: str, log) -> dict:
    from . import vmware
    repo = vmware.open_repo()
    work_rel = f"offsite/{snap}-{ver}"
    _status(state="running", vm=uuid, version=ver, task=t["name"], started=int(time.time()), step="reading the copy", done=0, total=0, error="")
    try:
        base, paths = _manifests_at(t, snap)
        path = f"{base}/vms/{uuid}/{ver}/manifest.json"
        if path not in paths:
            raise RuntimeError("that version isn't in this copy")
        m = _manifest(t, snap, path, repo)
        _status(vm=m.get("vm", uuid))
        chunks = sorted({h for f in m["files"] for h in f.get("chunks", []) if not str(h).startswith("0:")})
        if any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in chunks):
            raise RuntimeError("that copy's manifest is damaged")
        need = [h for h in chunks if not repo.has(h)]
        log(f"{m.get('vm', uuid)} {ver}: {len(chunks)} piece(s), {len(need)} to bring back from '{t['name']}'")
        if need:
            target = repo.work_path(work_rel)
            repo.work.mkdir(work_rel)
            inc = repo.work_path(f"{work_rel}.include")
            with open(inc, "w") as f:
                f.write("".join(f"{base}/chunks/{h[:2]}/{h}\n" for h in need))
            _status(step="restoring the pieces from the copy", total=len(need))
            _restore(t, snap, target, inc, len(need), log)
            for i, h in enumerate(need):
                p = os.path.join(target, base.lstrip("/"), "chunks", h[:2], h)
                try:                                   # (only a plain file - never a link or a pipe someone put there)
                    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                except OSError:
                    raise RuntimeError(f"piece {h[:12]}… isn't in the copy")
                with os.fdopen(fd, "rb") as f:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise RuntimeError(f"piece {h[:12]}… in the copy isn't a file")
                    blob = f.read(vmware.CHUNK + 4096)
                try:
                    repo.put_raw(h, blob)               # (checked first: its checksum, or its encryption)
                except vmware.VMError as e:
                    raise RuntimeError(f"from the copy: {e}")
                if i % 50 == 0:
                    _status(step="storing the pieces", done=i + 1, total=len(need))
        repo.save_manifest(uuid, ver, {**m, "brought_back": int(time.time())})     # (kept 14 days by the clean-up)
        log(f"{m.get('vm', uuid)} {ver}: back - it's in Backups now")
        _status(state="ok", step="", finished=int(time.time()), done=len(need), total=len(need))
        return {"vm": m.get("vm", uuid), "pieces": len(need)}
    except Exception as e:  # noqa: BLE001
        msg = str(getattr(e, "detail", None) or e)
        log(f"failed: {msg}")
        _status(state="failed", error=msg[:500], finished=int(time.time()))
        raise
    finally:
        repo.work.remove(work_rel)
        repo.work.remove(f"{work_rel}.include")
        repo.close()


def _snapshot_manifests(t: dict, snap: str) -> list[str]:
    from . import backup
    r = backup.restic(t, "ls", "--json", snap, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(backup._err(r))
    out = []
    for line in r.stdout.splitlines():
        try:
            n = json.loads(line)
        except ValueError:
            continue
        if n.get("type") == "file" and MANIFEST_RE.fullmatch(n.get("path") or ""):
            out.append(n["path"])
    return out


def _restore(t: dict, snap: str, target: str, include_file: str, total: int, log) -> None:
    from . import backup
    repo, env = backup.repo_and_env(t)
    cmd = ["restic", "-r", repo]
    if "CYN_SFTP_COMMAND" in env:
        cmd += ["-o", f"sftp.command={env.pop('CYN_SFTP_COMMAND')}"]
    cmd += ["--json", "restore", snap, "--target", target, "--include-file", include_file]
    shown = 0.0
    with open(LOG, "a") as lf:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=lf, text=True)
        for line in p.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("message_type") == "status" and time.monotonic() - shown > 2:
                shown = time.monotonic()
                _status(step="restoring the pieces from the copy", done=int(msg.get("files_restored", 0)), total=total)
        if p.wait() != 0:
            raise RuntimeError(f"restoring from the copy failed (restic exit code {p.returncode} - see the log)")


def start_bring_back(tid: str, snap: str, uuid: str, ver: str) -> None:
    from .util import run
    params = {"tid": tid, "snap": snap, "uuid": uuid, "version": ver}
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(DIR, "offsite.json"), "w") as f:
        json.dump(params, f)
    if DEV:
        bring_back(tid, snap, uuid, ver)
        return
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemd-run", f"--unit={UNIT}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cynthology/backend",
         "/usr/bin/python3", "-m", "cynthology.vmoffsite"])


def running() -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


if __name__ == "__main__":
    with open(os.path.join(DIR, "offsite.json")) as f:
        p = json.load(f)
    with open(LOG, "a") as lf:
        def say(msg):
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=lf, flush=True)
        try:
            bring_back(p["tid"], p["snap"], p["uuid"], p["version"], log=say)
        except Exception as e:  # noqa: BLE001
            from .notify import notify
            notify("warning", "Bringing a VMware backup back from the offsite copy failed", str(e)[:500], event="backup")
            sys.exit(1)
