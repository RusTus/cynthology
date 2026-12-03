"""Data safety: things that must never take more than was asked for."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import files  # noqa: E402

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
    from cynthology import tasks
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
    assert tasks.empty_bin(str(bin_), 30) == 0                # (30 days: nothing is that old in the bin)
    assert (bin_ / "Photos 2019" / "beach.jpg").exists()
    tasks.empty_bin(str(bin_), 1, now=mid + 86400)            # (a day after the first went in)
    assert not (bin_ / "gone-long-ago.txt").exists()
    assert (bin_ / "Photos 2019" / "beach.jpg").read_bytes() == b"x"
    tasks.empty_bin(str(bin_), 1, now=t1 + 2 * 86400)
    assert os.listdir(bin_) == []


def test_recycle_bin_never_follows_links(tmp_path):
    from cynthology import tasks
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
    from cynthology import snapshots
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
    from cynthology import snapshots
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
    from cynthology import storage
    m = tmp_path / "volume1"
    (m / "Media").mkdir(parents=True)
    (m / "Media" / "film.mkv").write_bytes(b"x")
    (m / "@vms" / "@images").mkdir(parents=True)          # (only the empty image library: nothing to lose)
    (m / "lost+found").mkdir()
    (m / ".cynthology-work").mkdir()
    (m / ".cynthology-work" / "tmp").write_bytes(b"scratch")
    monkeypatch.setattr(storage, "DEV", True)
    from cynthology import shares
    monkeypatch.setattr(shares, "load", lambda: [{"name": "Media", "path": str(m / "Media")}])
    pool = {"id": 1, "mount": str(m)}
    assert storage.pool_users(pool) == ["shared folder Media"]
    (m / "@mail" / "alice" / "cur").mkdir(parents=True)
    (m / "@mail" / "alice" / "cur" / "1.eml").write_bytes(b"mail")
    (m / "@vms" / "win11").mkdir()
    (m / "@vms" / "win11" / "disk.qcow2").write_bytes(b"vm")
    users = storage.pool_users(pool)
    assert "virtual machines (@vms)" in users and "the mail server's mailboxes (@mail)" in users
