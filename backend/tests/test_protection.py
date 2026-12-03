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
    assert protection.fixes("exposed", ["No backup"], {"supported": True, "schedule": "off"}) == ["backup", "snapshots"]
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
