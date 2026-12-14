import os


def test_smb_fast_sync_switch():
    from cairnstone.shares import smb_block
    s = {"name": "BACKUPS", "path": "/volume1/BACKUPS", "read_users": ["rustus"], "write_users": ["rustus"], "smb": True}
    assert "strict sync" not in smb_block(s)                          # (default: flushes wait for the drives)
    assert "   strict sync = no" in smb_block({**s, "_fast_sync": True})


def test_share_settings_edit(monkeypatch):
    from cairnstone import shares as sh
    data = [{"name": "media", "path": "/v/media", "smb": True, "nfs": False, "recycle_bin": True, "description": ""},
            {"name": "vault", "path": "/v/vault", "encrypted": True, "cipher": "/v/@enc/vault", "smb": True}]
    monkeypatch.setattr(sh, "load", lambda: data)
    written = []
    monkeypatch.setattr(sh, "write_configs", lambda s: written.append(True))
    ran = []
    monkeypatch.setattr(sh, "DEV", False)
    monkeypatch.setattr(sh, "_btrfs_path", lambda p: True)
    monkeypatch.setattr(sh, "run", lambda cmd, **kw: ran.append(cmd) or "")
    sh.put_settings("media", sh.ShareSettings(description="Films\nand TV", recycle_bin=False, nfs=True, nfs_clients="192.168.1.0/24", compress=True), None)
    m = data[0]
    assert m["description"] == "Films and TV" and not m["recycle_bin"] and m["nfs"] and m["nfs_clients"] == "192.168.1.0/24" and m["compress"]
    assert ran == [["btrfs", "property", "set", "/v/media", "compression", "zstd"]]
    import pytest
    from fastapi import HTTPException
    for body in (sh.ShareSettings(nfs=True), sh.ShareSettings(compress=True)):
        with pytest.raises(HTTPException):
            sh.put_settings("vault", body, None)
    with pytest.raises(HTTPException):
        sh.put_settings("media", sh.ShareSettings(nfs_clients="* (rw,no_root_squash)"), None)
    with pytest.raises(HTTPException):
        sh.put_settings("nope", sh.ShareSettings(), None)


def test_lock_names_programs_using_the_folder(tmp_path):
    from cairnstone.shares import holders
    (tmp_path / "a.txt").write_text("x")
    assert not any(h.endswith(f"({os.getpid()})") for h in holders(str(tmp_path)))
    with open(tmp_path / "a.txt") as f:                   # (this test holds a file open inside the folder)
        assert any(h.endswith(f"({os.getpid()})") for h in holders(str(tmp_path) + "/"))
        assert not any(h.endswith(f"({os.getpid()})") for h in holders(str(tmp_path) + "x"))
        f.read()


def test_encrypted_folders_are_opened_with_their_permissions_enforced(monkeypatch):
    import subprocess as sp
    from cairnstone import shares
    monkeypatch.setattr(shares, "DEV", False)
    out = {"v": "{ path=/usr/bin/gocryptfs ; argv[]=/usr/bin/gocryptfs -fg -q -allow_other -acl -passfile /run/x /c /p ; }"}
    monkeypatch.setattr(shares.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, out["v"], ""))
    s = {"name": "Secret", "path": "/volume1/Secret", "encrypted": True}
    assert shares.acls_enforced(s)
    out["v"] = out["v"].replace(" -acl", "")
    assert not shares.acls_enforced(s)
    assert shares.acls_enforced({"name": "Plain", "path": "/volume1/Plain"})
    src = open(shares.__file__).read()
    assert src.count("-allow_other -acl") == 1 and src.count('"-allow_other", "-acl"') == 1
