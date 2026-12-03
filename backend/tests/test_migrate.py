"""Migration Assistant: reading what the old NAS has, DSM permissions, the rsync command, progress."""
import os
import shutil

import pytest  # noqa: E402

os.environ["CYN_DEV"] = "1"

from cynthology import migrate  # noqa: E402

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
