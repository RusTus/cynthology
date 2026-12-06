"""File Station: copy / move jobs."""
import os
import time

import pytest

os.environ["CYN_DEV"] = "1"

from fastapi import HTTPException  # noqa: E402

from cynthology import fileops, files, safepath  # noqa: E402

USER = {"user": "alice", "admin": False}


@pytest.fixture
def share(tmp_path, monkeypatch):
    for n in ("docs", "other", "ro"):
        (tmp_path / n).mkdir()
    monkeypatch.setattr(files.shares_mod, "load", lambda: [{"name": n, "path": str(tmp_path / n)} for n in ("docs", "other", "ro")])
    monkeypatch.setattr(files, "access", lambda u, s: "ro" if s["name"] == "ro" else "rw")
    return tmp_path


def run(body: dict, user=USER) -> dict:
    r = fileops.start_transfer(fileops.Transfer(**body), user=user)
    if "conflicts" in r:
        return r
    for _ in range(400):
        j = fileops.job(r["id"], user=user)
        if j["state"] in ("done", "failed"):
            return j
        time.sleep(0.02)
    raise AssertionError("job didn't finish")


def test_copy_with_progress_and_clashes_asked_first(share):
    d = share / "docs"
    (d / "a").mkdir()
    (d / "a" / "f.bin").write_bytes(b"x" * 300_000)
    (d / "a" / ".hidden").write_text("kept")
    (d / "b.txt").write_text("b")
    j = run({"paths": ["docs/a", "docs/b.txt"], "dest": "other"})
    assert j["state"] == "done" and j["percent"] == 100 and j["copied_count"] == 2, j
    assert j["total"] == 300_000 + 4 + 1 and j["done"] == j["total"]
    assert (share / "other" / "a" / ".hidden").read_text() == "kept"
    r = run({"paths": ["docs/a", "docs/b.txt"], "dest": "other"})
    assert r == {"conflicts": ["a", "b.txt"], "count": 2}
    j = run({"paths": ["docs/a", "docs/b.txt"], "dest": "other", "conflict": "skip"})
    assert j["state"] == "done" and j["skipped"] == ["a", "b.txt"] and j["copied_count"] == 0
    j = run({"paths": ["docs/b.txt"], "dest": "other", "conflict": "rename"})
    assert j["renamed"] == ["b (2).txt"] and (share / "other" / "b (2).txt").read_text() == "b"
    assert (share / "other" / "b.txt").read_text() == "b"                    # (never overwritten)
    with pytest.raises(HTTPException) as e:
        run({"paths": ["docs/b.txt"], "dest": "other", "conflict": "replace"})
    assert e.value.status_code == 400


def test_move_and_checks(share):
    d = share / "docs"
    (d / "m").mkdir()
    (d / "m" / "x").write_text("1")
    j = run({"paths": ["docs/m"], "dest": "other", "move": True})
    assert j["state"] == "done" and not (d / "m").exists() and (share / "other" / "m" / "x").read_text() == "1"
    with pytest.raises(HTTPException) as e:                                  # read-only source can't be moved
        (share / "ro" / "r").write_text("r")
        run({"paths": ["ro/r"], "dest": "docs", "move": True})
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        run({"paths": ["other/m"], "dest": "other/m"})
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        run({"paths": ["docs"], "dest": "other"})
    assert e.value.status_code == 400


def test_stopped_copy_leaves_nothing_half_made(share, monkeypatch):
    d = share / "docs"
    (d / "big").mkdir()
    for i in range(30):
        (d / "big" / f"{i}.bin").write_bytes(b"y" * 1000)
    real = safepath._copy_file

    def slow(*a, **k):
        time.sleep(0.02)
        return real(*a, **k)
    monkeypatch.setattr(safepath, "_copy_file", slow)
    r = fileops.start_transfer(fileops.Transfer(paths=["docs/big"], dest="other"), user=USER)
    time.sleep(0.15)
    fileops.stop(r["id"], user=USER)
    for _ in range(200):
        j = fileops.job(r["id"], user=USER)
        if j["state"] in ("done", "failed"):
            break
        time.sleep(0.02)
    assert j["state"] == "failed" and j["code"] == 499, j
    assert not (share / "other" / "big").exists()
    assert len(os.listdir(d / "big")) == 30


def test_move_keeps_the_original_when_the_copy_is_incomplete(share, monkeypatch):
    s, t = share / "docs", share / "other"
    (s / "keep").mkdir()
    (s / "keep" / "a").write_text("data")
    (s / "keep" / "b").write_text("more data")
    real = safepath._copy_file

    def short(sfd, sname, dfd, dname, st, progress=None, **kw):
        real(sfd, sname, dfd, dname, st, progress, **kw)
        if sname == "b":                     # (a copy that comes out short, e.g. a disk error not reported)
            os.truncate(f"/proc/self/fd/{dfd}/{dname}", 2)
    monkeypatch.setattr(safepath, "_copy_file", short)
    import errno

    def no_rename(*a, **k):
        raise OSError(errno.EXDEV, "cross-device")
    monkeypatch.setattr(safepath, "_renameat2", no_rename)
    sfd, dfd = os.open(s, os.O_RDONLY), os.open(t, os.O_RDONLY)
    try:
        with pytest.raises(HTTPException) as e:
            safepath.move_at(sfd, "keep", dfd, "keep")
    finally:
        os.close(sfd)
        os.close(dfd)
    assert "nothing was deleted" in e.value.detail
    assert (s / "keep" / "b").read_text() == "more data" and not (t / "keep").exists() and not os.listdir(t)


def test_jobs_list_is_private(share):
    (share / "docs" / "p.txt").write_text("p")
    j = run({"paths": ["docs/p.txt"], "dest": "other"})
    mine = fileops.jobs(user=USER)
    assert any(x["id"] == j["id"] and x["kind"] == "transfer" for x in mine)
    assert all("user" not in x for x in mine)
    assert not [x for x in fileops.jobs(user={"user": "bob", "admin": False}) if x["id"] == j["id"]]
    with pytest.raises(HTTPException):
        fileops.stop(j["id"], user={"user": "bob", "admin": False})


def test_shares_blocks(monkeypatch):
    mounts = {"/v1/a": ("/v1", "/dev/md0", "btrfs"), "/v1/b": ("/v1", "/dev/md0", "btrfs"),
              "/v2/c": ("/v2", "/dev/md1", "btrfs"), "/e/d": ("/e", "/dev/sdx", "ext4")}
    monkeypatch.setattr(fileops, "_mount_of", lambda p: mounts[p])
    assert fileops.shares_blocks("/v1/a", "/v1/b")
    assert not fileops.shares_blocks("/v1/a", "/v2/c") and not fileops.shares_blocks("/e/d", "/e/d")


# ---------- regressions from the security review ----------

def test_a_name_taken_during_the_copy_is_never_touched(share, monkeypatch):
    """Someone (SMB, another job) creates the target name while the copy runs: their item stays as it is."""
    d, victim = share / "docs", share / "other" / "proj"
    (d / "proj").mkdir()
    (d / "proj" / "a.txt").write_text("new")
    real = safepath.copy_at

    def racing(sfd, sname, dfd, dname, *a, **kw):
        if not victim.exists():
            victim.mkdir()
            (victim / "precious.txt").write_text("user data")
        return real(sfd, sname, dfd, dname, *a, **kw)
    monkeypatch.setattr(safepath, "copy_at", racing)
    j = run({"paths": ["docs/proj"], "dest": "other"})
    assert j["state"] == "done" and j["skipped"] == ["proj"], j
    assert (victim / "precious.txt").read_text() == "user data" and not (victim / "a.txt").exists()
    assert sorted(os.listdir(share / "other")) == ["proj"]                  # (no hidden leftovers)
    victim_2 = share / "other" / "proj (2)"
    j = run({"paths": ["docs/proj"], "dest": "other", "conflict": "rename"})
    assert j["renamed"] == ["proj (2)"] and (victim_2 / "a.txt").read_text() == "new"


def test_failed_copy_and_move_leave_nothing_and_never_replace(share, monkeypatch):
    d = share / "docs"
    (d / "m").mkdir()
    for i in range(4):
        (d / "m" / f"{i}").write_text("x")
    real, n = safepath._copy_file, {"c": 0}

    def boom(*a, **k):
        n["c"] += 1
        if n["c"] == 3:
            raise OSError(28, "No space left on device")
        return real(*a, **k)
    monkeypatch.setattr(safepath, "_copy_file", boom)
    j = run({"paths": ["docs/m"], "dest": "other"})
    assert j["state"] == "failed" and os.listdir(share / "other") == []
    import errno

    def no_rename(sfd, s, dfd, dd, flags):
        raise OSError(errno.EXDEV, "cross-device")
    monkeypatch.setattr(safepath, "_renameat2", no_rename)
    n["c"] = 0
    j = run({"paths": ["docs/m"], "dest": "other", "move": True})
    assert j["state"] == "failed" and os.listdir(share / "other") == [] and len(os.listdir(d / "m")) == 4


def test_rename_noreplace(tmp_path):
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        with pytest.raises(FileExistsError):
            safepath.rename_noreplace(fd, "a", fd, "b")
        assert (tmp_path / "b").read_text() == "b"
        assert safepath.publish(fd, "a", fd, "b") == "b (2)"
        (tmp_path / "x.tar.gz").write_text("x")
        import itertools
        assert list(itertools.islice(safepath.names("x.tar.gz"), 2)) == ["x.tar.gz", "x (2).tar.gz"]
    finally:
        os.close(fd)


def test_a_file_swapped_for_a_fifo_is_skipped_not_hung(tmp_path):
    (tmp_path / "s").mkdir()
    (tmp_path / "d").mkdir()
    os.mkfifo(tmp_path / "s" / "f")
    st = os.stat(tmp_path / "s" / "f")
    sfd, dfd = os.open(tmp_path / "s", os.O_RDONLY), os.open(tmp_path / "d", os.O_RDONLY)
    try:
        safepath._copy_file(sfd, "f", dfd, "f", st)           # (returns at once instead of waiting for a writer)
    finally:
        os.close(sfd)
        os.close(dfd)
    assert os.listdir(tmp_path / "d") == []
