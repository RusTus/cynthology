"""File Station: extracting archives safely."""
import io
import os
import shutil
import subprocess
import tarfile
import time
import zipfile

import pytest

os.environ["CYN_DEV"] = "1"

from fastapi import HTTPException  # noqa: E402

from cynthology import archive, files  # noqa: E402

USER = {"user": "alice", "admin": False}
need7z = pytest.mark.skipif(not (shutil.which("7z") or shutil.which("7zz")), reason="needs 7-Zip")


@pytest.fixture
def share(tmp_path, monkeypatch):
    root = tmp_path / "docs"
    root.mkdir()
    monkeypatch.setattr(files.shares_mod, "load", lambda: [{"name": "docs", "path": str(root)}, {"name": "ro", "path": str(tmp_path / "ro")}])
    monkeypatch.setattr(files, "access", lambda u, s: "rw" if s["name"] == "docs" else "ro")
    monkeypatch.setattr(archive, "STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "ro").mkdir()
    return root


def run(body: dict) -> dict:
    jid = archive.start(archive.Extract(**body), user=USER)["id"]
    for _ in range(300):
        j = archive.status(jid, user=USER)
        if j["state"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("extraction didn't finish")


def test_names():
    assert archive.kind("A.ISO") == ("7z", "iso") and archive.kind("x.tar.gz") == ("tar", "tar.gz")
    assert archive.kind("photo.jpg") is None and archive.kind("noext") is None
    assert archive.stem("King Flight DVD1.iso") == "King Flight DVD1" and archive.stem("src.tar.xz") == "src"
    assert archive.bad_member("../x") and archive.bad_member("/etc/x") and archive.bad_member("a/../../b")
    assert archive.bad_member("C:\\Windows") and not archive.bad_member("a/b..c/d")


def test_zip_into_new_folder_and_names_never_clash(share):
    zipfile.ZipFile(share / "pics.zip", "w").writestr("a/b.txt", "hello")
    j = run({"path": "docs/pics.zip"})
    assert j["state"] == "done" and j["folder"] == "pics", j
    assert (share / "pics" / "a" / "b.txt").read_text() == "hello"
    j = run({"path": "docs/pics.zip"})
    assert j["folder"] == "pics (2)" and (share / "pics (2)" / "a" / "b.txt").exists()
    j = run({"path": "docs/pics.zip", "folder": False})
    assert j["made"] == ["a"] and (share / "a" / "b.txt").exists()
    j = run({"path": "docs/pics.zip", "folder": False})
    assert j["made"] == ["a (2)"]                                # (nothing existing is overwritten)


def test_traversal_is_refused(share):
    z = zipfile.ZipFile(share / "evil.zip", "w")
    z.writestr("../escape.txt", "x")
    z.writestr("ok.txt", "y")
    z.close()
    j = run({"path": "docs/evil.zip"})
    assert j["state"] == "failed" and "leave the folder" in j["error"]
    assert not (share.parent / "escape.txt").exists() and not (share / "evil").exists()


def test_tar_links_and_devices_are_dropped(share):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"content"
        ti = tarfile.TarInfo("dir/file.txt")
        ti.size = len(data)
        ti.mode = 0o4755                                         # (setuid: must not survive)
        tf.addfile(ti, io.BytesIO(data))
        ln = tarfile.TarInfo("dir/shadow")
        ln.type, ln.linkname = tarfile.SYMTYPE, "/etc/shadow"
        tf.addfile(ln)
    (share / "x.tar.gz").write_bytes(buf.getvalue())
    j = run({"path": "docs/x.tar.gz"})
    assert j["state"] == "done", j
    f = share / "x" / "dir" / "file.txt"
    assert f.read_bytes() == b"content" and not (os.stat(f).st_mode & 0o6000)
    assert not os.path.lexists(share / "x" / "dir" / "shadow")


@need7z
def test_7z_with_password_and_links(share, tmp_path):
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "a.txt").write_text("hi")
    (src / "sub" / "b.txt").write_text("there")
    os.symlink("/etc/passwd", src / "evil")
    subprocess.run(["7z", "a", "-snl", str(share / "t.7z"), "."], cwd=src, check=True, capture_output=True)
    subprocess.run(["7z", "a", "-pSecret", str(share / "p.7z"), "a.txt"], cwd=src, check=True, capture_output=True)
    j = run({"path": "docs/t.7z"})
    assert j["state"] == "done", j
    assert (share / "t" / "sub" / "b.txt").read_text() == "there" and not os.path.lexists(share / "t" / "evil")
    j = run({"path": "docs/p.7z"})
    assert j["state"] == "failed" and j["code"] == 401
    j = run({"path": "docs/p.7z", "password": "wrong"})
    assert j["state"] == "failed" and "wrong" in j["error"]
    j = run({"path": "docs/p.7z", "password": "Secret"})
    assert j["state"] == "done" and (share / "p" / "a.txt").read_text() == "hi"     # (failed tries left no folder)


def test_permissions_and_space(share, monkeypatch, tmp_path):
    zipfile.ZipFile(share / "a.zip", "w").writestr("x.txt", "x" * 1000)
    with pytest.raises(HTTPException) as e:
        archive.start(archive.Extract(path="docs/a.zip", dest="ro"), user=USER)       # (read-only destination)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        archive.start(archive.Extract(path="docs/notes.txt"), user=USER)
    monkeypatch.setattr(archive, "_free", lambda p: 10)
    j = run({"path": "docs/a.zip"})
    assert j["state"] == "failed" and j["code"] == 507 and not (share / "a").exists()
    os.symlink("/etc/passwd", share / "link.zip")                 # (a link named like an archive: never followed)
    with pytest.raises(HTTPException):
        archive.start(archive.Extract(path="docs/link.zip"), user=USER)
    assert not os.listdir(tmp_path / "state" / "extract-work")    # (work folders are cleaned up)


def test_status_is_private(share):
    zipfile.ZipFile(share / "a.zip", "w").writestr("x.txt", "x")
    jid = archive.start(archive.Extract(path="docs/a.zip"), user=USER)["id"]
    with pytest.raises(HTTPException):
        archive.status(jid, user={"user": "bob"})


@need7z
@pytest.mark.skipif(not shutil.which("genisoimage"), reason="needs genisoimage")
def test_iso(share, tmp_path):
    src = tmp_path / "dvd"
    (src / "VIDEO_TS").mkdir(parents=True)
    (src / "VIDEO_TS" / "VTS_01_1.VOB").write_bytes(os.urandom(200_000))
    subprocess.run(["genisoimage", "-quiet", "-J", "-R", "-o", str(share / "Flight School DVD1.iso"), str(src)], check=True)
    j = run({"path": "docs/Flight School DVD1.iso"})
    assert j["state"] == "done", j
    assert (share / "Flight School DVD1" / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes() == (src / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes()
