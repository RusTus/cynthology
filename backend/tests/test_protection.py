"""Protection overview: what would save each shared folder's data."""
import os
import time

os.environ["CYN_DEV"] = "1"

from cynthology import protection  # noqa: E402

SNAPS = {"supported": True, "schedule": "daily", "count": 7}
NOW = time.time()


def b(**k):
    return {"id": "t", "name": "Nightly", "state": "success", "last_success": NOW, "overdue": False, "offsite": True, **k}


def test_levels():
    s = {"name": "photos"}
    assert protection.assess(s, SNAPS, [], [], [])[0] == "exposed"
    assert protection.assess(s, SNAPS, [b(overdue=True, state="failed")], [], [])[0] == "exposed"
    assert protection.assess(s, SNAPS, [b()], [], []) == ("good", [])
    lvl, why = protection.assess(s, {**SNAPS, "schedule": "off"}, [b()], [], [])
    assert lvl == "partial" and "snapshots" in why[0]
    lvl, why = protection.assess(s, SNAPS, [b(offsite=False)], [], [])
    assert lvl == "partial" and "same place" in why[0]
    assert protection.assess(s, SNAPS, [b(offsite=False)], [{"name": "r", "state": "success"}], [])[0] == "good"
    assert protection.assess(s, {"supported": False}, [b()], [], [])[0] == "good"         # (encrypted: no snapshots possible)
    lvl, why = protection.assess(s, SNAPS, [], [], [{"direction": "both"}])
    assert lvl == "exposed"


def test_backup_rows_overdue():
    tasks = [{"id": "a", "name": "Daily", "sources": ["photos", "docs"], "schedule": {"enabled": True, "days": list(range(7))},
              "dest": {"type": "local"}},
             {"id": "c", "name": "Cloud", "sources": ["docs"], "schedule": {"enabled": True, "days": [0]}, "dest": {"type": "s3"}}]
    st = {"a": {"state": "success", "succeeded": NOW - 5 * 86400}, "c": {"state": "success", "finished": NOW - 86400}}
    rows = protection._backup_rows(tasks, lambda tid: st[tid], lambda days: 1 if len(days) == 7 else 7)
    assert rows["photos"][0]["overdue"] and not rows["photos"][0]["offsite"]
    assert [r["name"] for r in rows["docs"]] == ["Daily", "Cloud"] and not rows["docs"][1]["overdue"] and rows["docs"][1]["offsite"]


def test_overview_runs_in_dev():
    out = protection.overview()
    assert all({"share", "level", "reasons", "snapshots", "backups"} <= set(x) for x in out)


def test_fixes():
    assert protection.fixes("exposed", ["No backup"], {"supported": True, "schedule": "off"}) == ["backup", "exempt", "snapshots"]
    lvl, why = protection.assess({}, SNAPS, [b(offsite=False, overdue=True), b(offsite=False)], [], [])
    assert protection.fixes(lvl, why, SNAPS) == ["offsite", "overdue"]
    assert protection.fixes("good", [], {"supported": False}) == []


def test_digest_lists_unprotected_folders(monkeypatch):
    from cynthology import digest
    monkeypatch.setattr(protection, "overview", lambda: [
        {"share": "scans", "level": "exposed", "reasons": ["No backup: this data exists only on this NAS."]},
        {"share": "photos", "level": "good", "reasons": []}])
    _, body, _ = digest.build(0)
    assert "Data protection" in body and "✗ scans: No backup" in body and "photos" not in body.split("Data protection")[1].split("\n\n")[0]


def test_destinations(tmp_path):
    shares = [{"name": "BACKUPS", "path": str(tmp_path / "BACKUPS")}, {"name": "photos", "path": str(tmp_path / "photos")},
              {"name": "BACKUPS2", "path": str(tmp_path / "BACKUPS2")}]
    for s in shares:
        os.makedirs(s["path"])
    tasks = [{"name": "Photos to folder", "sources": ["photos"], "dest": {"type": "local", "path": str(tmp_path / "BACKUPS" / "photos")}},
             {"name": "To USB", "dest": {"type": "local", "uuid": "abcd", "path": "photos"}},
             {"name": "Offsite", "dest": {"type": "s3", "path": str(tmp_path / "photos")}}]
    d = protection.destinations(shares, tasks, {"VMware Backup": "BACKUPS2", "Proxmox Backup Server": "", "Microsoft 365 Backup": "gone"})
    assert d == {"BACKUPS": ["backup task Photos to folder"], "BACKUPS2": ["VMware Backup"]}      # (not BACKUPS2 by prefix)


def _overview(monkeypatch, tmp_path, tasks):
    from cynthology import backup, shares as shares_mod
    sh = [{"name": n, "path": str(tmp_path / n)} for n in ("BACKUPS", "downloads", "photos")]
    for s in sh:
        os.makedirs(s["path"], exist_ok=True)
    monkeypatch.setattr(shares_mod, "load", lambda: sh)
    monkeypatch.setattr(backup, "load_tasks", lambda: tasks)
    monkeypatch.setattr(backup, "read_status", lambda i: {"state": "success", "succeeded": NOW})
    monkeypatch.setattr(protection, "_products", lambda: {})
    monkeypatch.setattr(protection, "EXEMPT", str(tmp_path / "exempt.json"))
    return {r["share"]: r for r in protection.overview()}


def test_copy_and_skipped_levels(monkeypatch, tmp_path):
    tasks = [{"id": "a", "name": "Photos", "sources": ["photos"], "schedule": {"enabled": True, "days": [0, 1, 2, 3, 4, 5, 6]},
              "dest": {"type": "local", "path": str(tmp_path / "BACKUPS" / "p")}}]
    rows = _overview(monkeypatch, tmp_path, tasks)
    assert rows["BACKUPS"]["level"] == "copy" and rows["BACKUPS"]["destination_of"] == ["backup task Photos"]
    assert rows["downloads"]["level"] == "exposed" and "exempt" in rows["downloads"]["fixes"]
    protection.put_exempt("downloads", protection.Exempt(exempt=True, reason="can be downloaded again"))
    rows = _overview(monkeypatch, tmp_path, tasks)
    assert rows["downloads"]["level"] == "skipped" and "can be downloaded again" in rows["downloads"]["reasons"][0]
    assert rows["downloads"]["fixes"] == ["unexempt"]
    order = [r["level"] for r in protection.overview()]
    assert order == sorted(order, key=["exposed", "partial", "good", "copy", "skipped"].index)
    protection.put_exempt("downloads", protection.Exempt(exempt=False))
    assert _overview(monkeypatch, tmp_path, tasks)["downloads"]["level"] == "exposed"
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        protection.put_exempt("nope", protection.Exempt(exempt=True))


def test_digest_skips_uncounted(monkeypatch):
    from cynthology import digest
    monkeypatch.setattr(protection, "overview", lambda: [
        {"share": "BACKUPS", "level": "copy", "reasons": ["Holds backups"]},
        {"share": "downloads", "level": "skipped", "reasons": ["Marked"]},
        {"share": "photos", "level": "good", "reasons": []}])
    _, body, _ = digest.build(0)
    sec = body.split("Data protection")[1].split("\n\n")[0]
    assert "BACKUPS" not in sec and "downloads" not in sec and "All 1 shared folders" in sec
