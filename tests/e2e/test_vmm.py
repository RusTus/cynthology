"""Virtual Machine Manager on the e2e VM (after test_e2e.py made a pool): install it from the app, create a
small VM, see its screen through the console WebSocket (a VNC server answers: "RFB 003.008"), snapshot,
edit while off, delete.
"""
import asyncio
import os
import shlex
import ssl
import subprocess
import time

import httpx
import pytest

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
USER = os.environ.get("CYN_E2E_USER", "nasadmin")
PASS = os.environ.get("CYN_E2E_PASS", "")
VM = "e2e-vm"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def wait(cond, timeout=1200, step=10, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = cond()
        except httpx.HTTPError:
            v = None
        if v:
            return v
        time.sleep(step)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture(scope="module")
def api():
    c = httpx.Client(base_url=URL, verify=False, timeout=600)     # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


def vm(api) -> dict:
    return next(v for v in api.get("/api/vms").json()["vms"] if v["name"] == VM)


def status(api) -> dict:
    r = api.get("/api/vms")
    return r.json() if r.status_code == 200 else {}


def test_install(api):
    if not status(api).get("installed"):
        assert api.post("/api/vms/install").status_code == 200
        wait(lambda: (lambda s: s.get("installed") and not s.get("installing"))(status(api)), what="install")
    assert api.get("/api/vms").json()["installed"], ssh("sudo tail -20 /var/lib/cairnstone/vmm-install.log")
    assert "active" in ssh("systemctl is-active libvirtd")


def test_create_and_console(api):
    loc = api.get("/api/vms").json()["locations"][0]["mount"]
    r = api.post("/api/vms", json={"name": VM, "os": "other", "cpus": 1, "memory_mb": 256, "disk_gb": 1, "uefi": False,
                                   "network": "nat", "location": loc, "start": True})
    assert r.status_code == 200, r.text
    assert wait(lambda: vm(api)["state"] == "running", timeout=120, step=3, what="VM running")
    # only the VM process may read its disk
    assert "-rw-------" in ssh(f"sudo ls -l {loc}/@vms/{VM}/disk0.qcow2")
    t = api.post(f"/api/vms/{VM}/console").json()

    async def banner() -> bytes:
        import websockets
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE        # (the VM's own self-signed certificate)
        ws_url = URL.replace("https://", "wss://") + f"/api/vms/console?ticket={t['ticket']}"
        async with websockets.connect(ws_url, ssl=ctx, subprotocols=["binary"]) as ws:
            return await asyncio.wait_for(ws.recv(), 20)
    assert asyncio.run(banner()).startswith(b"RFB 003.")
    # a ticket works once
    with pytest.raises(Exception):
        asyncio.run(banner())


def test_snapshot_and_edit(api):
    r = api.post(f"/api/vms/{VM}/snapshots", json={"note": "e2e"})
    assert r.status_code == 200, r.text
    assert api.get(f"/api/vms/{VM}/snapshots").json()[0]["note"] == "e2e"
    assert api.post(f"/api/vms/{VM}/stop").status_code == 200
    wait(lambda: vm(api)["state"] == "shut off", timeout=60, step=2, what="VM off")
    assert api.put(f"/api/vms/{VM}", json={"cpus": 2, "memory_mb": 512, "grow_disk_gb": 2}).status_code == 200
    v = vm(api)
    assert v["cpus"] == 2 and v["memory_mb"] == 512 and v["disks"][0]["size"] == 2 << 30
    sid = api.get(f"/api/vms/{VM}/snapshots").json()[0]["id"]
    assert api.post(f"/api/vms/{VM}/snapshots/{sid}/revert").status_code == 200
    assert vm(api)["disks"][0]["size"] == 1 << 30                  # (the disk as it was at the snapshot)


def job(api, key: str) -> dict:
    return wait(lambda: (lambda j: j if j and j["state"] != "running" else None)(api.get("/api/vms/jobs").json().get(key)),
                timeout=300, step=2, what=key)


def test_clone_export_import(api):
    """Clone (off and while running), export to a shared folder and import it back: each copy is a VM of its
    own (new UUID and MAC); the temporary snapshot of a running VM doesn't stay behind."""
    loc = vm(api)["location"]
    r = api.post(f"/api/vms/{VM}/clone", json={"new_name": f"{VM}-c"})
    assert r.status_code == 200, r.text
    assert job(api, r.json()["job"])["state"] == "done"
    x1, x2 = ssh(f"sudo virsh -c qemu:///system dumpxml {VM}"), ssh(f"sudo virsh -c qemu:///system dumpxml {VM}-c")
    uuid = lambda x: x.split("<uuid>")[1].split("<")[0]
    assert uuid(x1) != uuid(x2) and f"{loc}/@vms/{VM}-c/disk0.qcow2" in x2 and f"@vms/{VM}/" not in x2
    assert api.post(f"/api/vms/{VM}/start").status_code == 200
    wait(lambda: vm(api)["state"] == "running", timeout=120, step=3, what="VM running")
    before = len(api.get(f"/api/vms/{VM}/snapshots").json())
    r = api.post(f"/api/vms/{VM}/clone", json={"new_name": f"{VM}-r"})
    assert r.status_code == 200, r.text
    assert job(api, r.json()["job"])["state"] == "done"
    assert len(api.get(f"/api/vms/{VM}/snapshots").json()) == before         # (the temporary snapshot is gone)
    r = api.post(f"/api/vms/{VM}/export", json={"share": "e2e"})
    assert r.status_code == 200, r.text
    j = job(api, r.json()["job"])
    assert j["state"] == "done", j
    ex = [e for e in api.get("/api/vms/exports").json() if e["share"] == "e2e"]
    assert ex and ex[0]["folder"] == j["detail"]
    share = ssh("ls -d /volume*/e2e").split()[0]
    assert "disk0.qcow2" in ssh(f"ls '{share}/VM exports/{j['detail']}'")
    r = api.post("/api/vms/import-vm", json={"share": "e2e", "folder": j["detail"], "name": f"{VM}-i", "location": loc})
    assert r.status_code == 200, r.text
    assert job(api, r.json()["job"])["state"] == "done"
    assert f"{loc}/@vms/{VM}-i/disk0.qcow2" in ssh(f"sudo virsh -c qemu:///system dumpxml {VM}-i")
    assert api.post(f"/api/vms/{VM}/stop").status_code == 200
    wait(lambda: vm(api)["state"] == "shut off", timeout=60, step=2, what="VM off")
    for n in (f"{VM}-c", f"{VM}-r", f"{VM}-i"):
        assert api.delete(f"/api/vms/{n}").status_code == 200
    ssh(f"sudo rm -rf '{share}/VM exports'")
    events = [e["event"] for e in api.get("/api/vms/log").json()]
    assert any(e.startswith("cloned from") for e in events) and any(e.startswith("exported to") for e in events)


def test_protection_and_settings(api):
    assert api.put(f"/api/vms/{VM}/protection", json={"schedule": "daily", "keep": 2}).status_code == 200
    ssh("sudo systemctl start cairnstone-snapshots.service", timeout=300)
    p = next(v for v in api.get("/api/vms/protection").json() if v["name"] == VM)
    assert p["schedule"] == "daily" and p["scheduled"] == 1, p
    assert api.put(f"/api/vms/{VM}/protection", json={"schedule": "off"}).status_code == 200
    r = api.post("/api/vms/settings", json={"on_shutdown": "shutdown", "timeout": 120})
    assert r.status_code == 200 and r.json()["managed"], r.text
    assert "ON_SHUTDOWN=shutdown" in ssh("sudo cat /etc/default/libvirt-guests")


def test_delete(api):
    loc = vm(api)["location"]
    assert api.delete(f"/api/vms/{VM}").status_code == 200
    assert VM not in [v["name"] for v in api.get("/api/vms").json()["vms"]]
    assert "No such file" in ssh(f"sudo ls {loc}/@vms/{VM}")


def test_import_disk_image(api):
    """An image from a shared folder is converted (by an unprivileged qemu-img); one that refers to another
    file on the NAS (a backing file: /etc/shadow) is refused."""
    loc = api.get("/api/vms").json()["locations"][0]["mount"]
    share = ssh("ls -d /volume*/e2e").split()[0]
    ssh(f"sudo qemu-img create -q -f vmdk {share}/small.vmdk 64M && sudo qemu-img create -q -f qcow2 -b /etc/shadow -F raw {share}/evil.qcow2 && "
        f"sudo chown nasadmin {share}/small.vmdk {share}/evil.qcow2")
    r = api.post("/api/vms", json={"name": "e2e-evil", "os": "other", "cpus": 1, "memory_mb": 128, "uefi": False, "network": "none",
                                   "location": loc, "import_image": "/e2e/evil.qcow2", "start": False})
    assert r.status_code == 400 and "another file" in r.text, r.text
    r = api.post("/api/vms", json={"name": "e2e-imp", "os": "other", "cpus": 1, "memory_mb": 128, "uefi": False, "network": "none",
                                   "location": loc, "import_image": "/e2e/small.vmdk", "disk_gb": 1, "start": False})
    assert r.status_code == 200, r.text
    out = ssh(f"sudo qemu-img info {loc}/@vms/e2e-imp/disk0.qcow2; sudo ls -la {loc}/@vms/e2e-imp/")
    assert "file format: qcow2" in out and "virtual size: 1 GiB" in out and ".import-" not in out, out
    assert api.delete("/api/vms/e2e-imp", params={"delete_disks": True}).status_code == 200
    ssh(f"sudo rm -f {share}/small.vmdk {share}/evil.qcow2")
