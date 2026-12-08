import os

os.environ["CYN_DEV"] = "1"

from cairnstone import advisor, notify  # noqa: E402


def test_scan_shape_and_daily_only_reports_new(tmp_path, monkeypatch):
    monkeypatch.setattr(advisor, "CACHE", str(tmp_path / "adv.json"))
    sent = []
    monkeypatch.setattr(notify, "notify", lambda *a, **k: sent.append(a))
    r = advisor.run_all()
    assert set(r["counts"]) == {"critical", "warning", "info", "ok"}
    assert all({"id", "status", "title", "detail"} <= set(c) for c in r["checks"])
    order = [c["status"] for c in r["checks"]]
    assert order == sorted(order, key=["critical", "warning", "info", "ok"].index)
    advisor.daily()                                   # cache is fresh: nothing happens
    assert sent == []
    import json
    old = json.load(open(advisor.CACHE))
    old["time"] -= 2 * 86400
    old["checks"] = [c for c in old["checks"] if c["id"] != "firewall"]    # pretend the firewall finding is new
    json.dump(old, open(advisor.CACHE, "w"))
    advisor.daily()
    assert len(sent) == 1 and "1 new" in sent[0][1]


def test_data_protection_gaps(monkeypatch):
    from cairnstone import backup, settings, shares, storage
    monkeypatch.setattr(shares, "load", lambda: [{"name": "photos", "path": "/volume1/photos"},
                                                 {"name": "docs", "path": "/volume1/docs"},
                                                 {"name": "usbdisk", "path": "/volumeUSB1/usbshare", "usb": True}])
    monkeypatch.setattr(backup, "load_tasks", lambda: [{"id": "t1", "name": "Nightly", "sources": ["photos"]}])
    monkeypatch.setattr(backup, "read_status", lambda tid: {"state": "success", "finished": 9e12})
    monkeypatch.setattr(storage, "load_pools", lambda: [{"id": 1, "fs": "btrfs", "mount": "/volume1"}])
    monkeypatch.setattr(settings, "get", lambda k, d=None: "off" if k == "scrub_schedule" else None)
    c = {x["id"]: x for x in advisor.data()}
    assert c["backup-all"]["status"] == "warning" and "docs" in c["backup-all"]["detail"] and "usbdisk" not in c["backup-all"]["detail"]
    assert c["scrub"]["status"] == "warning"
    monkeypatch.setattr(settings, "get", lambda k, d=None: "monthly" if k == "scrub_schedule" else None)
    assert {x["id"]: x for x in advisor.data()}["scrub"]["status"] == "ok"


def test_smart_tests_scheduled(monkeypatch):
    from cairnstone import storage, tasks
    monkeypatch.setattr(tasks, "load", lambda: [])
    assert {x["id"]: x for x in advisor.data()}["smart-tests"]["status"] == "ok"        # (on by default)
    monkeypatch.setattr(storage, "smart_tests_on", lambda: False)
    assert {x["id"]: x for x in advisor.data()}["smart-tests"]["status"] == "warning"
    monkeypatch.setattr(tasks, "load", lambda: [{"id": "a", "kind": "smart", "test": "long"}])
    assert {x["id"]: x for x in advisor.data()}["smart-tests"]["status"] == "ok"
