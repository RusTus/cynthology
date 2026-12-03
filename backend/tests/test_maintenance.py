"""Data scrubbing and drive self-tests: on unless switched off, never right after an update."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import settings, storage  # noqa: E402

DAY = 86400


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "MAINT", str(tmp_path / "maint.json"))
    conf = {}
    monkeypatch.setattr(settings, "get", lambda k, d=None: conf.get(k, d))
    return conf


def test_scrub_on_by_default_but_not_right_away(env, monkeypatch):
    started = []
    monkeypatch.setattr(storage, "pools", lambda: [{"id": 1, "mount": "/volume1", "status": "healthy"},
                                                  {"id": 2, "mount": "/volume2", "status": "degraded"}])
    monkeypatch.setattr(storage, "scrub_status", lambda p: {"supported": True, "state": "never"})
    monkeypatch.setattr(storage, "run", lambda cmd, check=True: started.append(cmd))
    t0 = 1_800_000_000
    assert storage.scrub_schedule() == "monthly"
    assert storage.scrub_due(t0) == [] and storage.scrub_due(t0 + 20 * DAY) == []
    assert storage.scrub_due(t0 + 31 * DAY) == [1]                         # (a month later; never the degraded pool)
    assert started[0][:4] == ["btrfs", "scrub", "start", "-c"]
    env["scrub_schedule"] = "off"                                         # (switched off: stays off)
    assert storage.scrub_due(t0 + 400 * DAY) == []


def test_self_tests_weekly_short_monthly_long(env, monkeypatch):
    monkeypatch.setattr(storage, "list_disks", lambda: [
        {"name": "sda", "serial": "A", "in_use": True}, {"name": "sdb", "serial": "B", "in_use": False}])
    ran = []
    start = lambda d, kind: ran.append((d["name"], kind)) or True       # noqa: E731
    t0 = 1_800_000_000
    assert storage.smart_due(t0, start) == ["sda: short"]                 # (sdb: not in use - left alone)
    assert storage.smart_due(t0 + DAY, start) == []
    assert storage.smart_due(t0 + 7 * DAY, start) == ["sda: long"]        # (first long test a week in)
    assert storage.smart_due(t0 + 8 * DAY, start) == []
    assert storage.smart_due(t0 + 14 * DAY, start) == ["sda: short"]
    assert storage.smart_due(t0 + 38 * DAY, start) == ["sda: long"]
    env["smart_tests"] = "off"
    assert storage.smart_due(t0 + 100 * DAY, start) == []
