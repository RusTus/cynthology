"""Converting a shared folder (sharecrypt.py): the copy is refused unless it goes into a gocryptfs mount of the
right store, differences after copying are caught, and rsync's progress is read."""
import os
import subprocess

import pytest

from cairnstone import sharecrypt as sc


def test_refuses_plain_folder_as_target(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    (store / "gocryptfs.conf").write_text("{}")
    with pytest.raises(RuntimeError, match="not mounted"):
        sc._check_encrypted_mount(str(tmp_path / "mnt"), str(store))


def test_refuses_other_filesystem(tmp_path):
    # / is a mount, but not gocryptfs
    with pytest.raises(RuntimeError, match="not gocryptfs|isn't the encrypted store"):
        sc._check_encrypted_mount("/", str(tmp_path))


def test_progress_line():
    m = sc.PROGRESS_RE.match("    834,764,800  82%   16.44MB/s    0:00:10 (xfr#7, to-chk=301/315)")
    assert m and m.group(1) == "834,764,800" and m.group(2) == "82" and m.group(3) == "16.44MB/s" and m.group(4) == "0:00:10"


@pytest.mark.skipif(not os.path.exists("/usr/bin/rsync"), reason="needs rsync")
def test_differences(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        (d / "sub").mkdir(parents=True)
        (d / "sub" / "f.txt").write_text("same")
        os.utime(d / "sub" / "f.txt", (1_600_000_000, 1_600_000_000))
    os.utime(a / "sub", (1_600_000_000, 1_600_000_000)); os.utime(b / "sub", (1_600_000_000, 1_600_000_000))
    assert sc._differences(str(a), str(b)) == []
    (a / "sub" / "new.txt").write_text("only in the original")
    assert any("new.txt" in d for d in sc._differences(str(a), str(b)))


def test_encrypted_thumbnails_not_cached(tmp_path, monkeypatch):
    from cairnstone import preview
    from cairnstone import shares as shares_mod
    enc, plain = tmp_path / "secret", tmp_path / "public"
    enc.mkdir(); plain.mkdir()
    monkeypatch.setattr(shares_mod, "load", lambda: [{"name": "secret", "path": str(enc), "encrypted": True},
                                                      {"name": "public", "path": str(plain)}])
    assert preview.in_encrypted_share(str(enc / "a" / "b.jpg"))
    assert not preview.in_encrypted_share(str(plain / "b.jpg"))
    assert not preview.in_encrypted_share(str(tmp_path / "secret2"))       # (a similar name is another folder)


def test_homes_never_converted(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(sc, "_share", lambda name: {"name": "homes", "path": "/volume1/homes", "homes": True})
    monkeypatch.setattr(sc, "_busy_check", lambda name, s: None)
    with pytest.raises(HTTPException) as e:
        sc.encrypt("homes", sc.Encrypt(password="a-long-enough-password-1"))
    assert e.value.status_code == 400 and "home" in e.value.detail
