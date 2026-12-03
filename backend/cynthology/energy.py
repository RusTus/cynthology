"""Energy (Hardware & Power > Energy): what the NAS draws, what that costs a month, and how much the drives sleep.

Watts come from the best source there is:
- measured by the UPS, when the administrator says the NAS is the only thing plugged into it (ups.realpower, or
  its load % of its rated power);
- otherwise estimated: the processor's own energy counter (Intel/AMD RAPL) where it has one, plus each hard drive
  by its state (spinning or asleep - asked without waking it), plus a base for the board, memory, fans and power
  supply losses (adjustable: a plug-in power meter tells you the real number once).

One sample a minute into <state>/energy.db: minutes for 31 days, a line per day (energy, and per drive the minutes
awake and how often it spun up) for 400 days.
"""
import datetime
import glob
import json
import os
import sqlite3
import threading
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .auth import current_user, require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/energy", tags=["energy"])
DB = os.path.join(STATE_DIR, "energy.db")
CFG = os.path.join(STATE_DIR, "energy.json")
STEP = 60
HDD_SPIN, HDD_SLEEP, SSD = 5.5, 0.8, 1.5          # W per drive (typical 3.5" NAS drive idle / standby; an SSD)
RAPL = "/sys/class/powercap/intel-rapl:0/energy_uj"   # (also AMD on recent kernels)
_lock = threading.Lock()
_started = False


def load() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"price": float(c.get("price", 0.30)), "currency": c.get("currency", "$"), "base_watts": float(c.get("base_watts", 18)),
            "source": c.get("source", "estimate")}


def connect(path: str | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or DB, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, watts REAL, cpu REAL, source TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS drives (ts INTEGER, name TEXT, awake INTEGER, PRIMARY KEY (ts, name))")
    db.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, wh REAL, minutes INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS drive_days (day TEXT, name TEXT, awake_min INTEGER, minutes INTEGER, spinups INTEGER,"
               " PRIMARY KEY (day, name))")
    return db


# ---------- one sample ----------

class Rapl:
    """The processor package's energy counter -> average watts since the last reading."""
    def __init__(self, path: str = RAPL):
        self.path, self.last = path, None
        try:
            self.wrap = int(open(os.path.join(os.path.dirname(path), "max_energy_range_uj")).read())
        except (OSError, ValueError):
            self.wrap = 2 ** 32

    def watts(self, now: float) -> float | None:
        try:
            uj = int(open(self.path).read())
        except (OSError, ValueError):
            return None
        prev, self.last = self.last, (now, uj)
        if not prev or now <= prev[0]:
            return None
        d = uj - prev[1]
        if d < 0:
            d += self.wrap
        return d / 1e6 / (now - prev[0])


def drive_awake() -> dict[str, bool | None]:
    from . import hardware
    if DEV:
        h = datetime.datetime.now().hour
        return {"sda": True, "sdb": 8 <= h < 23, "sdc": 8 <= h < 23, "sdd": None}
    return {d["name"]: {"spinning": True, "asleep": False}.get(d["state"]) for d in hardware.drive_states()}


def ssd_count() -> int:
    try:
        from .storage import list_disks
        return sum(1 for d in list_disks() if not d.get("rota") and not d.get("usb"))
    except Exception:  # noqa: BLE001
        return 0


def ups_watts() -> float | None:
    from . import ups
    s = ups.status()
    if not s.get("connected"):
        return None
    if s.get("realpower"):
        return s["realpower"]
    nominal = s.get("realpower_nominal") or ((s.get("power_nominal") or 0) * 0.6)    # (VA -> W at a typical power factor)
    if s.get("load") is not None and nominal:
        return s["load"] / 100 * nominal
    return None


def estimate(cfg: dict, cpu: float | None, awake: dict, ssds: int) -> float:
    """Pure; unit tested."""
    if cpu is None:
        import psutil
        cpu = 4 + psutil.cpu_percent(interval=None) / 100 * 25            # (no counter: a mid-range processor)
    drives = sum(HDD_SPIN if a is not False else HDD_SLEEP for a in awake.values())
    return cfg["base_watts"] + cpu + drives + ssds * SSD


# ---------- the daily lines ----------

def roll_day(db: sqlite3.Connection, day: str) -> None:
    """(Re)compute one day's line from its minutes: energy, and per drive minutes awake and spin-ups."""
    start = int(datetime.datetime.strptime(day, "%Y-%m-%d").timestamp())
    end = start + 86400 + 3600              # (+1 h: a day with a clock change is 25 h)
    rows = [r for r in db.execute("SELECT ts, watts FROM samples WHERE ts >= ? AND ts < ? ORDER BY ts", (start, end))
            if datetime.date.fromtimestamp(r[0]).isoformat() == day]
    if rows:
        db.execute("INSERT OR REPLACE INTO days VALUES (?, ?, ?)", (day, sum(w for _, w in rows) * STEP / 3600, len(rows)))
    per: dict[str, list] = {}
    for ts, name, awake in db.execute("SELECT ts, name, awake FROM drives WHERE ts >= ? AND ts < ? ORDER BY ts", (start, end)):
        if datetime.date.fromtimestamp(ts).isoformat() == day:
            per.setdefault(name, []).append(awake)
    for name, states in per.items():
        ups = sum(1 for a, b in zip(states, states[1:]) if a == 0 and b == 1)
        db.execute("INSERT OR REPLACE INTO drive_days VALUES (?, ?, ?, ?, ?)", (day, name, sum(1 for s in states if s), len(states), ups))


def record(db: sqlite3.Connection, now: int, watts: float, cpu: float | None, source: str, awake: dict) -> None:
    ts = now // STEP * STEP
    db.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?)", (ts, round(watts, 2), cpu, source))
    db.executemany("INSERT OR REPLACE INTO drives VALUES (?, ?, ?)", [(ts, n, int(a)) for n, a in awake.items() if a is not None])
    db.execute("DELETE FROM samples WHERE ts < ?", (now - 31 * 86400,))
    db.execute("DELETE FROM drives WHERE ts < ?", (now - 31 * 86400,))
    cut = (datetime.date.fromtimestamp(now) - datetime.timedelta(days=400)).isoformat()
    db.execute("DELETE FROM days WHERE day < ?", (cut,))
    db.execute("DELETE FROM drive_days WHERE day < ?", (cut,))


def _loop() -> None:
    rapl = Rapl()
    rapl.watts(time.time())
    last_day, ssds, ssd_at = None, 0, 0.0
    while True:
        time.sleep(STEP - (time.time() % STEP))
        now = time.time()
        try:
            cfg = load()
            if now - ssd_at > 3600:
                ssds, ssd_at = ssd_count(), now
            cpu = rapl.watts(now)
            awake = drive_awake()
            w, src = None, "estimate"
            if cfg["source"] == "ups":
                w = ups_watts()
                src = "ups" if w is not None else "estimate"
            if w is None:
                w = estimate(cfg, cpu, awake, ssds)
            day = datetime.date.fromtimestamp(now).isoformat()
            with _lock:
                db = connect()
                with db:
                    record(db, int(now), w, cpu, src, awake)
                    roll_day(db, day)
                    if last_day and last_day != day:
                        roll_day(db, last_day)          # (finish yesterday)
                db.close()
            last_day = day
        except Exception as e:  # noqa: BLE001  (never takes the web interface down)
            print("energy:", e)


def start() -> None:
    global _started
    if _started or os.environ.get("CYN_NO_METRICS"):
        return
    _started = True
    threading.Thread(target=_loop, name="energy", daemon=True).start()


# ---------- what the page shows ----------

def summary(db: sqlite3.Connection, cfg: dict, now: float) -> dict:
    last = db.execute("SELECT ts, watts, source FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
    day = lambda d: (datetime.date.fromtimestamp(now) - datetime.timedelta(days=d)).isoformat()
    days = {d: (wh, m) for d, wh, m in db.execute("SELECT day, wh, minutes FROM days WHERE day >= ? ORDER BY day", (day(365),))}
    full = [wh * 1440 / m for d, (wh, m) in days.items() if m >= 60 and d != day(0)][-30:]     # (whole days, scaled)
    avg_w = (sum(w for (w,) in db.execute("SELECT watts FROM samples WHERE ts >= ?", (now - 7 * 86400,))) /
             max(1, db.execute("SELECT COUNT(*) FROM samples WHERE ts >= ?", (now - 7 * 86400,)).fetchone()[0]))
    kwh_day = (sum(full) / len(full) / 1000) if full else avg_w * 24 / 1000
    hours = [(ts, w) for ts, w in db.execute(
        "SELECT ts / 3600 * 3600, AVG(watts) FROM samples WHERE ts >= ? GROUP BY ts / 3600 ORDER BY 1", (now - 48 * 3600,))]
    drv = {}
    for d, name, awake, minutes, spinups in db.execute("SELECT * FROM drive_days WHERE day >= ? ORDER BY day", (day(6),)):
        x = drv.setdefault(name, {"name": name, "awake_min": 0, "minutes": 0, "spinups": 0, "today_spinups": 0})
        x["awake_min"] += awake
        x["minutes"] += minutes
        x["spinups"] += spinups
        if d == day(0):
            x["today_spinups"] = spinups
    for x in drv.values():
        x["asleep_pct"] = round(100 * (1 - x["awake_min"] / x["minutes"])) if x["minutes"] else None
        x["saved_kwh"] = round((x["minutes"] - x["awake_min"]) / 60 * (HDD_SPIN - HDD_SLEEP) / 1000, 2)
    return {"now": {"watts": last[1], "source": last[2], "time": last[0]} if last else None,
            "avg_watts": round(avg_w, 1), "kwh_day": round(kwh_day, 2), "kwh_month": round(kwh_day * 30.4, 1),
            "cost_month": round(kwh_day * 30.4 * cfg["price"], 2), "cost_year": round(kwh_day * 365 * cfg["price"], 0),
            "days": [{"day": d, "kwh": round(wh / 1000, 3), "complete": m >= 1380} for d, (wh, m) in days.items()][-60:],
            "hours": [{"ts": ts, "watts": round(w, 1)} for ts, w in hours],
            "drives": sorted(drv.values(), key=lambda x: x["name"])}


@router.get("")
def get_energy(_=Depends(current_user)):
    cfg = load()
    with _lock:
        db = connect()
        try:
            out = summary(db, cfg, time.time())
        finally:
            db.close()
    from . import ups
    try:
        u = ups.status()
    except Exception:  # noqa: BLE001
        u = {}
    from . import hardware
    return {**out, "settings": cfg, "ups_available": bool(u.get("connected")), "rapl": os.path.exists(RAPL),
            "hibernate_minutes": hardware.load().get("hibernate_minutes", 0),
            "assumed": {"hdd_spinning": HDD_SPIN, "hdd_asleep": HDD_SLEEP, "ssd": SSD}}


class Settings(BaseModel):
    price: float = Field(ge=0, le=10)
    currency: str = Field("$", max_length=4)
    base_watts: float = Field(18, ge=0, le=500)
    source: str = Field("estimate", pattern="^(estimate|ups)$")


@router.put("")
def put_energy(body: Settings, _=Depends(require_admin)):
    write_json(CFG, body.model_dump(), indent=1)
    return {"ok": True}


def dev_history() -> None:
    """(DEV: two weeks of made-up minutes, so the page can be tried)"""
    if os.path.exists(DB):
        return
    import math
    import random
    rnd = random.Random(7)
    db = connect()
    now = int(time.time())
    with db:
        for ts in range(now - 14 * 86400, now, STEP):
            hr = datetime.datetime.fromtimestamp(ts).hour
            night = not (8 <= hr < 23)
            awake = {"sda": True, "sdb": not night or rnd.random() < 0.03, "sdc": not night or rnd.random() < 0.03,
                     "sdd": 18 <= hr < 22 or (hr == 9 and datetime.datetime.fromtimestamp(ts).minute < 20)}
            cpu = 6 + 10 * max(0, math.sin((hr - 6) / 24 * 6.28)) + rnd.random() * 3
            record(db, ts, estimate(load(), cpu, awake, 1), cpu, "estimate", awake)
        for d in range(15):
            roll_day(db, (datetime.date.today() - datetime.timedelta(days=d)).isoformat())
    db.close()
