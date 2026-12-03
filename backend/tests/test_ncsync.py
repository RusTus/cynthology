import base64
import os
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import auth, files, ncsync, passkeys, privileges, shares, twofa, webdav  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "sub" / "a.txt").write_text("hello")
    (docs / ".snapshots").mkdir()
    monkeypatch.setattr(ncsync, "FILE", str(tmp_path / "nc.json"))
    monkeypatch.setattr(privileges, "FILE", str(tmp_path / "priv.json"))
    monkeypatch.setattr(passkeys, "FILE", str(tmp_path / "pk.json"))
    monkeypatch.setattr(shares, "load", lambda: [{"name": "docs", "path": str(docs), "read_users": [], "write_users": ["alice"]}])
    monkeypatch.setattr(shares, "home_path", lambda u: None)
    monkeypatch.setattr(auth, "_is_admin", lambda u: False)
    monkeypatch.setattr(privileges, "_is_admin", lambda u: False)
    monkeypatch.setattr(files, "_matches", lambda u, lst: u in lst)
    monkeypatch.setattr(twofa, "enabled", lambda u: False)
    monkeypatch.setattr(webdav, "authenticate", lambda header, ip: None)       # (account passwords: not in this test)
    ncsync.FLOWS.clear()
    app = FastAPI()
    app.include_router(ncsync.router)
    app.include_router(ncsync.api)
    app.mount("/remote.php", ncsync.dav_app)
    app.dependency_overrides[auth.current_user] = lambda: {"user": "alice", "admin": False}
    return TestClient(app), docs


def basic(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


def test_login_flow_v2(env):
    c, _ = env
    assert c.get("/status.php").json()["installed"] is True
    caps = c.get("/ocs/v2.php/cloud/capabilities?format=json").json()["ocs"]["data"]
    assert caps["capabilities"]["dav"]["chunking"] == "1.0"
    s = c.post("/index.php/login/v2", headers={"User-Agent": "Mozilla/5.0 (Linux) mirall/3.13.0 (Nextcloud, linux-6.1)"}).json()
    poll = s["poll"]["token"]
    login = s["login"].rsplit("/", 1)[1]
    assert c.post("/index.php/login/v2/poll", data={"token": poll}).status_code == 404       # not yet
    assert c.get(f"/index.php/login/v2/flow/{login}").status_code == 200
    assert c.post(f"/api/ncsync/grant?flow={login}").json() == {"ok": True}
    r = c.post("/index.php/login/v2/poll", content=f"token={poll}", headers={"Content-Type": "application/x-www-form-urlencoded"}).json()
    assert r["loginName"] == "alice" and len(r["appPassword"]) > 40
    assert c.post("/index.php/login/v2/poll", data={"token": poll}).status_code == 404       # only once
    u = c.get("/ocs/v1.php/cloud/user?format=json", headers=basic("alice", r["appPassword"])).json()
    assert u["ocs"]["data"]["id"] == "alice" and u["ocs"]["meta"]["statuscode"] == 100
    apps = c.get("/api/ncsync/apps").json()
    assert len(apps) == 1 and "Nextcloud" in apps[0]["name"]
    c.delete(f"/api/ncsync/apps/{apps[0]['id']}")
    assert c.get("/ocs/v1.php/cloud/user", headers=basic("alice", r["appPassword"])).status_code == 401


def test_flow_v1_redirect(env):
    c, _ = env
    r = c.post("/api/ncsync/grant").json()
    assert r["redirect"].startswith("nc://login/server:http://testserver&user:alice&password:")


def test_dav_listing_and_etags(env):
    c, docs = env
    pw = ncsync.new_app_password("alice", "test")
    H = basic("alice", pw)
    r = c.request("PROPFIND", "/remote.php/dav/files/alice/", headers={**H, "Depth": "1"})
    assert r.status_code == 207 and "/remote.php/dav/files/alice/docs/" in r.text and "oc:permissions>GCK<" in r.text
    r = c.request("PROPFIND", "/remote.php/dav/files/alice/docs", headers={**H, "Depth": "1"})
    assert "sub/" in r.text and ".snapshots" not in r.text
    def etag(path):
        t = c.request("PROPFIND", path, headers={**H, "Depth": "0"}).text
        return t.split("<d:getetag>")[1].split("</d:getetag>")[0]
    root0, docs0 = etag("/remote.php/dav/files/alice/"), etag("/remote.php/dav/files/alice/docs/")
    time.sleep(0.01)
    (docs / "sub" / "a.txt").write_text("changed deep inside")     # (as if from SMB)
    ncsync._gen_cache.clear()
    ncsync._tree.clear()
    assert etag("/remote.php/dav/files/alice/") != root0 and etag("/remote.php/dav/files/alice/docs/") != docs0
    assert c.request("PROPFIND", "/remote.php/dav/files/bob/", headers={**H, "Depth": "0"}).status_code == 403


def test_put_mtime_and_chunked_upload(env):
    c, docs = env
    H = basic("alice", ncsync.new_app_password("alice", "test"))
    r = c.put("/remote.php/dav/files/alice/docs/new.txt", content=b"abc", headers={**H, "X-OC-Mtime": "1600000000"})
    assert r.status_code == 201 and r.headers["X-OC-MTime"] == "accepted" and r.headers["OC-FileId"]
    assert int(os.stat(docs / "new.txt").st_mtime) == 1600000000
    dest = "http://testserver/remote.php/dav/files/alice/docs/sub/big.bin"
    assert c.request("MKCOL", "/remote.php/dav/uploads/alice/tx1", headers={**H, "Destination": dest}).status_code == 201
    for i, part in enumerate([b"A" * 1000, b"B" * 1000, b"C" * 5], start=1):
        assert c.put(f"/remote.php/dav/uploads/alice/tx1/{i}", content=part, headers=H).status_code == 201
    assert "<d:getcontentlength>1000</d:getcontentlength>" in c.request("PROPFIND", "/remote.php/dav/uploads/alice/tx1", headers={**H, "Depth": "1"}).text
    r = c.request("MOVE", "/remote.php/dav/uploads/alice/tx1/.file",
                  headers={**H, "Destination": dest, "OC-Total-Length": "2005", "X-OC-Mtime": "1600000001"})
    assert r.status_code == 201, r.text
    assert (docs / "sub" / "big.bin").read_bytes() == b"A" * 1000 + b"B" * 1000 + b"C" * 5
    r = c.request("MOVE", "/remote.php/dav/files/alice/docs/new.txt", headers={**H, "Destination": "http://testserver/remote.php/dav/files/alice/docs/sub/moved.txt"})
    assert r.status_code == 201 and (docs / "sub" / "moved.txt").exists()
    assert c.request("MOVE", "/remote.php/dav/files/alice/docs/sub/moved.txt",
                     headers={**H, "Destination": "http://testserver/etc/passwd"}).status_code == 400


def test_stale_client_cannot_overwrite_newer_version(env):
    import time
    c, docs = env
    H = basic("alice", ncsync.new_app_password("alice", "test"))
    url = "/remote.php/dav/files/alice/docs/plan.txt"
    tag = c.put(url, content=b"v1", headers=H).headers["ETag"]
    time.sleep(0.01)
    (docs / "plan.txt").write_bytes(b"v2 edited over SMB")                       # (changed meanwhile)
    r = c.put(url, content=b"v1 + phone edits", headers={**H, "If-Match": tag})
    assert r.status_code == 412 and (docs / "plan.txt").read_bytes() == b"v2 edited over SMB"
    fresh = c.request("PROPFIND", url, headers={**H, "Depth": "0"}).text
    now = fresh.split("<d:getetag>")[1].split("</d:getetag>")[0].replace("&quot;", "\"")
    assert c.put(url, content=b"v3", headers={**H, "If-Match": now}).status_code == 204
    assert c.put(url, content=b"x", headers={**H, "If-None-Match": "*"}).status_code == 412
    assert (docs / "plan.txt").read_bytes() == b"v3"


def test_overwriting_move_keeps_the_old_one_until_done(env, monkeypatch):
    from cynthology import safepath
    c, docs = env
    H = basic("alice", ncsync.new_app_password("alice", "test"))
    (docs / "a.txt").write_bytes(b"new")
    (docs / "b.txt").write_bytes(b"old but precious")
    to_b = {**H, "Destination": "http://testserver/remote.php/dav/files/alice/docs/b.txt", "Overwrite": "T"}

    def broken(*a, **k):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(safepath, "move_at", broken)
        with pytest.raises(OSError):
            c.request("MOVE", "/remote.php/dav/files/alice/docs/a.txt", headers=to_b)
    assert (docs / "b.txt").read_bytes() == b"old but precious" and (docs / "a.txt").exists()
    assert not [n for n in os.listdir(docs) if n.endswith(".replaced")]          # (nothing half-done left over)
    assert c.request("MOVE", "/remote.php/dav/files/alice/docs/a.txt", headers=to_b).status_code == 204
    assert (docs / "b.txt").read_bytes() == b"new" and not (docs / "a.txt").exists()
    assert not [n for n in os.listdir(docs) if n.endswith(".replaced")]


def test_password_rules(env, monkeypatch):
    c, _ = env
    assert c.request("PROPFIND", "/remote.php/dav/files/alice/", headers=basic("alice", "wrong")).status_code == 401
    seen = []
    monkeypatch.setattr(webdav, "authenticate", lambda header, ip: seen.append(1) or {"user": "alice", "admin": False})
    assert c.request("PROPFIND", "/remote.php/dav/files/alice/", headers={**basic("alice", "acct-pw"), "Depth": "0"}).status_code == 207
    monkeypatch.setattr(twofa, "enabled", lambda u: True)          # with 2-step verification: app passwords only
    assert c.request("PROPFIND", "/remote.php/dav/files/alice/", headers=basic("alice", "acct-pw")).status_code == 401
    privileges.FILE and c  # (privileges: denied users are refused)
    import json
    open(privileges.FILE, "w").write(json.dumps({"sync": {"mode": "deny", "users": ["alice"]}}))
    pw = ncsync.new_app_password("alice", "t")
    assert c.request("PROPFIND", "/remote.php/dav/files/alice/", headers=basic("alice", pw)).status_code == 403


def test_expired_flow_is_unavailable_on_all_flow_endpoints(env):
    c, _ = env
    result = c.post("/index.php/login/v2").json()
    poll = result["poll"]["token"]
    login = result["login"].rsplit("/", 1)[1]
    assert c.post(f"/api/ncsync/grant?flow={login}").status_code == 200
    ncsync.FLOWS[poll]["exp"] = time.time() - 1

    assert c.get(f"/index.php/login/v2/flow/{login}").status_code == 404
    assert c.get(f"/index.php/login/v2/info/{login}").status_code == 404
    assert c.post("/index.php/login/v2/poll", data={"token": poll}).status_code == 404
    assert poll not in ncsync.FLOWS


def test_locked_folder_stays_listed(env, monkeypatch):
    from cynthology import shares
    c, docs = env
    H = basic("alice", ncsync.new_app_password("alice", "test"))
    base = shares.load()[0]
    monkeypatch.setattr(shares, "load", lambda: [{**base, "encrypted": True}])
    monkeypatch.setattr(shares, "unlocked", lambda s: False)
    ncsync._gen_cache.clear()
    ncsync._tree.clear()
    r = c.request("PROPFIND", "/remote.php/dav/files/alice/", headers={**H, "Depth": "1"})
    assert r.status_code == 207 and "/docs/" in r.text                 # (not gone: the apps keep their copies)
    assert c.request("PROPFIND", "/remote.php/dav/files/alice/docs/", headers={**H, "Depth": "1"}).status_code == 423


def test_cross_volume_move_failing_halfway_restores_the_old_one(env, monkeypatch):
    import errno
    from cynthology import safepath
    c, docs = env
    H = basic("alice", ncsync.new_app_password("alice", "test"))
    (docs / "a.txt").write_bytes(b"new")
    (docs / "b.txt").write_bytes(b"old but precious")
    to_b = {**H, "Destination": "http://testserver/remote.php/dav/files/alice/docs/b.txt", "Overwrite": "T"}
    real_rename = os.rename

    def rename(src, dst, src_dir_fd=None, dst_dir_fd=None):
        if src == "a.txt":
            raise OSError(errno.EXDEV, "cross-device")              # (another subvolume: copy + delete)
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def half_copy(sfd, sname, dfd, dname, owner=None):
        fd = os.open(dname, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=dfd)
        os.write(fd, b"ne")
        os.close(fd)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(safepath.os, "rename", rename)
    monkeypatch.setattr(safepath, "copy_at", half_copy)
    with pytest.raises(OSError):
        c.request("MOVE", "/remote.php/dav/files/alice/docs/a.txt", headers=to_b)
    assert (docs / "b.txt").read_bytes() == b"old but precious" and (docs / "a.txt").read_bytes() == b"new"
    assert not [n for n in os.listdir(docs) if n.endswith(".replaced")]
