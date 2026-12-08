"""Encrypted VMware backups: new folder, converting existing backups, unlocking with the password, tampering."""
import base64
import os
import shutil

import pytest

os.environ["CYN_DEV"] = "1"

from cairnstone import backup, vmcrypt, vmoffsite, vmware  # noqa: E402
from test_vmware import FakeVS, share  # noqa: E402,F401

PW = "a long enough password"


def _api():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(vmware.router)
    app.dependency_overrides[vmware.require_admin] = lambda: {"user": "admin", "admin": True}
    return TestClient(app)


def _cfg(**kw):
    vmware._save_config({**vmware.config(), "host": "vc", "user": "u", "password": "p", "share": "vmbackups",
                         "jobs": [{"id": "j1", "name": "One", "vms": ["vm-1"], "keep_last": 5, "cbt": False}], **kw})


def _disk_of(repo, uuid="u-web"):
    (_, m), *_ = reversed(repo.backups()[uuid])
    return b"".join(repo.blocks(next(f for f in m["files"] if f["kind"] == "extent")["chunks"]))


def test_key_file_round_trip():
    info, master = vmcrypt.new_repo_file(PW)
    assert vmcrypt.unlock(info, PW) == master and vmcrypt.matches(info, master)
    with pytest.raises(vmcrypt.BadPassword):
        vmcrypt.unlock(info, "not the password!!")
    info2 = vmcrypt.rewrap(info, master, "another long password")
    assert vmcrypt.unlock(info2, "another long password") == master
    with pytest.raises(vmcrypt.BadPassword):
        vmcrypt.unlock(info2, PW)


def test_encrypted_from_the_start(share):  # noqa: F811
    _cfg()
    c = _api()
    assert c.post("/api/vmware/encryption", json={"password": PW}).json() == {"ok": True, "converting": False}
    assert "repo_key" not in c.get("/api/vmware").json()["config"]                       # (never shown)
    disk = os.urandom(vmware.CHUNK) + b"secret-marker" * 1000
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    repo = vmware.open_repo()
    assert repo.crypto and _disk_of(repo) == disk
    # nothing readable in the folder: no plain data, no plain manifests, piece names aren't SHA-256 of the data
    for dp, _, fs in os.walk(share / "VMware"):
        for f in fs:
            data = open(os.path.join(dp, f), "rb").read()
            assert b"secret-marker" not in data and (f == "repo.json" or data.startswith(vmcrypt.MAGIC)), f
    import hashlib
    assert not repo.has(hashlib.sha256(disk[:vmware.CHUNK]).hexdigest())
    # a changed piece is noticed
    (_, m), = repo.backups()["u-web"]
    h = next(x for f in m["files"] for x in f["chunks"] if not x.startswith("0:"))
    p = share / "VMware/chunks" / h[:2] / h
    blob = bytearray(p.read_bytes())
    blob[-1] ^= 1
    p.write_bytes(bytes(blob))
    with pytest.raises(vmware.VMError, match="damaged"):
        repo.get(h)
    # a plain manifest planted in an encrypted folder isn't taken
    plant = share / "VMware/vms/u-evil/20990101-000000"
    plant.mkdir(parents=True)
    (plant / "manifest.json").write_text('{"vm": "evil", "files": []}')
    assert "u-evil" not in repo.backups()
    repo.close()


def test_existing_backups_are_encrypted_then_unlocked_elsewhere(share):  # noqa: F811
    _cfg()
    disk = os.urandom(vmware.CHUNK * 2 + 5)
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    c = _api()
    r = c.post("/api/vmware/encryption", json={"password": PW})
    assert r.json() == {"ok": True, "converting": True}                     # (in DEV it ran right away)
    assert vmware.read_status()["encrypting"]["state"] == "ok"
    repo = vmware.open_repo()
    assert repo.strict and _disk_of(repo) == disk
    blobs = [open(os.path.join(dp, f), "rb").read() for dp, _, fs in os.walk(share / "VMware/chunks") for f in fs]
    assert blobs and all(b.startswith(vmcrypt.MAGIC) for b in blobs)          # (the plain pieces are gone)
    repo.close()
    # a new NAS (no key): locked until the password is given
    vmware._save_config({**vmware.config(), "repo_key": ""})
    with pytest.raises(vmware.VMError, match="encrypted"):
        vmware.open_repo()
    ov = c.get("/api/vmware").json()
    assert ov["backups"] == [] and "encrypted" in ov["repo_error"]
    assert c.post("/api/vmware/encryption/unlock", json={"password": "wrong password here"}).status_code == 403
    assert c.post("/api/vmware/encryption/unlock", json={"password": PW}).status_code == 200
    assert _disk_of(vmware.open_repo()) == disk
    # a new password: the old one stops working, the backups stay as they are
    assert c.post("/api/vmware/encryption/password", json={"password": "the new long password"}).status_code == 200
    vmware._save_config({**vmware.config(), "repo_key": ""})
    assert c.post("/api/vmware/encryption/unlock", json={"password": PW}).status_code == 403
    assert c.post("/api/vmware/encryption/unlock", json={"password": "the new long password"}).status_code == 200
    assert _disk_of(vmware.open_repo()) == disk


@pytest.mark.skipif(not shutil.which("restic"), reason="restic isn't installed")
def test_offsite_copy_of_encrypted_backups_onto_a_new_nas(share, tmp_path, monkeypatch):  # noqa: F811
    bdir = tmp_path / "backupstate"
    bdir.mkdir()
    monkeypatch.setattr(backup, "DIR", str(bdir))
    monkeypatch.setattr(backup, "TASKS", str(bdir / "tasks.json"))
    for k, v in {"DIR": tmp_path / "state", "LOCK": tmp_path / "state/copy.lock", "LOG": tmp_path / "state/offsite.log"}.items():
        monkeypatch.setattr(vmoffsite, k, str(v))
    _cfg()
    c = _api()
    c.post("/api/vmware/encryption", json={"password": PW})
    disk = os.urandom(vmware.CHUNK + 77)
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    (ver, _), = vmware.open_repo().backups()["u-web"]
    t = {"id": "c1", "name": "Copy", "sources": [vmoffsite.SRC], "exclude": [], "dest": {"type": "local", "path": str(tmp_path / "off"), "uuid": ""},
         "schedule": {"enabled": False}, "retention": {}}
    backup.save_tasks([t])
    open(backup._pw_file("c1"), "w").write("restic password")
    backup.do_backup("c1")
    snap = vmoffsite.snapshots("c1")[0]["id"]
    # the new NAS: empty folder, no key
    shutil.rmtree(share / "VMware")
    vmware._save_config({**vmware.config(), "repo_key": ""})
    with pytest.raises(RuntimeError, match="encrypted"):
        vmoffsite.versions("c1", snap)                                     # (only listing: nothing written here)
    assert not (share / "VMware/repo.json").exists()
    assert c.post(f"/api/vmware/offsite/c1/unlock", json={"snap": snap, "password": "wrong password!!"}).status_code == 403
    r = c.post(f"/api/vmware/offsite/c1/unlock", json={"snap": snap, "password": PW})
    assert r.status_code == 200, r.text
    assert [v["version"] for v in vmoffsite.versions("c1", snap)] == [ver]
    vmoffsite.bring_back("c1", snap, "u-web", ver, log=lambda x: None)
    assert _disk_of(vmware.open_repo()) == disk


def test_disk_images_from_encrypted_backups(share):  # noqa: F811
    from cairnstone import vmbrowse
    _cfg()
    _api().post("/api/vmware/encryption", json={"password": PW})
    disk = os.urandom(vmware.CHUNK) + bytes(vmware.CHUNK) + os.urandom(999)
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    repo = vmware.open_repo()
    (_, m), = repo.backups()["u-web"]
    ext = next(f for f in m["files"] if f["kind"] == "extent")
    path = vmbrowse.assemble(repo, ext["chunks"], ext["size"], "test/disk.img", verify=True)
    assert open(path, "rb").read() == disk                # (what Browse files and Instant Recovery start from)
    repo.work.remove("test/disk.img")
    repo.close()



def test_tampering_with_repo_json_in_the_share_changes_nothing(share):  # noqa: F811
    """Someone who can write to the shared folder deletes or edits repo.json: the NAS keeps its own copy."""
    import json
    _cfg()
    c = _api()
    c.post("/api/vmware/encryption", json={"password": PW})
    disk = os.urandom(vmware.CHUNK + 3)
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    rj = share / "VMware/repo.json"
    original = json.loads(rj.read_text())
    rj.unlink()                                                             # (gone: encryption "off"?)
    assert vmware.run_backup(FakeVS(disk), job_id="j1")["state"] == "ok"
    assert json.loads(rj.read_text()) == original                           # (put back from the NAS's copy)
    repo = vmware.open_repo()
    assert repo.crypto and len(repo.backups()["u-web"]) == 2 and _disk_of(repo) == disk
    blobs = [open(os.path.join(dp, f), "rb").read() for dp, _, fs in os.walk(share / "VMware/chunks") for f in fs]
    assert all(b.startswith(vmcrypt.MAGIC) for b in blobs)                  # (nothing stored readable)
    repo.close()
    rj.write_text(json.dumps({**original, "converted": False}))             # (let plain, forged manifests in?)
    plant = share / "VMware/vms/u-web/20991231-000000"
    plant.mkdir(parents=True)
    (plant / "manifest.json").write_text('{"vm": "web", "time": 4102444800, "files": []}')
    repo = vmware.open_repo()
    assert repo.strict and "20991231-000000" not in [v for v, _ in repo.backups()["u-web"]]
    assert json.loads(rj.read_text()) == original
    repo.close()
    # a plain (no key) clean-up never deletes encrypted versions it can't read
    vmware._save_config({**vmware.config(), "repo_key": "", "repo_info": {}})
    rj.unlink()
    r = vmware.Repo(str(share), "VMware")
    with pytest.raises(vmware.VMError, match="clean-up stopped"):
        r.gc()
    r.close()
    assert len(list((share / "VMware/vms/u-web").iterdir())) >= 2
    # turning encryption on again can't replace the key while this NAS has one
    vmware._save_config({**vmware.config(), "repo_key": base64.b64encode(b"x" * 64).decode()})
    assert c.post("/api/vmware/encryption", json={"password": "another long password"}).status_code == 409
