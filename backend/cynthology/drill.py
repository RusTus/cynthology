"""Backup fire drills: a backup you have never restored from is a hope, not a backup.

Once a week (per task, while it is switched on) the NAS really restores a handful of files from the task's latest
backup version - downloading them from the USB drive, the other NAS or the cloud like a real restore would - into
a temporary folder on the pool, and checks them:
  - restic verifies every restored byte against the backup's own checksums (--verify);
  - files that haven't changed since the backup are compared with the live copy (SHA-256) - a difference there
    means the backup holds something else than what was saved;
  - how fast it went gives an estimate of how long restoring everything would take.
It also notices a backup that silently stopped (its newest version is much older than its schedule says).
The result shows on each task in the Backup app; a failed drill raises an alert. The restored files are removed.
"""
import datetime
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .util import DEV, STATE_DIR

SAMPLE_FILES = 20
MAX_FILE = 256 * 1024 * 1024        # (files bigger than this aren't picked: a drill stays quick)
MAX_TOTAL = 1024 * 1024 * 1024


def settings(t: dict) -> dict:
    d = t.get("drill") or {}
    return {"enabled": d.get("enabled", True), "every_days": int(d.get("every_days") or 7)}


# ---------- picking files (pure; unit tested) ----------

def pick(nodes, n: int = SAMPLE_FILES, rng: random.Random | None = None) -> list[dict]:
    """Reservoir-sample n regular files from `restic ls --json` nodes, preferring a spread of sizes and
    keeping the total under MAX_TOTAL."""
    rng = rng or random.Random()
    small, big = [], []                        # (some files below 1 MB, some above: both kinds of trouble)
    seen_small = seen_big = 0
    for node in nodes:
        if node.get("struct_type") != "node" or node.get("type") != "file":
            continue
        size = int(node.get("size") or 0)
        if size <= 0 or size > MAX_FILE:
            continue
        if size < 1 << 20:
            seen_small += 1
            bucket, seen = small, seen_small
        else:
            seen_big += 1
            bucket, seen = big, seen_big
        if len(bucket) < n:
            bucket.append(node)
        else:
            j = rng.randrange(seen)
            if j < n:
                bucket[j] = node
    rng.shuffle(small)
    rng.shuffle(big)
    out, total = [], 0
    for node in [x for pair in zip(small, big) for x in pair] + small[len(big):] + big[len(small):]:
        if len(out) >= n:
            break
        if total + int(node["size"]) > MAX_TOTAL:
            continue
        out.append(node)
        total += int(node["size"])
    return out


def _mtime(s: str | None) -> float | None:
    if not s:
        return None
    try:
        s = s.replace("Z", "+00:00")
        import re                            # (restic writes nanoseconds; Python takes microseconds)
        s = re.sub(r"\.(\d{1,6})\d*", lambda m: "." + m.group(1).ljust(6, "0"), s, count=1)
        return datetime.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _sha(path: str) -> str | None:
    h = hashlib.sha256()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def compare(node: dict, restored: str) -> str:
    """'match' | 'differs' | 'changed' (live file edited since the backup: can't compare) | 'missing' (pure-ish)."""
    if not os.path.isfile(restored):
        return "missing"
    live = node["path"]
    try:
        st = os.lstat(live)
    except OSError:
        return "changed"
    mt = _mtime(node.get("mtime"))
    if st.st_size != int(node.get("size") or 0) or mt is None or abs(st.st_mtime - mt) > 1:
        return "changed"
    a, b = _sha(restored), _sha(live)
    if a is None or b is None:
        return "changed"
    return "match" if a == b else "differs"


def stale(latest: float | None, t: dict, now: float) -> str | None:
    """A warning when the newest backup version is much older than the schedule promises (pure)."""
    sch = t.get("schedule") or {}
    if not sch.get("enabled") or sch.get("after_vmware"):
        return None
    days = sorted(set(sch.get("days") or []))
    if not days:
        return None
    gaps = [(days[(i + 1) % len(days)] - d) % 7 or 7 for i, d in enumerate(days)]
    allowed = (max(gaps) + 1) * 86400                 # (the longest gap between runs, plus a day of slack)
    if latest is None:
        return "there is no backup version yet"
    age = now - latest
    if age > allowed:
        return f"the newest backup version is {int(age // 86400)} days old - the task should run every {max(gaps)} day(s)"
    return None


# ---------- the drill ----------

def _work_dir(t: dict) -> str:
    """A temporary folder on the pool of the task's first shared folder (never the system disk)."""
    if DEV:
        d = os.path.join(STATE_DIR, "drill-work", t["id"])
    else:
        from . import backup
        from .storage import load_pools
        src = backup.source_paths(t)[0]
        pool = next((p for p in load_pools() if os.path.realpath(src).startswith(p["mount"] + "/")), None)
        if not pool:
            raise RuntimeError("the shared folder isn't on a storage pool")
        base = os.path.join(pool["mount"], ".cynthology-work")
        os.makedirs(base, mode=0o700, exist_ok=True)
        os.chmod(base, 0o700)
        d = os.path.join(base, "drill", t["id"])
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, mode=0o700)
    return d


def pattern(path: str) -> str:
    """A path as a restic --include pattern matching only itself: [ ] * ? and \\ are pattern characters
    (pure; unit tested)."""
    return re.sub(r"([\[\]*?\\])", r"\\\1", path)


def list_and_pick(t: dict, snap_id: str) -> list[dict]:
    """`restic ls` read line by line into the sampler: a backup of millions of files never sits in memory."""
    from . import backup
    repo, env = backup.repo_and_env(t)
    cmd = ["restic", "-r", repo]
    if "CYN_SFTP_COMMAND" in env:
        cmd += ["-o", f"sftp.command={env.pop('CYN_SFTP_COMMAND')}"]
    cmd += ["--json", "ls", snap_id]
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=err, text=True)

        def nodes():
            for line in p.stdout:
                try:
                    yield json.loads(line)
                except ValueError:
                    pass
        timer = threading.Timer(3 * 3600, p.kill)
        timer.start()
        try:
            chosen = pick(nodes())
            p.stdout.read()
            code = p.wait()
        finally:
            timer.cancel()
            if p.poll() is None:
                p.kill()
        if code != 0:
            err.seek(0)
            last = (err.read().decode(errors="replace").strip().splitlines() or [f"restic exited with code {code}"])[-1]
            raise RuntimeError("couldn't list the backup: " + last)
    return chosen


def run(tid: str, now: float | None = None) -> dict:
    """One fire drill (runs in its own systemd unit, like a backup)."""
    from . import backup
    t = backup.get_task(tid)
    started = time.time()
    lock = open(os.path.join(backup.DIR, f"{tid}.lock"), "w")      # (the backup's own lock: never both at once -
    try:                                                            #  prune needs the repository to itself)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return {"state": "skipped", "reason": "the backup is running"}
    try:
        return _run(t, tid, started, now)
    finally:
        lock.close()


def _run(t: dict, tid: str, started: float, now: float | None) -> dict:
    from . import backup
    backup.write_status(tid, drill={"state": "running", "started": int(started)})
    res = {"state": "failed", "started": int(started), "files": 0, "bytes": 0, "match": 0, "changed": 0,
           "problems": [], "warning": None}
    work = None
    try:
        r = backup.restic(t, "snapshots", "--tag", f"cyn-{tid}", "--latest", "1", json_out=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError("couldn't open the backup: " + backup._err(r))
        snaps = json.loads(r.stdout or "[]")              # (--latest 1 is per host and folder set: the newest of them)
        latest = max(snaps, key=lambda x: _mtime(x["time"])) if snaps else None
        res["warning"] = stale(_mtime(latest["time"]) if latest else None, t, now or time.time())
        if not latest:
            raise RuntimeError("there is no backup version to restore from yet")
        res["version"], res["version_time"] = latest["short_id"], latest["time"]
        total = (latest.get("summary") or {}).get("total_bytes_processed")
        chosen = list_and_pick(t, latest["id"])
        if not chosen:
            raise RuntimeError("the backup holds no files")
        work = _work_dir(t)
        t0 = time.time()
        args = ["restore", latest["id"], "--target", work, "--verify"]
        for n in chosen:
            args += ["--include", pattern(n["path"])]
        r = backup.restic(t, *args, log=True, timeout=6 * 3600)
        secs = max(time.time() - t0, 0.001)
        if r.returncode != 0:
            raise RuntimeError("restoring failed: " + (backup._tail_error(tid) or backup._err(r)))
        for n in chosen:
            k = compare(n, os.path.join(work, n["path"].lstrip("/")))
            res["files"] += 1
            if k == "match":
                res["match"] += 1
            elif k == "changed":
                res["changed"] += 1
            else:
                res["problems"].append({"path": n["path"], "problem": k})
            if k != "missing":
                res["bytes"] += int(n["size"])
        res["seconds"] = round(secs, 1)
        res["speed"] = int(res["bytes"] / secs)                # bytes/s (small files: a pessimistic estimate)
        if total and res["speed"]:
            res["total_bytes"] = int(total)
            res["full_restore_seconds"] = int(total / res["speed"])
        res["state"] = "failed" if res["problems"] else ("warning" if res["warning"] else "ok")
    except Exception as e:  # noqa: BLE001
        if str(e) == backup.NOT_CONNECTED:     # (a USB drive taken off-site or swapped: nothing to test this week)
            res.update(state="skipped", reason=str(e))
        else:
            res["problems"].append({"path": "", "problem": str(e)[:500]})
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)
        backup._unmount_if_ours(t)
    res["finished"] = int(time.time())
    backup.write_status(tid, drill=res)
    if res["state"] == "failed":
        what = "; ".join((p["path"] + ": " if p["path"] else "") + p["problem"] for p in res["problems"][:5])
        backup._alert(t, "critical", f"Backup '{t['name']}' failed its fire drill",
                      f"A test restore from the newest backup version didn't give back the right files: {what}")
    elif res["warning"]:
        backup._alert(t, "warning", f"Backup '{t['name']}' isn't keeping up", res["warning"][0].upper() + res["warning"][1:] + ".")
    return res


def due(now: float | None = None) -> list[str]:
    """Tasks whose weekly drill is due: switched on, last drill long enough ago, and not running right now."""
    from . import backup
    now = now or time.time()
    out = []
    for t in backup.load_tasks():
        d = settings(t)
        if not d["enabled"]:
            continue
        st = backup.read_status(t["id"])
        if st.get("state") in ("running", "never", None) or not (st.get("finished") or 0):
            continue                                  # (nothing to restore yet, or the backup is busy)
        last = (st.get("drill") or {}).get("started") or 0
        if (st.get("drill") or {}).get("state") == "running" and now - last < 12 * 3600:
            continue
        if now - last >= d["every_days"] * 86400:
            out.append(t["id"])
    return out
