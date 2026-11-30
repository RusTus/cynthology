"""VMware Backup. The parts that need no vSphere always run; the full backup/restore runs against VMware's own
simulator (vcsim, from github.com/vmware/govmomi) when CYN_VCSIM names it and pyVmomi is importable."""
import os
import shutil
import socket
import subprocess
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import shares, vmware  # noqa: E402

VCSIM = os.environ.get("CYN_VCSIM", "")


@pytest.fixture
def share(tmp_path, monkeypatch):
    s = tmp_path / "vmbackups"
    s.mkdir()
    monkeypatch.setattr(shares, "load", lambda: [{"name": "vmbackups", "path": str(s), "read_users": [], "write_users": ["@administrators"]}])
    for k, v in {"DIR": tmp_path / "state", "CFG": tmp_path / "state/config.json", "STATUS": tmp_path / "state/status.json",
                 "LOG": tmp_path / "state/run.log"}.items():
        monkeypatch.setattr(vmware, k, str(v))
    os.makedirs(tmp_path / "state")
    return s


# ---------- no vSphere needed ----------

def test_vmx_rewrite_gives_the_copy_its_own_identity():
    vmx = '\n'.join(['displayName = "web01"', 'uuid.bios = "56 4d"', 'vc.uuid = "52 1a"', 'ethernet0.generatedAddress = "00:50:56:aa:bb:cc"',
                     'ethernet0.addressType = "vpx"', 'scsi0:0.fileName = "web01-000001.vmdk"', 'scsi0:1.fileName = "/vmfs/volumes/ds2/web01/web01_1.vmdk"',
                     'nvram = "web01.nvram"'])
    out = vmware.rewrite_vmx(vmx, "web01-restored", {"web01-000001.vmdk": "web01.vmdk", "web01_1.vmdk": "web01_1.vmdk"})
    assert 'displayName = "web01-restored"' in out
    assert "uuid.bios" not in out and "vc.uuid" not in out and "generatedAddress" not in out
    assert 'scsi0:0.fileName = "web01.vmdk"' in out                          # (the base disk, not the snapshot's)
    assert 'scsi0:1.fileName = "web01_1.vmdk"' in out                        # (from another datastore: now in the VM's folder)
    assert 'uuid.action = "create"' in out


def test_descriptor_rewrite():
    d = '# Disk DescriptorFile\nversion=1\ncreateType="vmfs"\n\n# Extent description\nRW 41943040 VMFS "web01-flat.vmdk"\n'
    assert 'RW 41943040 VMFS "web01_2-flat.vmdk"' in vmware.rewrite_descriptor(d, {"web01-flat.vmdk": "web01_2-flat.vmdk"})


def test_plan_restore_keeps_names_unique():
    m = {"vmx": "[ds1] a/a.vmx", "disks": [{"descriptor": "[ds1] a/disk.vmdk", "current": "[ds1] a/disk-000001.vmdk"},
                                           {"descriptor": "[ds2] b/disk.vmdk", "current": "[ds2] b/disk-000001.vmdk"}],
         "files": [{"kind": "config", "name": "a.vmx", "path": "[ds1] a/a.vmx"},
                   {"kind": "descriptor", "name": "disk.vmdk", "path": "[ds1] a/disk.vmdk", "disk": "Hard disk 1"},
                   {"kind": "extent", "name": "disk-flat.vmdk", "path": "[ds1] a/disk-flat.vmdk", "disk": "Hard disk 1"},
                   {"kind": "descriptor", "name": "disk.vmdk", "path": "[ds2] b/disk.vmdk", "disk": "Hard disk 2"},
                   {"kind": "extent", "name": "disk-flat.vmdk", "path": "[ds2] b/disk-flat.vmdk", "disk": "Hard disk 2"}]}
    p = vmware.plan_restore(m)
    assert sorted(p["names"].values()) == ["a.vmx", "disk-flat.vmdk", "disk-flat_2.vmdk", "disk.vmdk", "disk_2.vmdk"]


def test_repo_dedup_zeros_checksums_and_cleanup(share):
    repo = vmware.Repo(str(share), "VMware")
    a = os.urandom(vmware.CHUNK)
    h1, n1 = repo.put(a)
    h2, n2 = repo.put(a)
    hz, nz = repo.put(bytes(vmware.CHUNK))
    assert h1 == h2 and n1 == vmware.CHUNK and n2 == 0 and hz == f"0:{vmware.CHUNK}" and nz == 0
    assert repo.get(h1) == a and repo.get(hz) == bytes(vmware.CHUNK)
    repo.save_manifest("u1", "20261130-010000", {"uuid": "u1", "vm": "x", "time": 1, "files": [{"name": "f", "size": 1, "chunks": [h1]}]})
    lone, _ = repo.put(os.urandom(100))
    assert repo.gc()[0] == 1 and repo.has(h1) and not repo.has(lone)       # (only the unused piece goes)
    p = share / "VMware/chunks" / h1[:2] / h1
    p.write_bytes(b"tampered")
    with pytest.raises(vmware.VMError, match="damaged"):
        repo.get(h1)
    with pytest.raises(vmware.VMError):
        repo.get("../../etc/passwd")
    repo.close()


def test_pinned_context_only_trusts_that_certificate(tmp_path):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(tmp_path / "k"), "-out", str(tmp_path / "c"),
                    "-days", "2", "-subj", "/CN=esxi.local"], check=True, capture_output=True)
    pem = (tmp_path / "c").read_text()
    ctx = vmware.ssl_context(pem)
    assert ctx.verify_mode.name == "CERT_REQUIRED"                           # (never switched off)
    assert vmware.fingerprint(pem).count(":") == 31
    assert vmware.ssl_context("").check_hostname is True


def test_settings_api(share):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(vmware.router)
    app.dependency_overrides[vmware.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    assert c.put("/api/vmware/settings", json={"share": "nope"}).status_code == 400
    assert c.put("/api/vmware/settings", json={"share": "vmbackups", "vms": ["vm-1; rm"]}).status_code == 400
    r = c.put("/api/vmware/settings", json={"share": "vmbackups", "folder": "../x", "vms": ["vm-1"], "hour": 3, "keep": 5})
    assert r.status_code == 200 and r.json()["config"]["folder"] == "x" and r.json()["config"]["vms"] == ["vm-1"]
    assert "password" not in r.json()["config"]
    assert c.post("/api/vmware/probe", json={"host": "evil/../x"}).status_code == 400
    assert c.post("/api/vmware/restore", json={"uuid": "u", "version": "20261130-010000", "name": "a/b", "datastore": "ds"}).status_code == 400


# ---------- against VMware's simulator ----------

needs_vcsim = pytest.mark.skipif(not (VCSIM and shutil.which(VCSIM) or os.path.exists(VCSIM)), reason="set CYN_VCSIM to vcsim's path")


@pytest.fixture
def sim(tmp_path):
    pytest.importorskip("pyVmomi")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([VCSIM, "-l", f"127.0.0.1:{port}", "-dc", "1", "-cluster", "0", "-host", "1", "-vm", "2", "-ds", "1"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield port
    p.terminate()
    p.wait()


def _fill(vs, vm_id, disk: bytes):
    """Give the simulator's VM real files (it starts with empty ones)."""
    vs.snapshot_names(vm_id)
    lay = vs.layout(vm_id)
    _, dcp = vs.vm_datacenter(vm_id)
    d = lay["disks"][0]
    vmx = f'displayName = "x"\nuuid.bios = "56 4d 11"\nethernet0.generatedAddress = "00:50:56:01:02:03"\nscsi0:0.fileName = "disk1.vmdk"\n'.encode()
    desc = f'# Disk DescriptorFile\nversion=1\ncreateType="vmfs"\n\nRW {len(disk) // 512} VMFS "disk1-flat.vmdk"\n'.encode()
    for path, data in ((lay["vmx"], vmx), (d["descriptor"], desc), (d["extents"][0], disk)):
        vs.upload(path, dcp, len(data), [data])
    return lay


@needs_vcsim
def test_backup_and_restore_against_vcsim(sim, share):
    p = vmware.probe("127.0.0.1", sim)
    assert not p["trusted"]                                                  # (self-signed: to be confirmed and pinned)
    vs = vmware.VSphere("127.0.0.1", "user", "pass", p["pem"], sim)
    other = vmware.probe("127.0.0.1", sim)
    assert other["fingerprint"] == p["fingerprint"]
    vms = vs.vms()
    assert len(vms) == 2
    disk = os.urandom(vmware.CHUNK) + bytes(3 * vmware.CHUNK) + os.urandom(1000)     # (data, a hole, a tail)
    for v in vms:
        _fill(vs, v["id"], disk)
    vmware._save_config({**vmware.config(), "host": "127.0.0.1", "port": sim, "user": "user", "password": "pass", "cert": p["pem"],
                         "share": "vmbackups", "vms": [v["id"] for v in vms], "keep": 2})
    st = vmware.run_backup(vs)
    assert st["state"] == "ok", (st, open(vmware.LOG).read())
    # both VMs have the same disk: stored once; the hole not at all
    assert st["summary"]["read"] > 2 * len(disk) and st["summary"]["stored"] < len(disk) + 4096
    assert all(vs.snapshot_names(v["id"]) == [] for v in vms)                # (snapshots removed)
    st2 = vmware.run_backup(vs)
    assert st2["summary"]["stored"] == 0                                     # (nothing new)
    vmware.run_backup(vs)
    repo = vmware.open_repo()
    bk = repo.backups()
    assert len(bk) == 2 and all(len(v) == 2 for v in bk.values())           # (keep 2)
    uuid, vers = next(iter(bk.items()))
    ver, m = vers[-1]
    assert {f["kind"] for f in m["files"]} >= {"config", "descriptor", "extent"}
    # restore as a new VM, then read its disk back from the datastore. (The simulator can only register VMs it
    # unregistered itself - it doesn't read new .vmx files like ESXi: registering is checked separately below.)
    registered = []
    real_register = vs.register
    vs.register = lambda path, name, dc, host: registered.append((path, name)) or "vm-new"
    vmware.run_restore({"uuid": uuid, "version": ver, "name": "restored-01", "datastore": "LocalDS_0", "power_on": False}, vs)
    assert vmware.read_status()["restore_state"] == "ok", open(vmware.LOG + ".restore").read()
    assert registered == [(f"[LocalDS_0] restored-01/{m['vmx'].rsplit('/', 1)[-1]}", "restored-01")]
    _, dcp = vs.datastore_datacenter("LocalDS_0")
    got = bytearray()
    vs.download("[LocalDS_0] restored-01/disk1-flat.vmdk", dcp, got.extend)
    assert bytes(got) == disk
    vmx = bytearray()
    vs.download("[LocalDS_0] restored-01/DC0_H0_VM0.vmx" if m["vm"].endswith("VM0") else "[LocalDS_0] restored-01/DC0_H0_VM1.vmx", dcp, vmx.extend)
    assert b'displayName = "restored-01"' in vmx and b"uuid.bios" not in vmx and b"generatedAddress" not in vmx
    # restoring over an existing folder is refused
    vmware.run_restore({"uuid": uuid, "version": ver, "name": "restored-01", "datastore": "LocalDS_0"}, vs)
    assert vmware.read_status()["restore_state"] == "failed"
    # the registering call itself: take a VM out of the inventory and put it back
    vm0 = vms[0]
    vmx0 = vs.layout(vm0["id"])["vmx"]
    vs._wait(vs._vm(vm0["id"]).PowerOffVM_Task(), "power off")
    vs._vm(vm0["id"]).UnregisterVM()
    dc, _ = vs.datastore_datacenter("LocalDS_0")
    back = real_register(vmx0, vm0["name"], dc, None)
    assert any(v["id"] == back and v["name"] == vm0["name"] for v in vs.vms())
    repo.close()
    vs.close()


@needs_vcsim
def test_a_different_certificate_is_refused(sim, tmp_path):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(tmp_path / "k"), "-out", str(tmp_path / "c"),
                    "-days", "2", "-subj", "/CN=someone-else"], check=True, capture_output=True)
    with pytest.raises(vmware.VMError, match="certificate"):
        vmware.VSphere("127.0.0.1", "user", "pass", (tmp_path / "c").read_text(), sim)
