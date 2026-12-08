"""Silent failures: things that go wrong must reach someone."""
import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import health, notify, storage  # noqa: E402


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "STATE_FILE", str(tmp_path / "health-state.json"))
    monkeypatch.setattr(health, "LOG_FILE", str(tmp_path / "alerts.json"))
    monkeypatch.setattr(notify, "OUTBOX", str(tmp_path / "alerts-unsent.json"))
    monkeypatch.setattr(storage, "list_disks", lambda: [])
    monkeypatch.setattr(health, "system_disk_issues", lambda: {})
    sent = []
    monkeypatch.setattr(notify, "_deliver", lambda level, title, detail: sent.append(title) or True)
    return tmp_path, sent


def pool(status, used=0, total=0):
    return {"id": 1, "label": "Volume 1", "mount": "/volume1", "status": status, "used": used, "total": total}


def test_unmounted_pool_alerts_and_does_not_resolve_fullness(st, monkeypatch):
    _, sent = st
    monkeypatch.setattr(storage, "pools", lambda: [pool("healthy", 92, 100)])
    health.run_check()
    assert sent == ["Volume 1 is 92% full"]
    monkeypatch.setattr(storage, "pools", lambda: [pool("not available")])
    changes = health.run_check()
    assert [c["title"] for c in changes] == ["Volume 1 is not available"]           # (no "Resolved: ...full")
    assert changes[0]["level"] == "critical"
    state = json.load(open(health.STATE_FILE))
    assert "pool-1-full" in state and "pool-1-unavailable" in state


def test_almost_full_is_its_own_critical_alert(st, monkeypatch):
    monkeypatch.setattr(storage, "pools", lambda: [pool("healthy", 98, 100)])
    issues = health.collect()
    assert issues["pool-1-full"]["level"] == "warning" and issues["pool-1-almost-full"]["level"] == "critical"


def test_mount_options(tmp_path):
    t = tmp_path / "mounts"
    t.write_text("/dev/sda1 / ext4 rw,relatime 0 0\n/dev/vg/data /volume1 btrfs rw,noatime 0 0\n"
                 "/dev/vg/data /volume1 btrfs ro,noatime 0 0\n")
    assert "ro" in health._mount_options("/volume1", str(t)) and health._mount_options("/volume9", str(t)) == []


def test_unsent_alerts_kept_and_sent_later(tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "OUTBOX", str(tmp_path / "out.json"))
    monkeypatch.setattr(health, "LOG_FILE", str(tmp_path / "alerts.json"))
    up = {"ok": False}
    got = []
    monkeypatch.setattr(notify, "_deliver", lambda lv, t, d: (got.append(t) or True) if up["ok"] else False)
    notify.notify("critical", "Volume 1 is degraded", "a drive failed")
    notify.notify("info", "Backup finished")                                # (info: not worth keeping)
    assert [w["title"] for w in notify._outbox()] == ["Volume 1 is degraded"]
    assert health.collect().get("alerts-unsent", {}).get("level") == "warning"
    assert notify.retry_unsent() is False and notify._outbox()                # (still down: kept)
    up["ok"] = True
    assert notify.retry_unsent() is True and got == ["Volume 1 is degraded"] and notify._outbox() == []


def test_full_system_disk_still_sends(tmp_path, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(health, "_log", full)
    got = []
    monkeypatch.setattr(notify, "_deliver", lambda lv, t, d: got.append(t) or True)
    notify.notify("critical", "The system disk is 99% full")
    assert got == ["The system disk is 99% full"]


def test_deliver_reports_failure(monkeypatch):
    monkeypatch.setattr(health, "load_smtp", lambda: {"enabled": True, "host": "mail.example.org", "to": "ops@example.org"})
    monkeypatch.setattr(notify, "recipients", lambda cfg, extra=None: "ops@example.org")

    def bad(*a, **k):
        raise OSError("535 authentication failed")
    monkeypatch.setattr(health, "send_mail", bad)
    monkeypatch.setattr(health, "_log", lambda e: None)
    monkeypatch.setattr(notify, "push", lambda *a: (0, 0))
    assert notify._deliver("critical", "x", "y") is False
    monkeypatch.setattr(notify, "push", lambda *a: (1, 0))
    assert notify._deliver("critical", "x", "y") is True


def test_failed_services():
    from cairnstone import health
    out = ("● cairnstone-backup.service loaded failed failed Cairnstone backup\n"
           "smbd.service loaded failed failed Samba SMB Daemon\n")
    i = health.failed_services(out)
    assert set(i) == {"service-cairnstone-backup-failed", "service-smbd-failed"}
    assert health.failed_services("") == {}


def test_hot_drive(st, monkeypatch):
    monkeypatch.setattr(storage, "pools", lambda: [])
    monkeypatch.setattr(storage, "list_disks", lambda: [
        {"name": "sda", "model": "HDD", "serial": "A1", "in_use": True},
        {"name": "sdb", "model": "HDD", "serial": "B1", "in_use": True},
        {"name": "nvme0n1", "model": "SSD", "serial": "N1", "in_use": True}])
    temps = {"sda": 58, "sdb": 41, "nvme0n1": 66}
    monkeypatch.setattr(storage, "smart", lambda n, let_sleep=False: {"supported": True, "passed": True, "temperature": temps[n]})
    i = health.collect()
    assert i["disk-A1-hot"]["level"] == "warning" and "disk-B1-hot" not in i and "disk-N1-hot" not in i
    temps["sda"] = 64
    assert health.collect()["disk-A1-hot"]["level"] == "critical"


def test_antivirus_fatal_error_only_for_engine_failures(tmp_path):
    from cairnstone import antivirus
    log = tmp_path / "scan.log"
    log.write_text("/volume1/a/locked.db: Can't open file or directory ERROR\n")
    assert antivirus._fatal_error(str(log)) == ""                       # (one unreadable file: the scan still ran)
    log.write_text("LibClamAV Error: cli_loaddbdir(): No supported database files found in /var/lib/clamav\n")
    assert "database" in antivirus._fatal_error(str(log))


def test_alert_queued_during_retry_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "OUTBOX", str(tmp_path / "alerts-unsent.json"))
    notify.write_json(notify.OUTBOX, [{"level": "warning", "title": "old", "detail": "", "time": 1}])

    def deliver(level, title, detail):           # (meanwhile, another process couldn't send its alert either)
        q = notify._outbox() + [{"level": "critical", "title": "new", "detail": "", "time": 2}]
        notify.write_json(notify.OUTBOX, q)
        return True
    monkeypatch.setattr(notify, "_deliver", deliver)
    assert notify.retry_unsent() is False
    assert [w["title"] for w in notify._outbox()] == ["new"]


def test_hot_drive_doesnt_flap(st, monkeypatch):
    monkeypatch.setattr(storage, "pools", lambda: [])
    monkeypatch.setattr(storage, "list_disks", lambda: [{"name": "sda", "model": "HDD", "serial": "A1", "in_use": True}])
    temp = [55]
    monkeypatch.setattr(storage, "smart", lambda n, let_sleep=False: {"supported": True, "passed": True, "temperature": temp[0]})
    health.run_check()
    temp[0] = 54
    assert "disk-A1-hot" in health.collect()                 # (still warm: stays)
    temp[0] = 51
    assert "disk-A1-hot" not in health.collect()
