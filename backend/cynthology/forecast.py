"""Forecasts: see trouble coming instead of finding it.

Volumes: the used space of each volume is already sampled every hour (metrics.py). From the last 30 days the
forecast takes one point a day and takes the average daily growth, leaving out one-off jumps and clean-ups
(a day far off the usual change and bigger than 1% of the volume), then says when the volume would be full at that pace. Fewer than a week
of history, or a volume that isn't growing: no date.

Drives: once a day each drive's warning-sign counters (SMART reallocated / pending / uncorrectable sectors, cable
CRC errors; NVMe media errors and wear) are kept, for a year. A counter that is *rising* says more than one that
is merely not zero: the forecast flags drives whose bad-sector counts grew on more than one day or by a lot in
a week, cables that keep producing errors, and SSDs heading for the end of their rated wear - before the drive
itself declares failure.

Both feed the health checks (alerts) and Storage Manager.
"""
import json
import os
import sqlite3
import statistics
import time

from fastapi import APIRouter, Depends

from .auth import require_admin
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/forecast", tags=["forecast"])
DB = os.path.join(STATE_DIR, "drive-history.db")
DAY = 86400
WARN_DAYS = 60            # a volume full within this many days: warning
CRIT_DAYS = 14
SETTLED_DAYS = 14         # less history than this: the pace may just be the first big copy onto a new volume
SECTOR_COUNTERS = ("reallocated", "pending", "offline_uncorrectable", "reported_uncorrect", "media_errors")


# ---------- volumes (pure; unit tested) ----------

def daily(points: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """(ts, used) samples -> the last sample of each day."""
    out: dict[int, tuple[int, int]] = {}
    for ts, used in sorted(points):
        out[ts // DAY] = (ts, used)
    return [out[k] for k in sorted(out)]


def growth_per_day(pts: list[tuple[int, int]], size: int) -> float:
    """Average daily growth, leaving out one-off jumps (a big copy, a clean-up): a day whose change is far from
    the usual one (more than 5 x the median deviation) and bigger than 1% of the volume doesn't count."""
    diffs = [((b[1] - a[1]) / (b[0] - a[0]) * DAY, b[0] - a[0]) for a, b in zip(pts, pts[1:]) if b[0] > a[0]]
    if not diffs:
        return 0.0
    vals = [d for d, _ in diffs]
    med = statistics.median(vals)
    mad = statistics.median(abs(v - med) for v in vals)
    keep = [(d, span) for d, span in diffs if not (abs(d - med) > 5 * mad and abs(d - med) > size * 0.01)]
    if not keep:
        return med
    return sum(d * span for d, span in keep) / sum(span for _, span in keep)


def volume_forecast(points: list[tuple[int, int]], size: int, now: float) -> dict:
    d = daily([p for p in points if p[0] >= now - 30 * DAY])
    used = d[-1][1] if d else None
    out = {"used": used, "size": size, "per_day": None, "full_at": None, "days_left": None, "days_of_history": len(d)}
    if len(d) < 7 or used is None:
        out["note"] = "needs a week of history"
        return out
    slope = growth_per_day(d, size)
    out["per_day"] = int(slope)
    # growing less than 0.01% of the volume a day: effectively steady
    if slope <= max(size * 0.0001, 1 << 20):
        out["note"] = "not filling up"
        return out
    days = (size - used) / slope
    out["days_left"] = round(max(days, 0), 1)
    out["full_at"] = int(now + days * DAY)
    return out


# ---------- drives ----------

def connect(path: str | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or DB, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS drives (day INTEGER, serial TEXT, name TEXT, model TEXT, counters TEXT,"
               " PRIMARY KEY (day, serial))")
    return db


def record_drive(db: sqlite3.Connection, d: dict, counters: dict, now: float | None = None) -> None:
    """Called by the health check for every drive it reads (several times a day: the day's last reading wins)."""
    if not counters or not d.get("serial"):      # (no serial: sdX names change between boots - one drive's
        return                                      #  history would carry on as another's)
    day = int((now or time.time()) // DAY)
    db.execute("INSERT OR REPLACE INTO drives VALUES (?, ?, ?, ?, ?)",
               (day, d["serial"], d["name"], d.get("model", ""), json.dumps(counters)))
    db.execute("DELETE FROM drives WHERE day < ?", (day - 400,))
    db.commit()


def history(db: sqlite3.Connection, serial: str) -> list[tuple[int, dict]]:
    return [(day, json.loads(c)) for day, c in
            db.execute("SELECT day, counters FROM drives WHERE serial = ? ORDER BY day", (serial,)).fetchall()]


def drive_trend(hist: list[tuple[int, dict]], today: int) -> list[dict]:
    """Findings for one drive from its daily counters (pure; unit tested)."""
    out = []
    if len(hist) < 2:
        return out
    last = hist[-1][1]
    month = [h for h in hist if h[0] >= today - 30]
    week = [h for h in hist if h[0] >= today - 7]

    def rise(rows, key):
        vals = [r[1][key] for r in rows if key in r[1]]
        return (vals[-1] - vals[0]) if len(vals) >= 2 else 0

    def days_up(rows, key):
        vals = [r[1][key] for r in rows if key in r[1]]
        return sum(1 for a, b in zip(vals, vals[1:]) if b > a)

    for key in SECTOR_COUNTERS:
        r30, r7, up = rise(month, key), rise(week, key), days_up(month, key)
        label = {"reallocated": "reallocated sectors", "pending": "sectors waiting to be reallocated",
                 "offline_uncorrectable": "unreadable sectors", "reported_uncorrect": "read errors it couldn't correct",
                 "media_errors": "media errors"}[key]
        if r7 >= 8 or (up >= 2 and r30 > 0):
            first = next(r[1][key] for r in month if key in r[1])
            out.append({"level": "critical" if r7 >= 50 or last.get(key, 0) >= 100 else "warning", "key": key,
                        "title": f"{label} are rising",
                        "detail": f"{label[0].upper() + label[1:]} went from {first} to {last.get(key)} in the last "
                                  f"{min(30, today - month[0][0])} days. A drive that keeps finding bad spots usually gets worse: "
                                  "check that your backups are current and plan a replacement."})
    c30 = rise(month, "crc_errors")
    if c30 > 0 and days_up(month, "crc_errors") >= 2:
        out.append({"level": "warning", "key": "crc_errors", "title": "cable errors keep happening",
                    "detail": f"{c30} transfer (CRC) errors in the last 30 days, on several days. That's almost always the "
                              "SATA cable or backplane slot, not the drive: reseat or replace the cable."})
    wear = [(d, c["percentage_used"]) for d, c in hist if "percentage_used" in c]
    if wear:
        pct = wear[-1][1]
        recent = [w for w in wear if w[0] >= today - 90]
        per_day = (recent[-1][1] - recent[0][1]) / max(recent[-1][0] - recent[0][0], 1) if len(recent) >= 2 else 0
        if pct >= 90:
            out.append({"level": "critical" if pct >= 100 else "warning", "key": "wear", "title": f"SSD is {pct}% worn",
                        "detail": "It has used up most of its rated writes. It may keep working for a while, but plan a replacement."})
        elif per_day > 0 and (100 - pct) / per_day < 365:
            out.append({"level": "warning", "key": "wear", "title": "SSD wearing out within a year",
                        "detail": f"{pct}% of its rated writes used, about {per_day * 30:.1f}% more each month: at this pace it "
                                  f"reaches 100% in about {int((100 - pct) / per_day / 30)} months."})
    spare = [(d, c["available_spare"]) for d, c in hist if "available_spare" in c]
    if spare and spare[-1][1] < 20:
        out.append({"level": "warning", "key": "spare", "title": f"SSD spare blocks down to {spare[-1][1]}%",
                    "detail": "The SSD is running out of spare blocks to replace worn ones."})
    return out


# ---------- for health.py and the API ----------

def volume_forecasts(now: float | None = None) -> list[dict]:
    from . import metrics
    from .storage import load_pools
    now = now or time.time()
    db = metrics.connect()
    try:
        rows = db.execute("SELECT ts, pool, used, size FROM volumes WHERE ts >= ? ORDER BY ts", (int(now - 31 * DAY),)).fetchall()
    finally:
        db.close()
    by: dict[str, dict] = {}
    for ts, pool, used, size in rows:
        v = by.setdefault(pool, {"points": [], "size": size})
        v["points"].append((ts, used))
        v["size"] = size
    out = []
    for p in load_pools():
        name = p.get("name") or p["mount"]
        v = by.get(name)
        if not v:
            continue
        out.append({"name": name, "label": p.get("label") or name, "id": p.get("id"), **volume_forecast(v["points"], v["size"], now)})
    return out


def health_issues(now: float | None = None) -> dict:
    issues = {}
    try:
        for v in volume_forecasts(now):
            dl = v.get("days_left")
            if dl is None or dl > WARN_DAYS:
                continue
            when = time.strftime("%d %B %Y", time.localtime(v["full_at"]))
            young = (v.get("days_of_history") or 0) < SETTLED_DAYS
            # (a young volume still warns - it might really be filling that fast - but yellow, not red: on a new
            # NAS the pace is usually just the first big copy, and it settles once normal days outnumber it)
            issues[f"forecast-{v['name']}-full"] = {
                "level": "critical" if dl <= CRIT_DAYS and not young else "warning",
                "title": f"{v['label']} will be full in about {int(dl)} days",
                "detail": f"At the pace of the last weeks ({_fmt(v['per_day'])} a day) {v['label']} fills up around {when}. "
                          "Free up space, add a drive, or move data elsewhere. If you've just been copying a lot of "
                          "data on, this settles by itself after about a week of normal use."}
    except Exception:  # noqa: BLE001
        pass
    try:
        db = connect()
        try:
            today = int((now or time.time()) // DAY)
            for serial, name, model in db.execute(
                    "SELECT serial, name, model FROM drives WHERE day >= ? GROUP BY serial", (today - 3,)).fetchall():
                for f in drive_trend(history(db, serial), today):
                    issues[f"forecast-disk-{serial}-{f['key']}"] = {
                        "level": f["level"], "title": f"Drive {name}: {f['title']}",
                        "detail": f"{model} (serial {serial}): {f['detail']}"}
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        pass
    return issues


def _fmt(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} PB"


@router.get("")
def get_forecast(_=Depends(require_admin)):
    from . import storage
    now = time.time()
    today = int(now // DAY)
    vols = volume_forecasts(now)
    drives = []
    db = connect()
    try:
        for d in storage.list_disks():
            if d.get("system"):
                continue
            serial = d.get("serial") or d["name"]
            h = history(db, serial)
            drives.append({"name": d["name"], "model": d.get("model", ""), "serial": serial, "days": len(h),
                           "findings": drive_trend(h, today),
                           "latest": h[-1][1] if h else {},
                           "series": {k: [[day, c.get(k)] for day, c in h[-90:] if k in c]
                                      for k in ("reallocated", "pending", "crc_errors", "media_errors", "percentage_used")}})
    finally:
        db.close()
    return {"volumes": vols, "drives": drives, "dev": DEV}
