import os

os.environ["CYN_DEV"] = "1"

from cynthology import forecast  # noqa: E402

DAY = 86400
GB = 10 ** 9
NOW = 1_800_000_000


def series(days, start_used, per_day, jitter=None):
    pts = []
    for d in range(days):
        for h in (3, 15):                       # (several samples a day: the day's last one counts)
            used = start_used + per_day * d + (jitter(d) if jitter else 0)
            pts.append((NOW - (days - d) * DAY + h * 3600, used))
    return pts


def test_steady_growth_gives_a_date():
    f = forecast.volume_forecast(series(30, 10_000 * GB, 40 * GB), 14_000 * GB, NOW)
    assert abs(f["per_day"] - 40 * GB) < GB
    assert 70 < f["days_left"] < 72 and f["full_at"] > NOW


def test_one_big_copy_or_cleanup_doesnt_skew_it():
    jump = lambda d: 2_000 * GB if d >= 20 else 0          # (one day: a 2 TB copy)
    f = forecast.volume_forecast(series(30, 5_000 * GB, 10 * GB, jump), 40_000 * GB, NOW)
    assert 8 * GB < f["per_day"] < 14 * GB
    drop = lambda d: -3_000 * GB if d >= 15 else 0         # (one day: a big clean-up)
    f = forecast.volume_forecast(series(30, 8_000 * GB, 10 * GB, drop), 40_000 * GB, NOW)
    assert 6 * GB < f["per_day"] < 14 * GB


def test_not_enough_history_or_not_growing():
    f = forecast.volume_forecast(series(5, 1000 * GB, 50 * GB), 2000 * GB, NOW)
    assert f["full_at"] is None and f["note"] == "needs a week of history"
    f = forecast.volume_forecast(series(30, 1000 * GB, 0), 40_000 * GB, NOW)
    assert f["full_at"] is None and f["note"] == "not filling up"
    f = forecast.volume_forecast(series(30, 1000 * GB, -5 * GB), 40_000 * GB, NOW)
    assert f["full_at"] is None
    # a weekly backup landing on the volume (+70 GB on Sundays only) still counts as growth
    weekly = lambda d: 70 * GB * (d // 7)
    f = forecast.volume_forecast(series(30, 1000 * GB, 0, weekly), 38_000 * GB, NOW)
    assert 8 * GB < f["per_day"] < 12 * GB


def hist(values, key="reallocated", start=1000):
    return [(start + i, {key: v}) for i, v in enumerate(values)]


def test_rising_bad_sectors_flagged():
    today = 1000 + 29
    f = forecast.drive_trend(hist([0] * 20 + [0, 2, 2, 5, 5, 5, 9, 9, 12, 16]), today)
    assert len(f) == 1 and f[0]["key"] == "reallocated" and f[0]["level"] == "warning"
    assert "from 0 to 16" in f[0]["detail"]
    # steady non-zero (an old, stable count): nothing
    assert forecast.drive_trend(hist([24] * 30), today) == []
    # one bump only: nothing yet
    assert forecast.drive_trend(hist([0] * 25 + [3] * 5), today) == []
    # a burst within a week: flagged even on one day; a big one is critical
    assert forecast.drive_trend(hist([0] * 27 + [60, 60, 60]), today)[0]["level"] == "critical"


def test_crc_and_ssd_wear():
    today = 1000 + 29
    f = forecast.drive_trend(hist([0] * 25 + [3, 3, 7, 7, 11], "crc_errors"), today)
    assert f and f[0]["key"] == "crc_errors" and "cable" in f[0]["detail"]
    worn = forecast.drive_trend(hist([91] * 30, "percentage_used"), today)
    assert worn[0]["key"] == "wear" and "91%" in worn[0]["title"]
    fast = forecast.drive_trend([(1000 + i, {"percentage_used": 40 + i // 3}) for i in range(30)], today)
    assert fast and fast[0]["title"] == "SSD wearing out within a year"
    assert forecast.drive_trend([(1000 + i, {"percentage_used": 5}) for i in range(30)], today) == []


def test_record_and_health_issues(tmp_path, monkeypatch):
    monkeypatch.setattr(forecast, "DB", str(tmp_path / "d.db"))
    monkeypatch.setattr(forecast, "volume_forecasts", lambda now=None: [
        {"name": "VOLUME1", "label": "Volume 1", "days_left": 20.0, "full_at": NOW + 20 * DAY, "per_day": 40 * GB}])
    db = forecast.connect()
    d = {"name": "sdc", "serial": "ZL0TEST", "model": "Test 14TB"}
    for i, v in enumerate([0, 0, 0, 4, 4, 9, 13]):
        forecast.record_drive(db, d, {"reallocated": v, "pending": 0}, now=NOW - (6 - i) * DAY)
    forecast.record_drive(db, d, {}, now=NOW)                  # (an empty reading changes nothing)
    db.close()
    issues = forecast.health_issues(now=NOW)
    assert issues["forecast-VOLUME1-full"]["level"] == "warning" and "20 days" in issues["forecast-VOLUME1-full"]["title"]
    assert issues["forecast-disk-ZL0TEST-reallocated"]["title"] == "Drive sdc: reallocated sectors are rising"


def test_young_volume_warns_yellow_not_red(monkeypatch):
    v = {"name": "VOLUME1", "label": "Volume 1", "days_left": 5.0, "full_at": NOW + 5 * DAY, "per_day": 2000 * GB}
    monkeypatch.setattr(forecast, "DB", "/nonexistent/d.db")
    monkeypatch.setattr(forecast, "volume_forecasts", lambda now=None: [dict(v, days_of_history=6)])
    i = forecast.health_issues(now=NOW)["forecast-VOLUME1-full"]
    assert i["level"] == "warning" and "settles by itself" in i["detail"]       # (just the first big copy, likely)
    monkeypatch.setattr(forecast, "volume_forecasts", lambda now=None: [dict(v, days_of_history=20)])
    assert forecast.health_issues(now=NOW)["forecast-VOLUME1-full"]["level"] == "critical"
