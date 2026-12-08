"""Migration Assistant: reading what the old NAS has, DSM permissions, the rsync command, progress."""
import os
import shutil

import pytest  # noqa: E402

os.environ["CYN_DEV"] = "1"

from cairnstone import migrate  # noqa: E402

OUT = """@@SHARES
/volume1/photo/
/volume1/homes/
/volume1/@appstore/
/volume1/#recycle/
/volume1/Family Docs/
/volume2/music/
@@HOMES
/volume1/homes/alice/
/volume1/homes/bob/
@@PASSWD
root:x:0:0:root:/root:/bin/ash
admin:x:1024:100:System default user:/var/services/homes/admin:/sbin/nologin
guest:x:1025:100:Guest:/nonexistent:/sbin/nologin
alice:x:1026:100:Alice Example,,,:/var/services/homes/alice:/sbin/nologin
bob:x:1027:100::/var/services/homes/bob:/sbin/nologin
carol:x:1028:100:Carol:/var/services/homes/carol:/sbin/nologin
@@GROUP
administrators:x:101:admin,alice
users:x:100:
family:x:65536:alice,bob
alice:x:65537:alice
@@VERSION
productversion="7.2.2"
majorversion="7"
DS920
@@DF
"""


def test_discovery():
    d = migrate.parse_discovery(OUT, local_users={"carol"})
    assert [s["name"] for s in d["shares"]] == ["photo", "Family Docs", "music"]
    assert d["shares"][1]["path"] == "/volume1/Family Docs" and d["shares"][2]["volume"] == "/volume2"
    assert [u["name"] for u in d["users"]] == ["alice", "bob", "carol"]
    alice = d["users"][0]
    assert alice["full_name"] == "Alice Example" and alice["home"] and not alice["exists"]
    assert d["users"][2]["exists"] and not d["users"][2]["home"]
    assert d["groups"] == [{"name": "family", "members": ["alice", "bob"]}]       # (not 'users', not per-user groups)
    assert d["homes"]["bob"] == "/volume1/homes/bob"
    assert "7.2.2" in d["system"]


def test_dsm_permissions_only_explicit_allow():
    users = [{"name": "alice", "is_writable": True}, {"name": "bob", "is_readonly": True},
             {"name": "eve", "is_writable": True, "is_deny": True}, {"name": "carol"}, {"name": "admin", "is_writable": True}]
    assert migrate.map_permissions(users, False) == (["bob"], ["alice"])
    groups = [{"name": "family", "is_readonly": True}, {"name": "administrators", "is_writable": True}]
    assert migrate.map_permissions(groups, True) == (["@family"], [])


def test_rsync_command_is_safe():
    src = {"host": "ds920.local", "port": 2222, "user": "admin"}
    cmd = migrate.rsync_cmd(src, "/volume1/Family Docs", "/volume1/Family Docs", delete=False)
    assert cmd[:3] == ["sshpass", "-e", "rsync"]
    assert "--chmod=ug-s" in cmd and "-rlptgoH" in cmd and "--protect-args" in cmd     # (no -D: no device files)
    assert "--exclude=@eaDir" in cmd and "--exclude=#recycle" in cmd and "--delete" not in cmd
    assert cmd[-2] == "admin@ds920.local:/volume1/Family Docs/" and cmd[-1] == "/volume1/Family Docs/" and cmd[-3] == "--"
    ssh = cmd[cmd.index("-e", 3) + 1]
    assert "StrictHostKeyChecking=yes" in ssh and "-p 2222" in ssh
    assert "--delete" in migrate.rsync_cmd(src, "/a", "/b", delete=True)


def test_progress():
    assert migrate.parse_progress("      1,234,567  12%   10.00MB/s    0:01:00 (xfr#3, to-chk=10/20)\r  2,000,000  20%  1MB/s") == (2000000, 20)
    assert migrate.parse_progress("sending incremental file list\n") is None


def test_source_checks():
    import pytest
    from fastapi import HTTPException
    for bad in [{"host": "-oProxyCommand=x"}, {"host": "nas; rm"}, {"user": "-l"}, {"base": "/volume1; reboot"}, {"base": "volume1"}]:
        s = migrate.Source(**{"host": "nas.local", "user": "admin", "password": "x", **bad})
        with pytest.raises(HTTPException):
            migrate._check_source(s)
    migrate._check_source(migrate.Source(host="192.168.1.20", user="admin", password="x"))


@pytest.mark.skipif(not shutil.which("rsync"), reason="needs rsync")
def test_copying_again_never_loses_what_changed_here(tmp_path):
    import subprocess
    import time as t
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "report.odt").write_bytes(b"v1 on the old NAS")
    (old / "gone-there.txt").write_bytes(b"deleted on the old NAS later")
    cmd = migrate.rsync_cmd({"host": "h", "port": 22, "user": "u"}, str(old), str(new), delete=True, stamp="S")
    i = cmd.index("-e", 3)
    local = cmd[2:i] + cmd[i + 2:-2] + [str(old) + "/", str(new) + "/"]     # (the same options, run locally)
    subprocess.run(local, check=True, capture_output=True)
    t.sleep(1.1)
    (new / "report.odt").write_bytes(b"v2 edited here after the switch")       # (newer here)
    (new / "made-here.txt").write_bytes(b"new work")
    os.remove(old / "gone-there.txt")
    subprocess.run(local, check=True, capture_output=True)
    assert (new / "report.odt").read_bytes() == b"v2 edited here after the switch"
    bin_ = new / "#recycle" / "Replaced by migration S"
    assert (bin_ / "made-here.txt").read_bytes() == b"new work"                 # (deleted by --delete: kept aside)
    assert (bin_ / "gone-there.txt").exists()


def test_verify_command_changes_nothing():
    cmd = migrate.verify_cmd({"host": "ds920.local", "port": 22, "user": "admin"}, "/volume1/photo", "/volume1/photo")
    assert "--dry-run" in cmd and "--checksum" in cmd and "--itemize-changes" in cmd and "--protect-args" in cmd
    assert not any(a in cmd for a in ("-rlptgoH", "--backup", "--update")) and "--exclude=@eaDir" in cmd
    assert cmd[-2:] == ["admin@ds920.local:/volume1/photo/", "/volume1/photo/"] and cmd[-3] == "--"


def test_verify_parser():
    out = """*deleting   extra.txt
cL+++++++++ link -> s.txt
>f+++++++++ missing.txt
cd+++++++++ newdir/
>f+++++++++ newdir/z
>fc.T...... sub/x
.d..t...... sub/
.f..T...... same-but-touched.txt

Number of files: 8 (reg: 4, dir: 3, link: 1)
Number of regular files transferred: 3
"""
    vr = migrate.VerifyResult()
    full = [x for x in (vr.line(ln) for ln in out.splitlines()) if x]
    r = vr.result()
    assert r["checked"] == 4 and r["missing"] == 4 and r["differ"] == 1 and r["extra"] == 1
    assert r["samples"]["differ"] == ["sub/x"] and "missing\tnewdir/z" in full and "extra\textra.txt" in full


@pytest.mark.skipif(not shutil.which("rsync"), reason="needs rsync")
def test_verify_finds_damage_and_touches_nothing(tmp_path):
    import subprocess
    import time as t
    old, new = tmp_path / "old", tmp_path / "new"
    for d in (old, new, old / "sub", new / "sub"):
        d.mkdir()
    (old / "a.jpg").write_bytes(b"photo")
    (new / "a.jpg").write_bytes(b"photo")
    (old / "sub" / "b.doc").write_bytes(b"AAAA")
    (new / "sub" / "b.doc").write_bytes(b"AAAB")                   # (same size, one byte different: only -c sees it)
    os.utime(new / "sub" / "b.doc", (os.path.getmtime(old / "sub" / "b.doc"),) * 2)
    (old / "lost.txt").write_bytes(b"never arrived")
    (new / "@eaDir").mkdir()                                       # (excluded: not reported)
    since = t.time() - 3600
    cmd = migrate.verify_cmd({"host": "h", "port": 22, "user": "u"}, str(old), str(new))
    i = cmd.index("-e", 3)
    local = cmd[2:i] + cmd[i + 2:-2] + [str(old) + "/", str(new) + "/"]
    before = sorted(os.listdir(new))
    p = subprocess.run(local, capture_output=True, text=True, check=True)
    vr = migrate.VerifyResult(str(new), since)
    for ln in p.stdout.splitlines():
        vr.line(ln)
    r = vr.result()
    assert r["samples"]["missing"] == ["lost.txt"] and r["samples"]["differ"] == ["sub/b.doc"] and r["extra"] == 0
    assert r["newer_here"] == 1 and r["checked"] == 3
    assert sorted(os.listdir(new)) == before and (new / "sub" / "b.doc").read_bytes() == b"AAAB"


def test_verify_endpoint_in_dev(monkeypatch, tmp_path):
    from fastapi import HTTPException
    monkeypatch.setattr(migrate, "DIR", str(tmp_path))
    monkeypatch.setattr(migrate, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(migrate, "JOB", str(tmp_path / "job.json"))
    monkeypatch.setattr(migrate, "LOG", str(tmp_path / "copy.log"))
    with pytest.raises(HTTPException):
        migrate.verify(migrate.Sync(password="x"))
    migrate._save({"source": {"host": "h", "port": 22, "user": "u"}, "finished": 1,
                   "jobs": [{"label": "photo", "from": "/volume1/photo", "to": str(tmp_path / "photo"), "kind": "share", "status": "done"}]})
    migrate.verify(migrate.Sync(password="x"))
    s = migrate._state()
    assert s["jobs"][0]["verify"]["status"] == "verified" and s["verified"] and s["jobs"][0]["status"] == "done"
    assert not os.path.exists(migrate.JOB)                         # (the password file is gone)
    with pytest.raises(HTTPException):
        migrate.verify_list(0)
