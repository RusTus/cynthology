import json
import os
import random
import shutil
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import backup, drill, shares  # noqa: E402


def node(path, size, mtime="2026-11-30T10:00:00.123456789Z"):
    return {"struct_type": "node", "type": "file", "path": path, "size": size, "mtime": mtime}


def test_pick_spread_and_limits():
    nodes = [node(f"/v/s/{i}.txt", 1000 + i) for i in range(500)] + [node(f"/v/s/big{i}.mkv", 50 << 20) for i in range(50)] + \
        [node("/v/s/huge.iso", 10 << 30), {"struct_type": "node", "type": "dir", "path": "/v/s/d"}, node("/v/s/empty", 0)]
    got = drill.pick(nodes, 20, random.Random(1))
    assert len(got) == 20 and len({g["path"] for g in got}) == 20
    assert all(0 < g["size"] <= drill.MAX_FILE for g in got)
    assert sum(g["size"] for g in got) <= drill.MAX_TOTAL
    assert any(g["size"] < 1 << 20 for g in got) and any(g["size"] >= 1 << 20 for g in got)
    assert drill.pick([], 20) == []


def test_mtime_nanoseconds():
    import datetime
    base = datetime.datetime(2026, 11, 30, 10, 0, tzinfo=datetime.timezone.utc).timestamp()
    assert drill._mtime("2026-11-30T10:00:00.123456789Z") == pytest.approx(base + 0.123456)
    assert drill._mtime("2026-11-30T10:00:00.5+01:00") == base - 3600 + 0.5
    assert drill._mtime("2026-11-30T10:00:00+01:00") == base - 3600
    assert drill._mtime("nonsense") is None


def test_stale():
    t = {"schedule": {"enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "time": "02:00"}}
    now = 1_800_000_000
    assert drill.stale(now - 86400, t, now) is None
    assert "3 days old" in drill.stale(now - 3 * 86400 - 10, t, now)
    weekly = {"schedule": {"enabled": True, "days": [6]}}
    assert drill.stale(now - 7 * 86400, weekly, now) is None and drill.stale(now - 9 * 86400, weekly, now)
    assert drill.stale(None, t, now) == "there is no backup version yet"
    assert drill.stale(now - 99 * 86400, {"schedule": {"enabled": False}}, now) is None


@pytest.fixture
def setup(tmp_path, monkeypatch):
    if not shutil.which("restic"):
        pytest.skip("restic not installed")
    d = tmp_path / "backup"
    d.mkdir()
    monkeypatch.setattr(backup, "DIR", str(d))
    monkeypatch.setattr(backup, "TASKS", str(d / "tasks.json"))
    monkeypatch.setattr(drill, "STATE_DIR", str(tmp_path / "state"))
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    for i in range(8):
        (docs / f"note{i}.txt").write_text(f"note {i}\n" * 50)
    (docs / "sub" / "big.bin").write_bytes(os.urandom(2 << 20))
    (docs / "Holiday [2019] *best*?.txt").write_text("pattern characters in the name\n" * 20)
    monkeypatch.setattr(shares, "load", lambda: [{"name": "docs", "path": str(docs)}])
    t = {"id": "t1", "name": "Nightly", "sources": ["docs"], "dest": {"type": "local", "path": str(tmp_path / "repo")},
         "schedule": {"enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "time": "02:00"}, "retention": {}, "exclude": []}
    json.dump([t], open(backup.TASKS, "w"))
    open(backup._pw_file("t1"), "w").write("drill-test-password")
    alerts = []
    monkeypatch.setattr(backup, "_alert", lambda t, level, title, detail: alerts.append((level, title, detail)))
    backup.do_backup("t1")
    assert backup.read_status("t1")["state"] == "success", open(backup._log_file("t1")).read()
    return tmp_path, docs, alerts


def test_drill_restores_and_matches(setup):
    tmp, docs, alerts = setup
    r = drill.run("t1")
    assert r["state"] == "ok", r
    assert r["files"] == 10 and r["match"] == 10 and not r["problems"]
    assert r["full_restore_seconds"] >= 0 and r["speed"] > 0
    assert backup.read_status("t1")["drill"]["state"] == "ok"
    assert not os.listdir(os.path.join(drill.STATE_DIR, "drill-work")) or not os.path.exists(os.path.join(drill.STATE_DIR, "drill-work", "t1"))
    assert alerts == []
    # a file edited since: still restored and verified, just not compared
    (docs / "note1.txt").write_text("edited")
    r = drill.run("t1")
    assert r["state"] == "ok" and r["changed"] == 1 and r["match"] == 9


def test_drill_catches_a_damaged_backup(setup):
    tmp, docs, alerts = setup
    packs = [os.path.join(dp, f) for dp, _, fs in os.walk(tmp / "repo" / "data") for f in fs]
    for p in packs:                        # (bit rot on the backup drive)
        os.chmod(p, 0o644)
        b = bytearray(open(p, "rb").read())
        for i in range(0, len(b), 97):
            b[i] ^= 0xFF
        open(p, "wb").write(bytes(b))
    r = drill.run("t1")
    assert r["state"] == "failed" and r["problems"]
    assert alerts and alerts[0][0] == "critical" and "fire drill" in alerts[0][1]


def test_due(setup, monkeypatch):
    now = time.time()
    assert drill.due(now) == ["t1"]                       # (never drilled)
    backup.write_status("t1", drill={"state": "ok", "started": int(now - 3 * 86400)})
    assert drill.due(now) == []
    assert drill.due(now + 5 * 86400) == ["t1"]
    tasks = backup.load_tasks()
    tasks[0]["drill"] = {"enabled": False}
    backup.save_tasks(tasks)
    assert drill.due(now + 30 * 86400) == []


def test_drill_waits_for_its_backup(setup):
    """Never at the same time as its backup (prune needs the repository to itself)."""
    import fcntl
    with open(os.path.join(backup.DIR, "t1.lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        assert drill.run("t1")["state"] == "skipped"
    assert drill.run("t1")["state"] == "ok"


def test_include_pattern():
    assert drill.pattern("/v/a [1]/b*?.txt") == "/v/a \\[1\\]/b\\*\\?.txt"
