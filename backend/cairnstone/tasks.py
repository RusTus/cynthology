"""Task Scheduler (Control Panel > Task Scheduler): your own scripts, SMART tests, recycle-bin cleanup.

Each task is a systemd timer + service pair (cyn-task-<id>), so it survives reboots and missed runs
(Persistent=true). The service runs `python3 -m cairnstone.tasks run <id>`, which records the output,
exit code and time, and sends an alert email when a task fails (if notifications are set up).

Drives in SMART tasks are stored by serial number - device names (sda, sdb...) change between boots.
"""
import json
import os
import re
import secrets
import stat
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, run, STATE_DIR, valid_name, write_atomic, write_json

router = APIRouter(prefix="/api/tasks", tags=["tasks"])
DIR = os.path.join(STATE_DIR, "tasks")
CFG = os.path.join(DIR, "tasks.json")
UNIT_DIR = os.path.join(STATE_DIR, "units") if DEV else "/etc/systemd/system"
KINDS = {"script": "Run a script", "smart": "S.M.A.R.T. test", "recycle": "Empty recycle bins"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
os.makedirs(DIR, mode=0o700, exist_ok=True)


class Schedule(BaseModel):
    every: str = "daily"           # hourly | daily | weekly | monthly | boot
    time: str = "03:00"            # HH:MM (minute only for hourly)
    days: list[str] = []           # weekly: mon..sun
    day_of_month: int = 1          # monthly


class Task(BaseModel):
    id: str = ""
    name: str
    kind: str = "script"
    enabled: bool = True
    schedule: Schedule = Schedule()
    notify_on_failure: bool = True
    # script
    script: str = ""
    user: str = "root"
    # smart
    test: str = "short"            # short | long
    disks: list[str] = []          # serial numbers; empty = all data drives
    # recycle
    shares: list[str] = []         # empty = all shared folders
    older_than_days: int = 30


def load() -> list[dict]:
    try:
        return json.load(open(CFG))
    except (OSError, ValueError):
        return []


def save(items: list[dict]) -> None:
    write_json(CFG + ".new", items, indent=1)
    os.replace(CFG + ".new", CFG)


def on_calendar(s: dict) -> str | None:
    """systemd OnCalendar= for a schedule (pure; unit tested). None = at boot."""
    every = s.get("every", "daily")
    if every == "boot":
        return None
    hh, mm = (s.get("time") or "03:00").split(":")
    hh, mm = int(hh), int(mm)
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise HTTPException(400, "time must be HH:MM")
    if every == "hourly":
        return f"*-*-* *:{mm:02d}:00"
    if every == "daily":
        return f"*-*-* {hh:02d}:{mm:02d}:00"
    if every == "weekly":
        days = [d for d in DAYS if d in (s.get("days") or [])]
        if not days:
            raise HTTPException(400, "choose at least one day")
        return f"{','.join(d.capitalize() for d in days)} *-*-* {hh:02d}:{mm:02d}:00"
    if every == "monthly":
        dom = int(s.get("day_of_month") or 1)
        if not 1 <= dom <= 28:
            raise HTTPException(400, "day of the month: 1-28 (so it exists in every month)")
        return f"*-*-{dom:02d} {hh:02d}:{mm:02d}:00"
    raise HTTPException(400, "bad schedule")


def describe(s: dict) -> str:
    every = s.get("every")
    if every == "boot":
        return "At startup"
    if every == "hourly":
        return f"Every hour at :{s['time'].split(':')[1]}"
    if every == "weekly":
        return f"{', '.join(d.capitalize() for d in s.get('days', []))} at {s['time']}"
    if every == "monthly":
        return f"Day {s.get('day_of_month', 1)} of every month at {s['time']}"
    return f"Every day at {s['time']}"


def _unit(t: dict) -> str:
    return f"cyn-task-{t['id']}"


def install_units(t: dict) -> None:
    unit = _unit(t)
    service = (f"[Unit]\nDescription=Cairnstone task: {re.sub(r"[\x00-\x1f\x7f%]+", " ", t['name'])}\n\n[Service]\nType=oneshot\n"
               f"WorkingDirectory=/opt/cairnstone/backend\nEnvironment=CYN_STATE={STATE_DIR}\n"
               f"ExecStart=/usr/bin/python3 -m cairnstone.tasks run {t['id']}\n")
    cal = on_calendar(t["schedule"])
    timer = (f"[Unit]\nDescription=Cairnstone task timer: {re.sub(r"[\x00-\x1f\x7f%]+", " ", t['name'])}\n\n[Timer]\n" +
             (f"OnCalendar={cal}\nPersistent=true\n" if cal else "OnBootSec=2min\n") +
             f"Unit={unit}.service\n\n[Install]\nWantedBy=timers.target\n")
    os.makedirs(UNIT_DIR, exist_ok=True)
    for name, text in ((f"{unit}.service", service), (f"{unit}.timer", timer)):
        write_atomic(os.path.join(UNIT_DIR, name), text)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable" if t.get("enabled", True) else "disable", "--now", f"{unit}.timer"], check=False)


def remove_units(t: dict) -> None:
    unit = _unit(t)
    run(["systemctl", "disable", "--now", f"{unit}.timer"], check=False)
    for name in (f"{unit}.service", f"{unit}.timer"):
        p = os.path.join(UNIT_DIR, name)
        if os.path.exists(p):
            os.remove(p)
    run(["systemctl", "daemon-reload"], check=False)


def _history_file(tid: str) -> str:
    return os.path.join(DIR, f"{tid}.history.json")


def history(tid: str) -> list[dict]:
    try:
        return json.load(open(_history_file(tid)))
    except (OSError, ValueError):
        return []


def _record(tid: str, entry: dict) -> None:
    h = ([entry] + history(tid))[:20]
    write_json(_history_file(tid), h)


# ---------- the jobs ----------

def _sh(cmd: list[str], timeout: int = 6 * 3600) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr)


def do_script(t: dict) -> tuple[int, str]:
    """The script goes to bash on stdin (no file a non-root user would need to read)."""
    script = t["script"].replace("\r\n", "\n")
    if t["user"] == "root":
        cmd, cwd = ["bash", "-s"], "/root"
    else:
        import pwd
        cmd, cwd = ["runuser", "-u", t["user"], "--", "bash", "-s"], pwd.getpwnam(t["user"]).pw_dir
        cwd = cwd if os.path.isdir(cwd) else "/tmp"
    r = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=6 * 3600, cwd=cwd)
    return r.returncode, r.stdout + r.stderr


def do_smart(t: dict) -> tuple[int, str]:
    from .storage import list_disks
    disks = list_disks()
    disks = [d for d in disks if d.get("serial") in t["disks"]] if t["disks"] else [d for d in disks if not d.get("system")]
    if not disks:
        return 1, "none of the selected drives is connected"
    out, rc = [], 0
    for d in disks:
        info = json.loads(subprocess.run(["smartctl", "-j", "-i", d["path"]], capture_output=True, text=True).stdout or "{}")
        if not (info.get("smart_support") or {}).get("available") and "nvme" not in d["name"]:
            out.append(f"{d['name']} ({d.get('model') or '?'}): no S.M.A.R.T. support - skipped")
            if t["disks"]:
                rc = 1            # a drive the user picked can't be tested
            continue
        code, text = _sh(["smartctl", "-t", t.get("test", "short"), d["path"]], timeout=60)
        msg = next((ln.strip() for ln in text.splitlines() if "Testing has begun" in ln or "Please wait" in ln), "")
        out.append(f"{d['name']} ({d.get('model') or '?'} {d.get('serial') or ''}): {msg or 'could not start the test'}")
        if code & 0b11 or not msg:
            rc = 1
    out.append("The test runs inside the drive; results appear in Storage Manager → Drives (and an alert if a drive fails it).")
    return rc, "\n".join(out)


RECYCLE_SEEN = None                # (sqlite file: when each item in a recycle bin was first seen; set below)


def empty_bin(bin_: str, days: int, now: float | None = None, db_path: str | None = None) -> int:
    """Remove what has been in the recycle bin for at least `days` days. How long an item has been there is
    remembered from the first time it was seen in the bin. Something already there when it is first seen is
    dated by its change time (moving it in sets it) - never its modified time, which is how old the content is:
    a 2019 photo deleted today stays its full time - and never earlier than the folder it sits in (a folder
    moved in keeps its old contents' times). Folders the bin keeps for paths (#recycle/docs) don't hold their
    contents back. Works through open folders, never through links."""
    import sqlite3
    now = now or time.time()
    cutoff = now - days * 86400
    removed = 0
    if not days:                                 # (no age limit: everything goes)
        dirs_out: list[str] = []
        for top, dirs, names, dfd in os.fwalk(bin_, follow_symlinks=False):
            if top != bin_:
                dirs_out.append(top)
            for d in list(dirs):
                if os.path.islink(os.path.join(top, d)):
                    dirs.remove(d)
                    names.append(d)                    # (a link to a folder is removed like a file)
            for name in names:
                try:
                    os.unlink(name, dir_fd=dfd)
                    removed += 1
                except OSError:
                    pass
        for d in reversed(dirs_out):
            try:
                os.rmdir(d)
                removed += 1
            except OSError:
                pass
        return removed
    db = sqlite3.connect(db_path or RECYCLE_SEEN or os.path.join(STATE_DIR, "recycle-seen.db"), timeout=60)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS seen (path TEXT PRIMARY KEY, t REAL, c REAL)")
        db.execute("CREATE TEMP TABLE here (path TEXT PRIMARY KEY)")
        root = os.path.realpath(bin_)

        def first_seen(path: str, st: os.stat_result, parent: float) -> float:
            row = db.execute("SELECT t, c FROM seen WHERE path = ?", (path,)).fetchone()
            if row and st.st_ctime == row[1]:
                return row[0]
            # first seen - or changed since (taken out and put back, a new item of the same name): from now on
            t = min(now, max(st.st_ctime, parent if not row else 0))
            db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?)", (path, t, st.st_ctime))
            return t

        when: dict[str, float] = {root: 0.0}
        old_dirs: list[str] = []
        for top, dirs, names, dfd in os.fwalk(root, follow_symlinks=False):
            parent = when.get(top, 0.0)
            for d in list(dirs):
                full = os.path.join(top, d)
                try:
                    st = os.stat(d, dir_fd=dfd, follow_symlinks=False)
                except OSError:
                    dirs.remove(d)
                    continue
                if stat.S_ISLNK(st.st_mode):
                    dirs.remove(d)
                    names.append(d)                    # (a link to a folder is removed like a file)
                    continue
                db.execute("INSERT OR IGNORE INTO here VALUES (?)", (full,))
                when[full] = first_seen(full, st, parent)
                if when[full] <= cutoff:
                    old_dirs.append(full)
            for name in names:
                full = os.path.join(top, name)
                try:
                    st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                except OSError:
                    continue
                if first_seen(full, st, parent) <= cutoff:
                    try:
                        os.unlink(name, dir_fd=dfd)
                        removed += 1
                        continue                         # (gone: forgotten below)
                    except OSError:
                        pass
                db.execute("INSERT OR IGNORE INTO here VALUES (?)", (full,))
        for d in reversed(old_dirs):                # (deepest first; only old folders left empty)
            try:
                os.rmdir(d)
                removed += 1
                db.execute("DELETE FROM here WHERE path = ?", (d,))
            except OSError:
                pass
        # forget what is no longer in this bin (removed, restored, or emptied by hand)
        db.execute("DELETE FROM seen WHERE (path = ? OR substr(path, 1, ?) = ?) AND path NOT IN (SELECT path FROM here)",
                   (root, len(root) + 1, root + "/"))
        db.commit()
    finally:
        db.close()
    return removed


def do_recycle(t: dict) -> tuple[int, str]:
    from . import shares as shares_mod
    days = max(0, int(t.get("older_than_days") or 0))
    out, rc = [], 0
    for s in shares_mod.load():
        if t["shares"] and s["name"] not in t["shares"]:
            continue
        bin_ = os.path.join(s["path"], "#recycle")
        if not os.path.isdir(bin_):
            continue
        n = empty_bin(bin_, days)
        out.append(f"{s['name']}: removed {n} item(s)")
    return rc, "\n".join(out) or "no recycle bins"


def run_task(tid: str) -> dict:
    t = next((x for x in load() if x["id"] == tid), None)
    if not t:
        raise SystemExit(f"no task {tid}")
    started = time.time()
    try:
        code, output = {"script": do_script, "smart": do_smart, "recycle": do_recycle}[t["kind"]](t)
    except subprocess.TimeoutExpired:
        code, output = 124, "stopped: took longer than 6 hours"
    except Exception as e:
        code, output = 1, f"error: {e}"
    entry = {"started": int(started), "duration": round(time.time() - started, 1), "exit_code": code, "output": output[-20000:]}
    _record(tid, entry)
    if code != 0 and t.get("notify_on_failure", True):
        from .backup import _alert
        _alert({"name": t["name"]}, "warning", f"Scheduled task '{t['name']}' failed (exit code {code})", output[-2000:])
    return entry


# ---------- API ----------

def _validate(body: Task) -> None:
    if not body.name.strip() or len(body.name) > 80:
        raise HTTPException(400, "give the task a name")
    if body.kind not in KINDS:
        raise HTTPException(400, "unknown task type")
    on_calendar(body.schedule.model_dump())
    if body.kind == "script":
        if not body.script.strip():
            raise HTTPException(400, "enter the script to run")
        if body.user != "root":
            valid_name(body.user, "user")
            import pwd
            try:
                pwd.getpwnam(body.user)
            except KeyError:
                if not DEV:
                    raise HTTPException(400, f"no user {body.user}")
    if body.kind == "smart" and body.test not in ("short", "long"):
        raise HTTPException(400, "test must be short or long")
    if body.kind == "recycle" and not 0 <= body.older_than_days <= 3650:
        raise HTTPException(400, "days: 0-3650")


def _view(t: dict) -> dict:
    h = history(t["id"])
    nxt = None
    if not DEV and t.get("enabled", True):
        r = subprocess.run(["systemctl", "show", f"{_unit(t)}.timer", "-p", "NextElapseUSecRealtime", "--value"], capture_output=True, text=True)
        nxt = r.stdout.strip() or None
    return {**t, "when": describe(t["schedule"]), "last": h[0] if h else None, "next": nxt,
            "running": not DEV and subprocess.run(["systemctl", "is-active", "--quiet", f"{_unit(t)}.service"]).returncode == 0}


@router.get("")
def list_tasks(_=Depends(require_admin)):
    return {"tasks": [_view(t) for t in load()], "kinds": KINDS}


@router.post("")
def save_task(body: Task, _=Depends(require_admin)):
    _validate(body)
    if body.id and not re.fullmatch(r"[0-9a-f]{8}", body.id):
        raise HTTPException(400, "bad task id")       # (ids are generated here; they end up in unit file names)
    body.name = re.sub(r"[\x00-\x1f\x7f%]+", " ", body.name).strip()   # one line, no systemd % specifiers
    items = load()
    if body.id and not any(x["id"] == body.id for x in items):
        raise HTTPException(404, "no such task")
    t = body.model_dump()
    t["id"] = body.id or secrets.token_hex(4)
    items = [x for x in items if x["id"] != t["id"]] + [t]
    save(items)
    if not DEV:
        install_units(t)
    return _view(t)


@router.delete("/{tid}")
def delete_task(tid: str, _=Depends(require_admin)):
    t = next((x for x in load() if x["id"] == tid), None)
    if not t:
        raise HTTPException(404, "no such task")
    if not DEV:
        remove_units(t)
    save([x for x in load() if x["id"] != tid])
    for p in (_history_file(tid), os.path.join(DIR, f"{tid}.sh")):
        if os.path.exists(p):
            os.remove(p)
    return {"ok": True}


@router.post("/{tid}/run")
def run_now(tid: str, _=Depends(require_admin)):
    t = next((x for x in load() if x["id"] == tid), None)
    if not t:
        raise HTTPException(404, "no such task")
    if DEV:
        return run_task(tid)
    run(["systemctl", "start", "--no-block", f"{_unit(t)}.service"])
    return {"ok": True}


@router.get("/{tid}/history")
def get_history(tid: str, _=Depends(require_admin)):
    return history(tid)


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["run"] and len(sys.argv) == 3:
        e = run_task(sys.argv[2])
        print(e["output"])
        sys.exit(0 if e["exit_code"] == 0 else 1)
