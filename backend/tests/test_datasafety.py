"""Data safety: things that must never take more than was asked for."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import files  # noqa: E402

ADMIN = {"user": "admin", "admin": True}


@pytest.fixture
def share(tmp_path, monkeypatch):
    root = tmp_path / "data"
    (root / "Backups" / "2024-06-01").mkdir(parents=True)
    (root / "Backups" / "2024-06-01" / "photo.jpg").write_bytes(b"precious")
    os.symlink("2024-06-01", root / "Backups" / "latest")
    s = {"name": "data", "path": str(root), "recycle_bin": False}
    monkeypatch.setattr(files.shares_mod, "load", lambda: [s])
    monkeypatch.setattr(files, "access", lambda user, sh: "rw")
    return s, root


@pytest.mark.parametrize("bin_on", [False, True])
def test_deleting_a_link_keeps_what_it_points_to(share, bin_on):
    s, root = share
    s["recycle_bin"] = bin_on
    files.delete(files.Paths(paths=["data/Backups/latest"]), user=ADMIN)
    assert not os.path.lexists(root / "Backups" / "latest")
    assert (root / "Backups" / "2024-06-01" / "photo.jpg").read_bytes() == b"precious"


def test_renaming_and_moving_a_link_moves_the_link(share):
    s, root = share
    files.rename(files.Rename(path="data/Backups/latest", new_name="newest"), user=ADMIN)
    assert os.path.islink(root / "Backups" / "newest") and (root / "Backups" / "2024-06-01").is_dir()
    (root / "Other").mkdir()
    files.transfer(files.Transfer(paths=["data/Backups/newest"], dest="data/Other", move=True), user=ADMIN)
    assert os.path.islink(root / "Other" / "newest") and (root / "Backups" / "2024-06-01" / "photo.jpg").exists()


def test_recycle_bin_counts_from_when_it_went_in(tmp_path):
    import time
    from cairnstone import tasks
    share = tmp_path / "s"
    (share / "Photos 2019").mkdir(parents=True)
    old = share / "Photos 2019" / "beach.jpg"
    old.write_bytes(b"x")
    os.utime(old, (1546300800, 1546300800))                 # (taken in 2019)
    bin_ = share / "#recycle"
    bin_.mkdir()
    (bin_ / "gone-long-ago.txt").write_bytes(b"y")
    t0 = os.stat(bin_ / "gone-long-ago.txt").st_ctime
    time.sleep(0.05)
    os.rename(share / "Photos 2019", bin_ / "Photos 2019")   # (deleted just now, as File Station does)
    t1 = os.stat(bin_ / "Photos 2019").st_ctime
    assert t1 > t0
    mid = (t0 + t1) / 2
    assert tasks.empty_bin(str(bin_), 30, db_path=str(tmp_path / "seen.db")) == 0                # (30 days: nothing is that old in the bin)
    assert (bin_ / "Photos 2019" / "beach.jpg").exists()
    tasks.empty_bin(str(bin_), 1, now=mid + 86400, db_path=str(tmp_path / "seen.db"))            # (a day after the first went in)
    assert not (bin_ / "gone-long-ago.txt").exists()
    assert (bin_ / "Photos 2019" / "beach.jpg").read_bytes() == b"x"
    tasks.empty_bin(str(bin_), 1, now=t1 + 2 * 86400, db_path=str(tmp_path / "seen.db"))
    assert os.listdir(bin_) == []


def test_recycle_bin_never_follows_links(tmp_path):
    from cairnstone import tasks
    keep = tmp_path / "elsewhere"
    keep.mkdir()
    (keep / "file").write_bytes(b"z")
    bin_ = tmp_path / "#recycle"
    bin_.mkdir()
    os.symlink(keep, bin_ / "link")
    tasks.empty_bin(str(bin_), 0)
    assert (keep / "file").exists() and not os.path.lexists(bin_ / "link")
    link_bin = tmp_path / "s2"
    link_bin.mkdir()
    os.symlink(keep, link_bin / "#recycle")
    tasks.empty_bin(str(link_bin / "#recycle"), 0)
    assert (keep / "file").exists()


def test_revert_refused_for_homes(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from cairnstone import snapshots
    (tmp_path / "alice").mkdir()
    (tmp_path / "alice" / "thesis.odt").write_bytes(b"years of work")
    import contextlib
    snap = tmp_path.parent / (tmp_path.name + "-snap")
    (snap / "alice").mkdir(parents=True)                 # (the snapshot: alice's home only as an empty folder)
    s = {"name": "homes", "path": str(tmp_path), "homes": True}
    monkeypatch.setattr(snapshots, "_share", lambda name: s)
    monkeypatch.setattr(snapshots, "snap_dir", lambda sh, name: contextlib.nullcontext(str(snap)))
    monkeypatch.setattr(snapshots, "take", lambda sh: pytest.fail("no snapshot is even taken"))
    with pytest.raises(HTTPException) as e:
        snapshots.revert("homes", "GMT-2026.01.01-00.00.00")
    assert e.value.status_code == 400 and (tmp_path / "alice" / "thesis.odt").exists()


@pytest.mark.skipif(not os.environ.get("CYN_BTRFS_TEST"), reason="needs a Btrfs mount (CYN_BTRFS_TEST)")
def test_revert_refused_when_subvolumes_inside():
    import subprocess
    import uuid
    from fastapi import HTTPException
    from cairnstone import snapshots
    root = os.path.join(os.environ["CYN_BTRFS_TEST"], f"rv-{uuid.uuid4().hex[:6]}")
    subprocess.run(["btrfs", "subvolume", "create", root], check=True, capture_output=True)
    subprocess.run(["btrfs", "subvolume", "create", os.path.join(root, "alice")], check=True, capture_output=True)
    try:
        open(os.path.join(root, "alice", "thesis.odt"), "wb").write(b"years of work")
        s = {"name": "rv", "path": root}
        assert snapshots.nested_subvolumes(s) == ["alice"] or "alice" in " ".join(snapshots.nested_subvolumes(s))
        import unittest.mock as m
        with m.patch.object(snapshots, "_share", lambda name: s), pytest.raises(HTTPException) as e:
            snapshots.revert("rv", "GMT-2026.01.01-00.00.00")
        assert e.value.status_code == 400 and os.path.exists(os.path.join(root, "alice", "thesis.odt"))
    finally:
        subprocess.run(["btrfs", "subvolume", "delete", os.path.join(root, "alice")], capture_output=True)
        subprocess.run(["btrfs", "subvolume", "delete", root], capture_output=True)


def test_pool_in_use_by_data_outside_shared_folders(tmp_path, monkeypatch):
    from cairnstone import storage
    m = tmp_path / "volume1"
    (m / "Media").mkdir(parents=True)
    (m / "Media" / "film.mkv").write_bytes(b"x")
    (m / "@vms" / "@images").mkdir(parents=True)          # (only the empty image library: nothing to lose)
    (m / "lost+found").mkdir()
    (m / ".cynthology-work").mkdir()
    (m / ".cynthology-work" / "tmp").write_bytes(b"scratch")
    (m / ".cynthology-pool.json").write_text("{}")        # (the NAS's own name tag on the pool: not the owner's data)
    monkeypatch.setattr(storage, "DEV", True)
    from cairnstone import shares
    monkeypatch.setattr(shares, "load", lambda: [{"name": "Media", "path": str(m / "Media")}])
    pool = {"id": 1, "mount": str(m)}
    assert storage.pool_users(pool) == ["shared folder Media"]
    (m / "@mail" / "alice" / "cur").mkdir(parents=True)
    (m / "@mail" / "alice" / "cur" / "1.eml").write_bytes(b"mail")
    (m / "@vms" / "win11").mkdir()
    (m / "@vms" / "win11" / "disk.qcow2").write_bytes(b"vm")
    users = storage.pool_users(pool)
    assert "virtual machines (@vms)" in users and "the mail server's mailboxes (@mail)" in users


def _age(db, days):
    import sqlite3
    c = sqlite3.connect(db)
    c.execute("UPDATE seen SET t = t - ?", (days * 86400,))      # (as if these were first seen days ago)
    c.commit()
    c.close()


def test_recycle_bin_path_folders_dont_hold_old_files_back(tmp_path):
    import time
    from cairnstone import tasks
    db = str(tmp_path / "seen.db")
    bin_ = tmp_path / "#recycle"
    (bin_ / "docs").mkdir(parents=True)                       # (the bin keeps the path: #recycle/docs/...)
    (bin_ / "docs" / "old.txt").write_bytes(b"1")
    tasks.empty_bin(str(bin_), 30, db_path=db)
    _age(db, 40)
    time.sleep(0.02)
    (bin_ / "docs" / "new.txt").write_bytes(b"2")             # (more deleted since: docs' change time moved on)
    tasks.empty_bin(str(bin_), 30, db_path=db)
    assert not (bin_ / "docs" / "old.txt").exists() and (bin_ / "docs" / "new.txt").exists()


def test_recycle_bin_forgets_what_it_removed(tmp_path):
    import sqlite3
    from cairnstone import tasks
    db = str(tmp_path / "seen.db")
    bin_ = tmp_path / "#recycle"
    bin_.mkdir()
    (bin_ / "report.odt").write_bytes(b"v1")
    tasks.empty_bin(str(bin_), 1, db_path=db)
    _age(db, 3)
    tasks.empty_bin(str(bin_), 1, db_path=db)                 # (v1 removed after its day)
    assert not (bin_ / "report.odt").exists()
    assert sqlite3.connect(db).execute("SELECT count(*) FROM seen WHERE path LIKE '%report.odt'").fetchone()[0] == 0
    (bin_ / "report.odt").write_bytes(b"v2")                 # (another file of that name deleted)
    tasks.empty_bin(str(bin_), 1, db_path=db)
    assert (bin_ / "report.odt").read_bytes() == b"v2"
