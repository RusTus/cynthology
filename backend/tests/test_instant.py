"""Instant VM Recovery: the folder put together from a backup, the NFS export, and the session's life (vSphere faked)."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import instant, shares, vmware  # noqa: E402
from test_vmware import FakeVS, _cfg  # noqa: E402,F401


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = tmp_path / "vmbackups"
    s.mkdir()
    monkeypatch.setattr(shares, "load", lambda: [{"name": "vmbackups", "path": str(s), "read_users": [], "write_users": ["@administrators"]}])
    for mod, names in ((vmware, ("DIR", "CFG", "STATUS", "LOG")), (instant, ("DIR", "STATE", "EXPORTS", "LOG"))):
        for k in names:
            monkeypatch.setattr(mod, k, str(tmp_path / "state" / {"DIR": "", "CFG": "config.json", "STATUS": "status.json", "LOG": f"{mod.__name__}.log",
                                                                   "STATE": "instant.json", "EXPORTS": "cyn-instant.exports"}[k]).rstrip("/"))
    os.makedirs(tmp_path / "state")
    calls = []
    monkeypatch.setattr(instant, "host_ip", lambda vs, h: "192.0.2.10")
    monkeypatch.setattr(instant, "add_nfs_datastore", lambda vs, h, ip, path, name: calls.append(("mount", ip, path, name)) or "datastore-9")
    monkeypatch.setattr(instant, "remove_datastore", lambda vs, h, ds: calls.append(("unmount", ds)))
    monkeypatch.setattr(instant, "datastore_vms", lambda vs, ds: [])
    monkeypatch.setattr(instant, "relocate", lambda vs, vm, ds, progress=None: [progress and progress(50), calls.append(("relocate", vm, ds))])
    monkeypatch.setattr(instant, "power_off_and_unregister", lambda vs, vm: calls.append(("remove", vm)))
    return s, calls


def test_runs_from_the_backup_then_moves_away(env):
    share, calls = env
    disk = os.urandom(vmware.CHUNK) + bytes(vmware.CHUNK)
    vs = FakeVS(disk)
    vs.files["[ds1] web/web.vmx"] = b'displayName = "web"\nscsi0:0.fileName = "web-000009.vmdk"\nethernet0.present = "TRUE"\nethernet0.startConnected = "TRUE"\n'
    vs.power_on = lambda vid: calls.append(("on", vid))
    _cfg(cbt=False)
    vmware.run_backup(vs)
    repo = vmware.open_repo()
    ver, m = repo.backups()["u-web"][-1]
    s = instant.new_session({"uuid": "u-web", "version": ver, "name": "web-instant", "host": "host-1"})
    st = instant.start({"id": s["id"], "uuid": "u-web", "version": ver, "name": "web-instant", "host": "host-1"}, vs=vs, repo=repo, log=lambda x: None)
    assert st["state"] == "running", st
    folder = share.parent / ".cynthology-work/vmware/instant" / s["id"]
    assert (folder / "web-flat.vmdk").read_bytes() == disk                    # (the disk, from the backup's pieces)
    vmx = (folder / "web.vmx").read_text()
    assert 'displayName = "web-instant"' in vmx and 'ethernet0.startConnected = "FALSE"' in vmx and '"TRUE"\nethernet0.startConnected' not in vmx
    assert 'scsi0:0.fileName = "web.vmdk"' in vmx
    assert 'RW 16384 VMFS "web-flat.vmdk"' in (folder / "web.vmdk").read_text()
    exports = open(instant.EXPORTS).read()
    assert f'"{folder}" 192.0.2.10(rw,no_root_squash,sync,no_subtree_check,fsid=' in exports     # (that host only)
    assert ("mount", "127.0.0.1", str(folder), f"cyn-instant-{s['id']}") in calls and ("on", "vm-2") in calls
    assert vs.registered == [(f"[cyn-instant-{s['id']}] web.vmx", "web-instant")]
    # the backup itself is untouched by the running VM's writes
    (folder / "web-flat.vmdk").write_bytes(b"written by the VM")
    ext = next(f for f in m["files"] if f["kind"] == "extent")
    assert b"".join(repo.blocks(ext["chunks"])) == disk
    instant.move(s["id"], "fast-ssd", vs=vs, repo=repo, log=lambda x: None)
    assert ("relocate", "vm-2", "fast-ssd") in calls and ("unmount", "datastore-9") in calls
    assert not folder.exists() and "rw" not in open(instant.EXPORTS).read()
    done = instant.sessions()
    assert len(done) == 1 and done[0]["state"] == "moved" and done[0]["progress"] == 100 and done[0]["target"]   # (stays until dismissed)
    repo.close()


def test_stop_and_failed_start_clean_up(env):
    share, calls = env
    vs = FakeVS(os.urandom(4096))
    vs.power_on = lambda vid: None
    _cfg(cbt=False)
    vmware.run_backup(vs)
    repo = vmware.open_repo()
    ver, _ = repo.backups()["u-web"][-1]
    s = instant.new_session({"uuid": "u-web", "version": ver, "name": "a", "host": "h"})
    instant.start({"id": s["id"], "uuid": "u-web", "version": ver, "name": "a", "host": "h"}, vs=vs, repo=repo, log=lambda x: None)
    instant.stop(s["id"], vs=vs, repo=repo, log=lambda x: None)
    assert ("remove", "vm-2") in calls and instant.sessions() == [] and not (share.parent / ".cynthology-work/vmware/instant" / s["id"]).exists()
    # a host that can't mount: everything is released again, the failure is kept for the page
    instant.add_nfs_datastore = lambda *a: (_ for _ in ()).throw(RuntimeError("the host couldn't mount the NAS over NFS"))
    s2 = instant.new_session({"uuid": "u-web", "version": ver, "name": "b", "host": "h"})
    st = instant.start({"id": s2["id"], "uuid": "u-web", "version": ver, "name": "b", "host": "h"}, vs=vs, repo=repo, log=lambda x: None)
    assert st["state"] == "failed" and "NFS" in st["error"]
    assert not (share.parent / ".cynthology-work/vmware/instant" / s2["id"]).exists() and "rw" not in open(instant.EXPORTS).read()
    repo.close()


def test_exports_rendering():
    out = instant.render_exports([{"path": '/v/x"y', "host_ip": "192.0.2.1", "fsid": "f1"}, {"path": "", "host_ip": "x", "fsid": "f"}])
    assert out.count("\n") == 2 and '"/v/xy" 192.0.2.1(' in out


def test_stop_when_vcenter_already_removed_everything(env, monkeypatch):
    """The VM and the datastore are already gone in vCenter: Stop still clears the entry (it used to fail and stay)."""
    share, calls = env
    vs = FakeVS(os.urandom(4096))
    vs.power_on = lambda vid: None
    _cfg(cbt=False)
    vmware.run_backup(vs)
    repo = vmware.open_repo()
    ver, _ = repo.backups()["u-web"][-1]
    s = instant.new_session({"uuid": "u-web", "version": ver, "name": "a", "host": "h"})
    instant.start({"id": s["id"], "uuid": "u-web", "version": ver, "name": "a", "host": "h"}, vs=vs, repo=repo, log=lambda x: None)

    def gone(*a):
        raise RuntimeError("vmodl.fault.ManagedObjectNotFound")
    monkeypatch.setattr(instant, "power_off_and_unregister", gone)
    monkeypatch.setattr(instant, "remove_datastore", gone)
    monkeypatch.setattr(instant, "_datastore_exists", lambda vs, ds: False)
    instant.stop(s["id"], vs=vs, repo=repo, log=lambda x: None)
    assert instant.sessions() == [] and not (share.parent / ".cynthology-work/vmware/instant" / s["id"]).exists()
    # still there, but the host won't let go: the entry stays, with the reason
    s = instant.new_session({"uuid": "u-web", "version": ver, "name": "b", "host": "h"})
    instant.start({"id": s["id"], "uuid": "u-web", "version": ver, "name": "b", "host": "h"}, vs=vs, repo=repo, log=lambda x: None)
    monkeypatch.setattr(instant, "_datastore_exists", lambda vs, ds: True)
    with pytest.raises(RuntimeError, match="couldn't release"):
        instant.stop(s["id"], vs=vs, repo=repo, log=lambda x: None)
    assert len(instant.sessions()) == 1
    repo.close()


def test_second_move_click_is_refused(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(vmware.router)
    app.dependency_overrides[vmware.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    s = instant.new_session({"uuid": "u-web", "version": "20260101-000000", "name": "a", "host": "h"})
    instant._update(s["id"], state="running", vm_id="vm-9")
    assert c.post(f"/api/vmware/instant/{s['id']}/move", json={"datastore": "ds1"}).status_code == 200
    assert instant.sessions()[0]["state"] == "moving"                                  # (marked right away - the card hides Move)
    r = c.post(f"/api/vmware/instant/{s['id']}/move", json={"datastore": "ds1"})
    assert r.status_code == 409 and "already" in r.json()["detail"]
