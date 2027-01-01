"""Energy: the estimate, the processor counter, the daily lines (energy, drive sleep, spin-ups) and what the page shows."""
import datetime
import os
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from cairnstone import energy  # noqa: E402

ADMIN = {"user": "chris", "admin": True}
CFG = {"price": 0.25, "currency": "€", "base_watts": 18, "source": "estimate"}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(energy, "DB", str(tmp_path / "energy.db"))
    monkeypatch.setattr(energy, "CFG", str(tmp_path / "energy.json"))
    d = energy.connect()
    yield d
    d.close()


def midnight(days_ago=0):
    return int(datetime.datetime.combine(datetime.date.today() - datetime.timedelta(days=days_ago), datetime.time()).timestamp())


def test_estimate():
    assert energy.estimate(CFG, 10, {"sda": True, "sdb": False}, 1) == 18 + 10 + 5.5 + 0.8 + 1.5
    assert energy.estimate(CFG, 10, {"sda": None}, 0) == 18 + 10 + 5.5          # (unknown counts as spinning)


def test_rapl_counter(tmp_path):
    f = tmp_path / "energy_uj"
    (tmp_path / "max_energy_range_uj").write_text("1000000000")
    f.write_text("5000000")
    r = energy.Rapl(str(f))
    assert r.watts(100) is None                                  # (first reading: nothing to compare)
    f.write_text("8000000")
    assert r.watts(110) == pytest.approx(0.3)                     # (3 J in 10 s)
    f.write_text("1000000")                                       # (wrapped)
    assert r.watts(120) == pytest.approx((1e9 - 8e6 + 1e6) / 1e6 / 10)
    assert energy.Rapl(str(tmp_path / "none")).watts(1) is None


def test_day_lines(db):
    start = midnight(1)
    for i in range(1440):                                         # a whole day at 30 W
        awake = {"sda": True, "sdb": not (120 <= i < 600) and not (700 <= i < 800)}   # (sdb sleeps twice)
        energy.record(db, start + i * 60, 30, None, "estimate", awake)
    day = datetime.date.fromtimestamp(start).isoformat()
    energy.roll_day(db, day)
    assert db.execute("SELECT wh, minutes FROM days WHERE day = ?", (day,)).fetchone() == (pytest.approx(720), 1440)
    rows = {r[1]: r[2:] for r in db.execute("SELECT * FROM drive_days WHERE day = ?", (day,))}
    assert rows["sda"] == (1440, 1440, 0)
    assert rows["sdb"] == (1440 - 480 - 100, 1440, 2)             # (minutes awake, minutes, spin-ups)


def test_summary(db):
    for d in range(1, 4):
        for i in range(0, 1440, 1):
            energy.record(db, midnight(d) + i * 60, 40, None, "estimate", {"sdb": i >= 480})
        energy.roll_day(db, datetime.date.fromtimestamp(midnight(d)).isoformat())
    now = time.time()
    energy.record(db, max(int(now) - 60, midnight(0)), 25, 7.5, "ups", {"sdb": True})   # (today, even just after midnight)
    energy.roll_day(db, datetime.date.today().isoformat())
    s = energy.summary(db, CFG, now)
    assert s["now"]["watts"] == 25 and s["now"]["source"] == "ups"
    assert s["kwh_day"] == pytest.approx(0.96)                     # (40 W x 24 h, from the whole days only)
    assert s["cost_month"] == pytest.approx(0.96 * 30.4 * 0.25, abs=0.01)
    assert [d["complete"] for d in s["days"]] == [True, True, True, False]
    sdb = s["drives"][0]
    assert sdb["name"] == "sdb" and sdb["spinups"] == 3 and sdb["asleep_pct"] == 33
    assert sdb["saved_kwh"] == pytest.approx(3 * 8 * 4.7 / 1000, abs=0.01)


def test_old_minutes_go(db):
    now = int(time.time())
    energy.record(db, now - 40 * 86400, 30, None, "estimate", {"sda": True})
    energy.record(db, now, 30, None, "estimate", {"sda": True})
    assert db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM drives").fetchone()[0] == 1


def test_ups_watts(monkeypatch):
    from cairnstone import ups
    for st, want in [({"connected": True, "realpower": 61.0}, 61.0),
                     ({"connected": True, "load": 10.0, "realpower_nominal": 900.0}, 90.0),
                     ({"connected": True, "load": 10.0, "power_nominal": 1500.0}, 90.0),
                     ({"connected": True, "load": 10.0}, None), ({"enabled": False}, None)]:
        monkeypatch.setattr(ups, "status", lambda st=st: st)
        assert energy.ups_watts() == want


def test_api(db):
    out = energy.get_energy(ADMIN)
    assert out["settings"]["price"] == 0.30 and out["now"] is None and out["assumed"]["hdd_spinning"] == 5.5
    energy.put_energy(energy.Settings(price=0.42, currency="£", base_watts=22, source="ups"), ADMIN)
    assert energy.load() == {"price": 0.42, "currency": "£", "base_watts": 22, "source": "ups"}
    with pytest.raises(ValidationError):
        energy.Settings(price=1, source="mains")
