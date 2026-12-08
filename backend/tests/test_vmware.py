"""VMware Backup. The parts that need no vSphere always run; the full backup/restore runs against VMware's own
simulator (vcsim, from github.com/vmware/govmomi) when CYN_VCSIM names it and pyVmomi is importable."""
import os
import shutil
import socket
import subprocess
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import shares, vmware  # noqa: E402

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
    m = {"version": 2, "vmx": "[ds1] a/a.vmx",
         "disks": [{"label": "Hard disk 1", "chain": [{"descriptor": "[ds1] a/disk.vmdk", "extents": ["[ds1] a/disk-flat.vmdk"]}], "current": "[ds1] a/disk-000001.vmdk"},
                   {"label": "Hard disk 2", "chain": [{"descriptor": "[ds2] b/disk.vmdk", "extents": ["[ds2] b/disk-flat.vmdk"]},
                                                      {"descriptor": "[ds2] b/disk-000001.vmdk", "extents": ["[ds2] b/disk-000001-sesparse.vmdk"]}],
                    "current": "[ds2] b/disk-000002.vmdk"}],
         "files": [{"kind": "config", "name": "a.vmx", "path": "[ds1] a/a.vmx"},
                   {"kind": "descriptor", "name": "disk.vmdk", "path": "[ds1] a/disk.vmdk"},
                   {"kind": "extent", "name": "disk-flat.vmdk", "path": "[ds1] a/disk-flat.vmdk"},
                   {"kind": "descriptor", "name": "disk.vmdk", "path": "[ds2] b/disk.vmdk"},
                   {"kind": "extent", "name": "disk-flat.vmdk", "path": "[ds2] b/disk-flat.vmdk"},
                   {"kind": "descriptor", "name": "disk-000001.vmdk", "path": "[ds2] b/disk-000001.vmdk"},
                   {"kind": "extent", "name": "disk-000001-sesparse.vmdk", "path": "[ds2] b/disk-000001-sesparse.vmdk"}]}
    p = vmware.plan_restore(m)
    d1, d2 = p["disks"]
    assert d1["final"] == "disk.vmdk" and d1["links"][0]["extents"] == {"disk-flat.vmdk": "disk-flat.vmdk"} and not d1["chained"]
    assert d2["final"] == "disk_2.vmdk" and d2["chained"]                    # (its copy becomes disk_2-flat.vmdk: no clash)
    assert [link["name"] for link in d2["links"]] == ["cyntmp1-0-disk.vmdk", "cyntmp1-1-disk-000001.vmdk"]


def test_descriptor_parent_and_tracking_rewritten():
    d = 'parentCID=1234\nparentFileNameHint="/vmfs/volumes/5f2a/web01/web01.vmdk"\nRW 8 VMFSSPARSE "web01-000001-delta.vmdk"\nchangeTrackPath="web01-000001-ctk.vmdk"\n'
    out = vmware.rewrite_descriptor(d, {"web01-000001-delta.vmdk": "cyntmp0-1-web01-000001-delta.vmdk"}, "cyntmp0-0-web01.vmdk")
    assert 'parentFileNameHint="cyntmp0-0-web01.vmdk"' in out and '"cyntmp0-1-web01-000001-delta.vmdk"' in out and "changeTrackPath" not in out
    assert vmware._descriptor_info('ddb.adapterType = "lsilogic"\nddb.thinProvisioned = "1"\n') == (True, "lsiLogic")


class FakeVS:
    """vSphere in memory: one VM, its datastore files, snapshots, changed block tracking, disk copies."""

    def __init__(self, disk: bytes, chain: int = 1, ranges: bool = True, thin: bool = True):
        self.files = {}
        self.cbt = False
        self.snaps = []
        self.ranges = ranges
        self.changes = []                 # (change id number, start, length)
        self.cid = 0
        self.registered = []
        self.copies = []
        self.read_bytes = 0
        self.chain = chain
        t = 'ddb.thinProvisioned = "1"\n' if thin else ""
        self.files["[ds1] web/web.vmx"] = b'displayName = "web"\nscsi0:0.fileName = "web-000009.vmdk"\n'
        self.files["[ds1] web/web.vmdk"] = f'RW {len(disk) // 512} VMFS "web-flat.vmdk"\nddb.adapterType = "lsilogic"\n{t}'.encode()
        self.files["[ds1] web/web-flat.vmdk"] = bytearray(disk)
        for i in range(1, chain):
            self.files[f"[ds1] web/web-00000{i}.vmdk"] = f'parentFileNameHint="web{"" if i == 1 else f"-00000{i - 1}"}.vmdk"\nRW 8 SESPARSE "web-00000{i}-sesparse.vmdk"\n'.encode()
            self.files[f"[ds1] web/web-00000{i}-sesparse.vmdk"] = bytes([i]) * 1000

    def write(self, off: int, data: bytes):
        self.files["[ds1] web/web-flat.vmdk"][off:off + len(data)] = data
        self.changes.append((self.cid, off, len(data)))

    # --- the interface Backup/restore use ---
    def vms(self):
        return [{"id": "vm-1", "name": "web", "uuid": "u-web", "power": "poweredOn", "tools": True, "snapshots": [], "cpu": 2, "memory_mb": 2048, "guest": "", "used": 0}]

    def our_snapshots(self, vid):
        return [s for s in self.snaps if s == f"ours-{vid}"]

    def snapshot_names(self, vid):
        return [vmware.SNAP_NAME for s in self.snaps if s == f"ours-{vid}"] + [f"own{i}" for i in range(1, self.chain)]

    def enable_cbt(self, vid):
        was, self.cbt = self.cbt, True
        return was

    def snapshot(self, vid, quiesce):
        self.snaps.append(f"ours-{vid}")
        self.cid += 1
        return f"ours-{vid}"

    def remove_snapshot(self, s):
        self.snaps.remove(s)

    def change_ids(self, snap):
        return {2000: f"52 aa/{self.cid}"} if self.cbt else {}

    def changed_areas(self, vid, snap, key, change_id, capacity):
        since = int(change_id.split("/")[1])
        return [(st, ln) for c, st, ln in self.changes if c >= since]

    def layout(self, vid):
        chain = [{"descriptor": "[ds1] web/web.vmdk", "extents": ["[ds1] web/web-flat.vmdk"]}]
        chain += [{"descriptor": f"[ds1] web/web-00000{i}.vmdk", "extents": [f"[ds1] web/web-00000{i}-sesparse.vmdk"]} for i in range(1, self.chain)]
        return {"vmx": "[ds1] web/web.vmx", "extra": [], "disks": [{"key": 2000, "label": "Hard disk 1", "capacity": len(self.files["[ds1] web/web-flat.vmdk"]),
                                                                       "chain": chain, "current": "[ds1] web/web-000009.vmdk"}]}

    def vm_datacenter(self, vid):
        return "dc", "DC"

    def datastore_datacenter(self, name):
        return "dc", "DC"

    def download(self, path, dcp, write):
        data = bytes(self.files[path])
        self.read_bytes += len(data)
        for i in range(0, len(data), 1 << 20):
            write(data[i:i + (1 << 20)])
        return len(data)

    def download_range(self, path, dcp, start, length):
        if not self.ranges:
            raise vmware.VMError("no-range")
        self.read_bytes += length
        return bytes(self.files[path][start:start + length])

    def mkdir(self, path, dc):
        if any(k.startswith(path + "/") for k in self.files):
            raise vmware.VMError("exists")

    def upload(self, path, dcp, size, blocks):
        data = b"".join(blocks)
        assert len(data) == size
        self.files[path] = bytearray(data)

    def copy_disk(self, src, dst, dc, thin, adapter):
        self.copies.append((src.rsplit("/", 1)[1], dst.rsplit("/", 1)[1], thin))
        self.files[dst] = b"copied"
        self.files[dst[:-5] + "-flat.vmdk"] = b"copied-flat"

    def delete_disk(self, name, dc):
        for k in (name, name[:-5] + "-flat.vmdk", name[:-5] + "-sesparse.vmdk"):
            self.files.pop(k, None)

    def move_disk(self, src, dst, dc):
        self.files[dst] = self.files.pop(src)
        self.files[dst[:-5] + "-flat.vmdk"] = self.files.pop(src[:-5] + "-flat.vmdk")

    def register(self, path, name, dc, host):
        self.registered.append((path, name))
        return "vm-2"


def _cfg(**kw):
    vmware._save_config({**vmware.config(), "host": "vc", "user": "u", "password": "p", "share": "vmbackups", "vms": ["vm-1"], "keep": 10, **kw})


def test_changed_block_incrementals(share):
    C = vmware.CHUNK
    disk = os.urandom(C) + bytes(6 * C) + os.urandom(C // 2)
    vs = FakeVS(disk)
    _cfg()
    st = vmware.run_backup(vs)                                     # (tracking turned on now; everything read)
    assert st["state"] == "ok" and vs.read_bytes >= len(disk)
    vs.read_bytes = 0
    st = vmware.run_backup(vs)                                     # (nothing changed: nothing of the disk read)
    assert vs.read_bytes < 4096 and st["summary"]["stored"] == 0, (vs.read_bytes, open(vmware.LOG).read())
    vs.write(3 * C + 10, b"hello")                                 # (one block in the 4th piece)
    vs.write(len(disk) - 3, b"end")                                # (the short last piece)
    vs.read_bytes = 0
    st = vmware.run_backup(vs)
    assert vs.read_bytes < 2 * C + 4096                            # (two pieces read, not the disk)
    repo = vmware.open_repo()
    ver, m = repo.backups()["u-web"][-1]
    ext = next(f for f in m["files"] if f["kind"] == "extent")
    assert b"".join(repo.blocks(ext["chunks"])) == bytes(vs.files["[ds1] web/web-flat.vmdk"])     # (identical to the disk now)
    assert m["incremental"] and m["disks"][0]["incremental"]
    first = repo.backups()["u-web"][0][1]
    assert b"".join(repo.blocks(next(f for f in first["files"] if f["kind"] == "extent")["chunks"])) == disk     # (older versions unchanged)
    repo.close()


def test_host_without_ranged_reads_falls_back_to_full(share):
    disk = os.urandom(2 * vmware.CHUNK)
    vs = FakeVS(disk, ranges=False)
    _cfg()
    vmware.run_backup(vs)
    vmware.run_backup(vs)
    vs.write(5, b"x")
    vs.read_bytes = 0
    assert vmware.run_backup(vs)["state"] == "ok"
    assert vs.read_bytes >= len(disk) and "doesn't serve parts of files" in open(vmware.LOG).read()


def test_snapshot_chain_backed_up_and_merged_on_restore(share):
    disk = os.urandom(vmware.CHUNK + 100)
    vs = FakeVS(disk, chain=3)
    _cfg(cbt=False)
    assert vmware.run_backup(vs)["state"] == "ok", open(vmware.LOG).read()
    repo = vmware.open_repo()
    ver, m = repo.backups()["u-web"][-1]
    assert len(m["disks"][0]["chain"]) == 3 and m["snapshots"] == ["own1", "own2"]
    vmware.restore(vs, repo, m, "web-r", "ds1", None, False, log=lambda x: None)
    assert vs.copies == [("cyntmp0-2-web-000002.vmdk", "web.vmdk", True)]           # (the top of the chain merged, thin)
    assert not [k for k in vs.files if "cyntmp" in k]                                # (temporary files gone)
    vmx = bytes(vs.files["[ds1] web-r/web.vmx"])
    assert b'scsi0:0.fileName = "web.vmdk"' in vmx
    mid = bytes(vs.files.get("[ds1] web-r/cyntmp0-1-web-000001.vmdk", b""))
    assert mid == b""                                                                 # (deleted after merging)
    repo.close()


def test_thin_disk_made_thin_again_after_upload(share):
    disk = os.urandom(1000) + bytes(vmware.CHUNK)
    vs = FakeVS(disk)
    _cfg(cbt=False)
    vmware.run_backup(vs)
    repo = vmware.open_repo()
    ver, m = repo.backups()["u-web"][-1]
    vmware.restore(vs, repo, m, "web-r", "ds1", None, False, log=lambda x: None)
    assert vs.copies == [("web.vmdk", "web-cynthin.vmdk", True)]
    assert "[ds1] web-r/web.vmdk" in vs.files and "[ds1] web-r/web-cynthin.vmdk" not in vs.files
    assert vs.registered == [("[ds1] web-r/web.vmx", "web-r")]
    repo.close()


def test_restores_a_backup_made_by_1_10(share):
    repo = vmware.Repo(str(share), "VMware")
    pieces = {}
    for name, data in (("vmx", b'displayName = "old"\nscsi0:0.fileName = "old-000001.vmdk"\n'), ("desc", b'RW 8 VMFS "old-flat.vmdk"\n'), ("flat", b"D" * 4096)):
        pieces[name] = repo.put(data)[0]
    repo.save_manifest("u-old", "20261130-010000", {"version": 1, "vm": "old", "uuid": "u-old", "id": "vm-9", "time": 1, "vmx": "[ds1] old/old.vmx",
        "disks": [{"label": "Hard disk 1", "capacity": 4096, "descriptor": "[ds1] old/old.vmdk", "current": "[ds1] old/old-000001.vmdk"}],
        "files": [{"name": "old.vmx", "path": "[ds1] old/old.vmx", "size": 45, "chunks": [pieces["vmx"]], "kind": "config"},
                  {"name": "old.vmdk", "path": "[ds1] old/old.vmdk", "size": 26, "chunks": [pieces["desc"]], "kind": "descriptor", "disk": "Hard disk 1"},
                  {"name": "old-flat.vmdk", "path": "[ds1] old/old-flat.vmdk", "size": 4096, "chunks": [pieces["flat"]], "kind": "extent", "disk": "Hard disk 1"}]})
    vs = FakeVS(b"x" * 512)
    vmware.restore(vs, repo, repo.manifest("u-old", "20261130-010000"), "old-r", "ds1", None, False, log=lambda x: None)
    assert bytes(vs.files["[ds1] old-r/old-flat.vmdk"]) == b"D" * 4096
    assert b'fileName = "old.vmdk"' in bytes(vs.files["[ds1] old-r/old.vmx"])
    repo.close()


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


def test_settings_and_jobs_api(share):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(vmware.router)
    app.dependency_overrides[vmware.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    assert c.put("/api/vmware/settings", json={"share": "nope"}).status_code == 400
    r = c.put("/api/vmware/settings", json={"share": "vmbackups", "folder": "../x", "parallel": 3})
    assert r.status_code == 200 and r.json()["config"]["folder"] == "x" and r.json()["config"]["parallel"] == 3
    assert "password" not in r.json()["config"]
    assert c.put("/api/vmware/jobs/new", json={"name": "a", "vms": ["vm-1; rm"]}).status_code == 400
    assert c.put("/api/vmware/jobs/new", json={"name": "a", "vms": ["vm-1"], "keep_last": 0}).status_code == 400
    r = c.put("/api/vmware/jobs/new", json={"name": "Nightly", "vms": ["vm-1", "vm-2"], "names": {"vm-1": "web"}, "days": [0, 2, 4],
                                            "hour": 2, "keep_last": 3, "keep_weekly": 4})
    jobs = r.json()["config"]["jobs"]
    assert r.status_code == 200 and len(jobs) == 1 and jobs[0]["days"] == [0, 2, 4] and jobs[0]["keep_weekly"] == 4
    r = c.put("/api/vmware/jobs/new", json={"name": "Other", "vms": ["vm-1"], "names": {"vm-1": "web"}})
    assert r.status_code == 400 and "web is already in the job 'Nightly'" in r.text      # (a VM is in one job)
    jid = jobs[0]["id"]
    assert c.put(f"/api/vmware/jobs/{jid}", json={**jobs[0], "name": "Nightly 2"}).json()["config"]["jobs"][0]["name"] == "Nightly 2"
    assert c.delete(f"/api/vmware/jobs/{jid}").json()["config"]["jobs"] == []
    assert c.post("/api/vmware/probe", json={"host": "evil/../x"}).status_code == 400
    assert c.post("/api/vmware/restore", json={"uuid": "u", "version": "20261130-010000", "name": "a/b", "datastore": "ds"}).status_code == 400


def test_old_settings_become_the_default_job(share):
    vmware._save_config({"host": "vc", "share": "vmbackups", "vms": ["vm-1"], "names": {"vm-1": "web"}, "enabled": True, "hour": 3, "keep": 5,
                         "quiesce": False, "cbt": False})
    j = vmware.config()["jobs"]
    assert len(j) == 1 and j[0]["name"] == "Default" and j[0]["vms"] == ["vm-1"] and j[0]["hour"] == 3 and j[0]["keep_last"] == 5
    assert j[0]["days"] == list(range(7)) and not j[0]["cbt"] and not j[0]["quiesce"]


def test_keep_rules():
    import datetime as dt
    day = 86400
    start = dt.datetime(2026, 1, 5, 2).timestamp()                   # (a Monday)
    times = [int(start + i * day) for i in range(120)]                  # (one backup a day for 120 days)
    keep = vmware.retain(times, {"keep_last": 3})
    assert keep == {117, 118, 119}
    keep = vmware.retain(times, {"keep_last": 2, "keep_daily": 7})
    assert keep == set(range(113, 120))
    keep = vmware.retain(times, {"keep_last": 1, "keep_weekly": 4, "keep_monthly": 3})
    assert len(keep) <= 1 + 4 + 3 and 119 in keep
    weeks = {dt.datetime.fromtimestamp(times[i]).isocalendar()[:2] for i in keep}
    months = {(dt.datetime.fromtimestamp(times[i]).year, dt.datetime.fromtimestamp(times[i]).month) for i in keep}
    assert len(weeks) >= 4 and len(months) == 3
    assert vmware.retain([], {"keep_last": 3}) == set()


def test_schedule_per_job(share, monkeypatch):
    import time as _t
    vmware._save_config({"host": "vc", "password": "p", "share": "vmbackups", "jobs": [
        {"id": "a", "name": "A", "vms": ["vm-1"], "days": [0], "hour": 1},
        {"id": "b", "name": "B", "vms": ["vm-2"], "days": [0, 1, 2, 3, 4, 5, 6], "hour": 5, "minute": 30}]})
    mon_0130 = _t.mktime((2026, 12, 7, 1, 30, 0, 0, 0, -1))           # (Monday)
    assert vmware.due(mon_0130) == "a"
    vmware._job_status("a", started=int(mon_0130))
    assert vmware.due(mon_0130 + 60) is None                             # (ran already)
    assert vmware.due(mon_0130 + 4 * 3600 + 5) == "b"                     # (05:30)
    tue_0130 = mon_0130 + 86400
    assert vmware.due(tue_0130) is None                                  # (A: Mondays only)


def test_parallel_job_backs_up_every_vm(share):
    vs = FakeVS(os.urandom(vmware.CHUNK + 10))
    two = dict(vs.vms()[0], id="vm-2", name="web2", uuid="u-web2")
    vs.vms = lambda: [FakeVS.vms(vs)[0], two]
    vmware._save_config({**vmware.config(), "host": "vc", "user": "u", "password": "p", "share": "vmbackups", "parallel": 2,
                         "jobs": [{"id": "j1", "name": "Both", "vms": ["vm-1", "vm-2"], "keep_last": 2, "cbt": False}]})
    st = vmware.run_backup(vs, job_id="j1")
    assert st["state"] == "ok" and st["summary"]["ok"] == 2, open(vmware.LOG).read()
    assert vmware.read_status()["jobs"]["j1"]["state"] == "ok"
    assert set(vmware.open_repo().backups()) == {"u-web", "u-web2"}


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
    d = lay["disks"][0]["chain"][0]
    vmx = f'displayName = "x"\nuuid.bios = "56 4d 11"\nethernet0.generatedAddress = "00:50:56:01:02:03"\nscsi0:0.fileName = "disk1.vmdk"\n'.encode()
    desc = f'# Disk DescriptorFile\nversion=1\ncreateType="vmfs"\n\nRW {len(disk) // 512} VMFS "disk1-flat.vmdk"\nddb.thinProvisioned = "1"\n'.encode()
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


needs_qemu = pytest.mark.skipif(not shutil.which("qemu-img") or not shutil.which("qemu-io"), reason="qemu-img/qemu-io not installed")


def _qemu_chain(tmp, share):
    """A real two-level VMDK chain (flat base + a sparse delta on top), stored the way a backup stores it."""
    d = tmp / "src"
    d.mkdir()
    subprocess.run(["qemu-img", "create", "-q", "-f", "vmdk", "-o", "subformat=monolithicFlat", str(d / "web.vmdk"), "16M"], check=True)
    base = bytearray(os.urandom(4 << 20)) + bytearray(12 << 20)
    (d / "web-flat.vmdk").write_bytes(base)
    subprocess.run(["qemu-img", "create", "-q", "-f", "vmdk", "-o", "subformat=twoGbMaxExtentSparse", "-b", "web.vmdk", "-F", "vmdk",
                    str(d / "web-000001.vmdk")], check=True, cwd=d)
    subprocess.run(["qemu-io", "-c", "write -P 0x41 1M 64k", "-c", "write -P 0x42 10M 4k", str(d / "web-000001.vmdk")], check=True,
                   capture_output=True, cwd=d)
    expect = bytearray(base)
    expect[1 << 20:(1 << 20) + 65536] = b"\x41" * 65536
    expect[10 << 20:(10 << 20) + 4096] = b"\x42" * 4096
    repo = vmware.Repo(str(share), "VMware")
    files = []
    for name, kind in (("web.vmx", "config"), ("web.vmdk", "descriptor"), ("web-flat.vmdk", "extent"),
                       ("web-000001.vmdk", "descriptor"), ("web-000001-s001.vmdk", "extent")):
        data = (d / name).read_bytes() if name != "web.vmx" else b'displayName = "web"\nscsi0:0.fileName = "web-000002.vmdk"\n'
        chunks = [repo.put(data[i:i + vmware.CHUNK])[0] for i in range(0, len(data), vmware.CHUNK)]
        files.append({"name": name, "path": f"[ds1] web/{name}", "size": len(data), "chunks": chunks, "kind": kind, "disk": "Hard disk 1"})
    m = {"version": 2, "vm": "web", "uuid": "u-web", "id": "vm-1", "vmx": "[ds1] web/web.vmx", "files": files,
         "disks": [{"key": 2000, "label": "Hard disk 1", "capacity": 16 << 20, "current": "[ds1] web/web-000002.vmdk",
                    "chain": [{"descriptor": "[ds1] web/web.vmdk", "extents": ["[ds1] web/web-flat.vmdk"]},
                              {"descriptor": "[ds1] web/web-000001.vmdk", "extents": ["[ds1] web/web-000001-s001.vmdk"]}]}]}
    return repo, m, bytes(expect)


@needs_qemu
def test_snapshot_chain_merged_on_the_nas(share, tmp_path, monkeypatch):
    from cairnstone import vmbrowse
    repo, m, expect = _qemu_chain(tmp_path, share)
    img = vmbrowse.flatten(repo, m, m["disks"][0], "restore/t.img")
    assert open(img, "rb").read() == expect                                      # (the delta's writes on top of the base)
    assert not (share.parent / ".cynthology-work/vmware/restore/t.img.chain").exists()      # (the chain's copies are gone)
    assert img.startswith(str(share.parent / ".cynthology-work")) and oct(os.stat(share.parent / ".cynthology-work").st_mode & 0o777) == "0o700"
    os.remove(img)
    # a restore uploads it as one plain disk and makes it thin (not vCenter's merge, which kept SE-sparse "Flex-SE")
    vs = FakeVS(b"x" * 512)
    monkeypatch.setattr(vmware, "_flatten_here", lambda vs: True)
    vmware.restore(vs, repo, m, "web-r", "ds1", None, False, log=lambda x: None)
    assert bytes(vs.files["[ds1] web-r/web-flat.vmdk"]) == expect                         # (one plain disk, merged here)
    desc = bytes(vs.files["[ds1] web-r/web.vmdk"]).decode()
    assert desc.count("RW ") == 1 and 'VMFS "web-flat.vmdk"' in desc and "parentFileNameHint" not in desc
    assert vs.copies == []                                                                 # (not thin: nothing to convert)
    assert not [k for k in vs.files if k.startswith("[ds1] web-r/cyntmp")]
    assert b'fileName = "web.vmdk"' in bytes(vs.files["[ds1] web-r/web.vmx"])
    repo.close()


def test_flat_descriptor():
    d = 'version=1\nCID=1\nparentCID=99\ncreateType="seSparse"\nparentFileNameHint="x.vmdk"\nRW 8 SESPARSE "a-sesparse.vmdk"\nRW 8 SESPARSE "b"\nddb.adapterType = "lsilogic"\n'
    out = vmware.flat_descriptor(d, 1 << 20, "web-flat.vmdk")
    assert 'RW 2048 VMFS "web-flat.vmdk"' in out and out.count("RW ") == 1 and "parentFileNameHint" not in out
    assert "parentCID=ffffffff" in out and 'createType="vmfs"' in out and 'ddb.adapterType = "lsilogic"' in out


def _sesparse(capacity: int, grains: dict[int, bytes], zeroed=(), unmapped=(), reserved1=0x200) -> bytes:
    """A SE-sparse delta as ESXi 8 writes it (header field reserved1 set): grains {virtual grain number: 4 KiB data}."""
    import struct
    G = 4096
    gd_entries = max(1, -(-capacity // (16 << 20)))
    tables = {}
    for g in list(grains) + list(zeroed) + list(unmapped):
        tables.setdefault(g // 4096, None)
    gd_off, gd_size = 2, max(1, -(-gd_entries * 8 // 512))
    gt_off = gd_off + gd_size
    gt_count = len(tables)
    grains_off = gt_off + gt_count * 64
    header = struct.pack("<26Q", 0xCAFEBABE, 0x0000000200000001, capacity // 512, 8, 64, 0, reserved1, 0, 0, 0,
                         1, 1, 0, 0, 0, 0, gd_off, gd_size, gt_off, gt_count * 64, 0, 0, 0, 0, grains_off, len(grains) * 8)
    header += bytes(512 - len(header))
    volatile = struct.pack("<4Q", 0xCAFECAFE, 0, 1, 0) + bytes(480)
    gd = [0] * gd_entries
    gts = {}
    for n, t in enumerate(sorted(tables)):
        gd[t] = 0x1000000000000000 | n
        gts[t] = [0] * 4096
    data = b""
    order = sorted(grains)
    order = order[1::2] + order[0::2]               # (physical order differs from virtual order)
    for idx, g in enumerate(order):
        enc = 0x3000000000000000 | ((idx & 0xFFF) << 48) | (idx >> 12)
        gts[g // 4096][g % 4096] = enc
        data += grains[g]
    for g in zeroed:
        gts[g // 4096][g % 4096] = 0x2000000000000000
    for g in unmapped:
        gts[g // 4096][g % 4096] = 0x1000000000000000
    out = header + volatile
    out += struct.pack(f"<{gd_entries}Q", *gd).ljust(gd_size * 512, b"\0")
    for t in sorted(gts):
        out += struct.pack("<4096Q", *gts[t])
    return out + data


def test_sesparse_chain_merged_here(share):
    from cairnstone import vmbrowse
    cap = 40 << 20                                   # (3 grain tables' worth)
    base = os.urandom(cap)
    d1 = {5: b"A" * 4096, 6: b"B" * 4096, 7: b"C" * 4096, 5000: b"D" * 4096}
    d2 = {6: b"E" * 4096, 9000: b"F" * 4096}
    expect = bytearray(base)
    for g, b in d1.items():
        expect[g * 4096:(g + 1) * 4096] = b
    for g in (100, 4200):
        expect[g * 4096:(g + 1) * 4096] = bytes(4096)                       # (zeroed / unmapped in the first delta)
    for g, b in d2.items():
        expect[g * 4096:(g + 1) * 4096] = b
    repo = vmware.Repo(str(share), "VMware")
    blobs = {"web.vmdk": f'createType="vmfs"\nRW {cap // 512} VMFS "web-flat.vmdk"\nddb.thinProvisioned = "1"\n'.encode(),
             "web-flat.vmdk": base,
             "web-000001.vmdk": f'createType="seSparse"\nparentFileNameHint="web.vmdk"\nRW {cap // 512} SESPARSE "web-000001-sesparse.vmdk"\n'.encode(),
             "web-000001-sesparse.vmdk": _sesparse(cap, d1, zeroed=[100], unmapped=[4200]),
             "web-000002.vmdk": f'createType="seSparse"\nparentFileNameHint="web-000001.vmdk"\nRW {cap // 512} SESPARSE "web-000002-sesparse.vmdk"\n'.encode(),
             "web-000002-sesparse.vmdk": _sesparse(cap, d2)}
    files = [{"name": n, "path": f"[ds1] web/{n}", "size": len(b), "kind": "extent" if "flat" in n or "sesparse" in n else "descriptor",
              "chunks": [repo.put(b[i:i + vmware.CHUNK])[0] for i in range(0, len(b), vmware.CHUNK)], "disk": "Hard disk 1"} for n, b in blobs.items()]
    m = {"files": files, "disks": [{"label": "Hard disk 1", "chain": [
        {"descriptor": "[ds1] web/web.vmdk", "extents": ["[ds1] web/web-flat.vmdk"]},
        {"descriptor": "[ds1] web/web-000001.vmdk", "extents": ["[ds1] web/web-000001-sesparse.vmdk"]},
        {"descriptor": "[ds1] web/web-000002.vmdk", "extents": ["[ds1] web/web-000002-sesparse.vmdk"]}]}]}
    notes = []
    img = vmbrowse.flatten(repo, m, m["disks"][0], "restore/s.img", notes.append)
    assert open(img, "rb").read() == bytes(expect)
    assert any("newer fields" in n for n in notes)
    assert not (share.parent / ".cynthology-work/vmware/restore/s.img.delta").exists()
    # a damaged delta is refused, and nothing is left behind
    bad = bytearray(blobs["web-000001-sesparse.vmdk"])
    bad[0] ^= 0xFF
    files[3]["chunks"] = [repo.put(bytes(bad[i:i + vmware.CHUNK]))[0] for i in range(0, len(bad), vmware.CHUNK)]
    with pytest.raises(RuntimeError, match="SE-sparse"):
        vmbrowse.flatten(repo, m, m["disks"][0], "restore/s2.img")
    assert not (share.parent / ".cynthology-work/vmware/restore/s2.img").exists()
    repo.close()


def test_hostile_descriptors_and_pieces_refused(share):
    from cairnstone import vmbrowse
    with pytest.raises(RuntimeError, match="isn't part of the backup"):
        vmbrowse.chain_descriptor('RW 8 FLAT "/dev/md0" 0\n', {"web-flat.vmdk": "0-web-flat.vmdk"}, None)
    with pytest.raises(RuntimeError, match="isn't part of the backup"):
        vmbrowse.chain_descriptor('RW 8 FLAT "../../etc/shadow" 0\n', {}, None)
    out = vmbrowse.chain_descriptor('CID=1\nparentCID=5\nparentFileNameHint="/etc/shadow"\nRW 8 VMFS "a-flat.vmdk"\n', {"a-flat.vmdk": "0-a"}, None)
    assert "/etc/shadow" not in out and "parentCID=ffffffff" in out          # (the base has no parent)
    repo = vmware.Repo(str(share), "VMware")
    big = share / "VMware/chunks" / ("ab" * 32)[:2]
    big.mkdir(parents=True, exist_ok=True)
    with open(big / ("ab" * 32), "wb") as f:
        f.truncate(vmware.CHUNK + 1)                                       # (planted: larger than any piece)
    with pytest.raises(vmware.VMError, match="isn't a piece"):
        repo.get("ab" * 32)
    with pytest.raises(vmware.VMError):
        repo.get("0:99999999999")
    with pytest.raises(RuntimeError, match="isn't a piece"):
        vmbrowse.assemble(repo, ["ab" * 32], vmware.CHUNK, "t/x.img")
    good, _ = repo.put(os.urandom(4096))
    (share / "VMware/chunks" / good[:2] / good).write_bytes(os.urandom(4096))   # (tampered)
    with pytest.raises(RuntimeError, match="checksum"):
        vmbrowse.assemble(repo, [good], 4096, "t/y.img", verify=True)
    assert not (share.parent / ".cynthology-work/vmware/t/y.img").exists()
    repo.close()


def test_sesparse_cannot_write_past_the_disk(tmp_path):
    from cairnstone import vmbrowse
    cap = 40 << 20                                        # (its last grain table covers 32-48 MiB: 40-48 is outside)
    delta = _sesparse(cap, {}, zeroed=[(45 << 20) // 4096])
    src, out = tmp_path / "d", tmp_path / "o"
    src.write_bytes(delta)
    out.write_bytes(bytes(cap))
    s, o = os.open(src, os.O_RDONLY), os.open(out, os.O_WRONLY)
    try:
        with pytest.raises(RuntimeError, match="beyond the disk"):
            vmbrowse.sesparse_apply(s, o, cap)
    finally:
        os.close(s)
        os.close(o)
    assert os.path.getsize(out) == cap


class ReplaceVS(FakeVS):
    """FakeVS plus the original VM's state and the calls a restore over it makes."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calls = []
        self.attached = []

    class _T:
        def __init__(self, outer, what):
            self.outer, self.what = outer, what

        def PowerOffVM_Task(self):
            self.outer.calls.append("off")

        def Rename_Task(self, newName):
            self.outer.calls.append(("rename", newName))

    def _vm(self, vid):
        return ReplaceVS._T(self, vid)

    def _props(self, obj, paths):
        return {"name": "web", "runtime.powerState": "poweredOn"}

    def _wait(self, task, what):
        return None

    def attach_disk(self, vm, path):
        self.attached.append((vm, path))


def test_restore_over_the_original_keeps_it_renamed(share):
    vs = ReplaceVS(os.urandom(4096))
    vs.files["[ds1] web/web.vmx"] = b'displayName = "web"\nuuid.bios = "56 4d aa"\nethernet0.generatedAddress = "00:50:56:01:02:03"\nscsi0:0.fileName = "web-000009.vmdk"\n'
    _cfg(cbt=False)
    vmware.run_backup(vs)
    ver, m = vmware.open_repo().backups()["u-web"][-1]
    st = vmware.run_restore({"uuid": "u-web", "version": ver, "name": "x", "datastore": "ds1", "mode": "replace"}, vs)
    assert st["restore_state"] == "ok", open(vmware.LOG + ".restore").read()
    assert vs.calls[0] == "off" and vs.calls[1][0] == "rename" and vs.calls[1][1].startswith("web-before-restore-")
    assert vs.registered[0][1] == "web"                                   # (the original's name)
    vmx = next(bytes(v) for k, v in vs.files.items() if k.endswith(".vmx") and "-restored-" in k)
    assert b'uuid.bios = "56 4d aa"' in vmx and b"00:50:56:01:02:03" in vmx and b'uuid.action = "keep"' in vmx   # (its identity)


def test_one_disk_restored_and_attached(share):
    vs = ReplaceVS(os.urandom(vmware.CHUNK + 10))
    _cfg(cbt=False)
    vmware.run_backup(vs)
    ver, m = vmware.open_repo().backups()["u-web"][-1]
    st = vmware.run_restore({"uuid": "u-web", "version": ver, "name": "x", "datastore": "ds1", "mode": "disk", "disk": "Hard disk 1",
                             "target": "vm-7"}, vs)
    assert st["restore_state"] == "ok", open(vmware.LOG + ".restore").read()
    (vm, path), = vs.attached
    assert vm == "vm-7" and path.startswith("[ds1] web-disk-") and path.endswith("/web.vmdk")
    assert not vs.registered                                              # (no new VM)


@needs_vcsim
def test_attach_disk_against_vcsim(sim):
    p = vmware.probe("127.0.0.1", sim)
    vs = vmware.VSphere("127.0.0.1", "user", "pass", p["pem"], sim)
    vm = vs.vms()[0]["id"]
    before = len(vs._props(vs._vm(vm), ["config.hardware.device"])["config.hardware.device"])
    dc, dcp = vs.datastore_datacenter("LocalDS_0")
    vs.mkdir("[LocalDS_0] extra", dc)
    desc = b'# Disk DescriptorFile\nversion=1\ncreateType="vmfs"\nRW 2048 VMFS "d-flat.vmdk"\n'
    vs.upload("[LocalDS_0] extra/d-flat.vmdk", dcp, 1 << 20, [bytes(1 << 20)])
    vs.upload("[LocalDS_0] extra/d.vmdk", dcp, len(desc), [desc])
    vs.attach_disk(vm, "[LocalDS_0] extra/d.vmdk")
    devs = vs._props(vs._vm(vm), ["config.hardware.device"])["config.hardware.device"]
    assert len(devs) == before + 1
    assert any(getattr(getattr(d, "backing", None), "fileName", "") == "[LocalDS_0] extra/d.vmdk" for d in devs)
    vs.close()


def test_boot_test_api_remembers_the_host(share, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from cairnstone import vmverify
    seen = []
    monkeypatch.setattr(vmverify, "run_checks", lambda what, job=None, **k: seen.append((what, job)) or {})
    app = FastAPI()
    app.include_router(vmware.router)
    app.dependency_overrides[vmware.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    assert c.post("/api/vmware/check", json={"what": "boot", "host": "host-1011"}).status_code == 200
    assert vmware.config()["boot_host"] == "host-1011" and seen == [("boot", None)]
    assert c.post("/api/vmware/check", json={"what": "boot", "host": "h; rm -rf /"}).status_code == 422
    assert c.post("/api/vmware/check", json={"what": "pieces"}).status_code == 200 and vmware.config()["boot_host"] == "host-1011"


def test_backup_during_a_restore_skips_that_vm_and_keeps_its_version(share, monkeypatch):
    vs = FakeVS(os.urandom(vmware.CHUNK + 10))
    vmware._save_config({**vmware.config(), "host": "vc", "user": "u", "password": "p", "share": "vmbackups",
                         "jobs": [{"id": "j1", "name": "One", "vms": ["vm-1"], "keep_last": 1, "cbt": False}]})
    clock = iter(range(1_800_000_000, 1_800_000_000 + 10_000, 60))
    monkeypatch.setattr(vmware.time, "time", lambda: next(clock))
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    (v1, _), = vmware.open_repo().backups()["u-web"]
    # a restore reads v1: the next backup's clean-up (keep 1) leaves it alone for now
    vmware._write_status(restore_busy={"uuid": "u-web", "version": v1, "vm_ids": []})
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    vers = [v for v, _ in vmware.open_repo().backups()["u-web"]]
    assert v1 in vers and len(vers) == 2 and "kept for now" in open(vmware.LOG).read()
    # the restore is over: the next clean-up removes it as usual
    vmware._write_status(restore_busy=None)
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    assert v1 not in [v for v, _ in vmware.open_repo().backups()["u-web"]]
    # a restore changes vm-1 itself (over the original / a disk to it): the backup skips it, says so
    vmware._write_status(restore_busy={"uuid": "u-web", "version": "x", "vm_ids": ["vm-1"]})
    st = vmware.run_backup(vs, job_id="j1")
    assert st["state"] != "ok" and "being restored" in " ".join(st.get("errors") or []) + open(vmware.LOG).read()
