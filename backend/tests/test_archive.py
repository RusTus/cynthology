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


# ---------- compressing ----------

def crun(body: dict) -> dict:
    jid = archive.compress(archive.Compress(**body), user=USER)["id"]
    for _ in range(400):
        j = archive.cstatus(jid, user=USER)
        if j["state"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("compressing didn't finish")


def test_archive_names():
    assert archive.archive_name("Holiday", "zip") == "Holiday.zip"
    assert archive.archive_name("x.7z", "7z") == "x.7z"
    assert archive.archive_name("../../etc/passwd", "zip") == "_.._etc_passwd.zip"
    assert archive.archive_name("  ", "tar.gz") == "archive.tar.gz" and archive.archive_name(".hidden", "zip") == "hidden.zip"


@need7z
def test_zip_folder_skips_links_and_hidden_and_never_overwrites(share, tmp_path):
    (tmp_path / "secret").write_text("root only")
    d = share / "Trip"
    (d / "day1").mkdir(parents=True)
    (d / "day1" / "a.txt").write_text("hello")
    (d / "empty").mkdir()
    (d / ".DS_Store").write_text("x")
    (d / "@eaDir").mkdir()
    os.symlink(tmp_path / "secret", d / "leak")
    os.symlink(tmp_path, d / "leakdir")
    j = crun({"paths": ["docs/Trip"]})
    assert j["state"] == "done" and j["name"] == "Trip.zip", j
    names = zipfile.ZipFile(share / "Trip.zip").namelist()
    assert "Trip/day1/a.txt" in names and any(n.rstrip("/") == "Trip/empty" for n in names)
    assert not [n for n in names if "leak" in n or "DS_Store" in n or "@eaDir" in n], names
    assert zipfile.ZipFile(share / "Trip.zip").read("Trip/day1/a.txt") == b"hello"
    j = crun({"paths": ["docs/Trip"]})
    assert j["name"] == "Trip (2).zip" and (share / "Trip.zip").exists()
    assert not os.listdir(archive._work_base(str(share)))          # (the work folder is cleaned up)


@need7z
def test_7z_with_password_several_items_and_odd_names(share):
    for n in ("@list", "-rf", "a*", "ab"):
        (share / n).write_text(n)
    j = crun({"paths": ["docs/@list", "docs/-rf", "docs/a*"], "format": "7z", "password": "pw", "name": "odd"})
    assert j["state"] == "done" and j["name"] == "odd.7z", j
    r = subprocess.run(["7z", "l", "-ba", "-slt", "-pwrong", str(share / "odd.7z")], capture_output=True, text=True)
    assert r.returncode != 0                                       # (names are encrypted too)
    r = subprocess.run(["7z", "l", "-ba", "-slt", "-ppw", str(share / "odd.7z")], capture_output=True, text=True)
    paths = sorted(ln[7:] for ln in r.stdout.splitlines() if ln.startswith("Path = "))
    assert paths == ["-rf", "@list", "a*"], paths


def test_tar_gz_and_checks(share):
    (share / "f.txt").write_text("data")
    (share / "sub").mkdir()
    (share / "sub" / "g.txt").write_text("more")
    j = crun({"paths": ["docs/f.txt", "docs/sub"], "format": "tar.gz", "name": "both"})
    assert j["state"] == "done", j
    with tarfile.open(share / "both.tar.gz") as tf:
        assert sorted(tf.getnames()) == ["f.txt", "sub", "sub/g.txt"]
        assert all(m.uid == 0 and not m.uname for m in tf.getmembers())
    with pytest.raises(HTTPException) as e:
        archive.compress(archive.Compress(paths=["docs/f.txt"], format="tar.gz", password="x"), user=USER)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        archive.compress(archive.Compress(paths=["docs/f.txt"], format="rar"), user=USER)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        archive.compress(archive.Compress(paths=["docs/f.txt"], dest="ro"), user=USER)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        archive.compress(archive.Compress(paths=["docs"]), user=USER)
    assert e.value.status_code == 400
    j = crun({"paths": ["docs/f.txt"]})
    assert j["name"] == "f.zip"
    jid = archive.compress(archive.Compress(paths=["docs/f.txt"]), user=USER)["id"]
    with pytest.raises(HTTPException):
        archive.cstatus(jid, user={"user": "bob", "admin": False})


# ---------- regressions from the security review ----------

@need7z
def test_bomb_without_sizes_is_stopped_before_the_pool_fills(share, monkeypatch):
    import bz2
    (share / "x.img").write_bytes(bz2.compress(b"\0" * 200_000_000, 9))     # (bzip2: the listing has no size)
    stage_base = archive._work_base(str(share))

    def free(path):                       # (a pool with 20 MB above the floor, shrinking as the stage fills)
        used = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(stage_base) for f in fs)
        return archive.MARGIN // 2 + 20_000_000 - used
    monkeypatch.setattr(archive, "_free", lambda p: archive.MARGIN * 3 if p == stage_base else free(p))
    j = run({"path": "docs/x.img"})
    assert j["state"] == "failed" and j["code"] == 507, j
    assert not (share / "x").exists() and not [n for n in os.listdir(share) if n.startswith(".cyn-")]


def test_fifo_named_like_an_archive_is_refused_at_once(share):
    os.mkfifo(share / "x.zip")
    t0 = time.time()
    with pytest.raises(HTTPException) as e:
        archive.start(archive.Extract(path="docs/x.zip"), user=USER)
    assert e.value.status_code == 400 and time.time() - t0 < 2


@need7z
def test_many_refused_links_dont_stall_7zip(share):
    z = zipfile.ZipFile(share / "many.zip", "w")
    for i in range(3000):
        zi = zipfile.ZipInfo(f"some/longish/folder/name/link{i:05d}")
        zi.create_system, zi.external_attr = 3, 0o120777 << 16
        z.writestr(zi, "../../../../../../outside/target/that/is/long")
    z.writestr("ok.txt", "fine")
    z.close()
    j = run({"path": "docs/many.zip"})
    assert j["state"] == "done", j
    assert (share / "many" / "ok.txt").read_text() == "fine"


def test_failed_extraction_leaves_nothing_in_the_share(share, monkeypatch):
    z = zipfile.ZipFile(share / "a.zip", "w")
    for i in range(5):
        z.writestr(f"d/f{i}", "x" * 100)
    z.close()
    real, n = archive.safepath._copy_file, {"c": 0}

    def boom(*a, **k):
        n["c"] += 1
        if n["c"] == 3:
            raise OSError(28, "No space left on device")
        return real(*a, **k)
    monkeypatch.setattr(archive.safepath, "_copy_file", boom)
    before = sorted(os.listdir(share))
    j = run({"path": "docs/a.zip"})
    assert j["state"] == "failed" and sorted(os.listdir(share)) == before


@need7z
def test_passwords_never_on_the_command_line(share, monkeypatch):
    zipfile.ZipFile(share / "p.zip", "w").writestr("a.txt", "a")
    seen = []
    real = subprocess.Popen

    def spy(cmd, *a, **k):
        seen.append(list(cmd))
        return real(cmd, *a, **k)
    monkeypatch.setattr(archive.subprocess, "Popen", spy)
    j = crun({"paths": ["docs/p.zip"], "format": "7z", "password": "TopSecret1"})
    assert j["state"] == "done", j
    assert seen and not [c for c in seen if any("TopSecret1" in x for x in c)]
    r = subprocess.run(["7z", "t", "-pTopSecret1", str(share / "p.7z")], capture_output=True)
    assert r.returncode == 0                              # (and the archive really has that password)
    with pytest.raises(Exception):
        archive.Extract(path="docs/p.7z", password="a\nb")


def test_compress_never_replaces_a_name_taken_meanwhile(share, monkeypatch):
    (share / "f.txt").write_text("data")
    real = archive.safepath.publish

    def racing(sfd, sname, dfd, name, unique=True):
        if not (share / "f.tar.gz").exists():
            (share / "f.tar.gz").write_text("the user's own file")
        return real(sfd, sname, dfd, name, unique)
    monkeypatch.setattr(archive.safepath, "publish", racing)
    j = crun({"paths": ["docs/f.txt"], "format": "tar.gz"})
    assert j["state"] == "done" and j["name"] == "f (2).tar.gz", j
    assert (share / "f.tar.gz").read_text() == "the user's own file"


def test_tar_with_huge_number_of_entries_is_streamed_and_capped(monkeypatch, tmp_path):
    """Listing doesn't keep every entry in memory, and an archive beyond the entry cap is refused."""
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for i in range(300):
            ti = tarfile.TarInfo(f"d/f{i}")
            ti.size = 1
            tf.addfile(ti, io.BytesIO(b"x"))
    buf.seek(0)
    with tarfile.open(fileobj=buf, mode="r:") as tf:
        bad, total, count = archive._tar_members(tf)
        assert (bad, total, count) == ([], 300, 300) and len(tf.members) <= 1
    monkeypatch.setattr(archive, "MAX_ENTRIES", 100)
    buf.seek(0)
    with tarfile.open(fileobj=buf, mode="r:") as tf:
        with pytest.raises(HTTPException) as e:
            archive._tar_members(tf)
    assert "more than" in e.value.detail
