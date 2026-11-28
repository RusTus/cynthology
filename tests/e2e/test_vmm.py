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
    assert api.get("/api/vms").json()["installed"], ssh("sudo tail -20 /var/lib/cynthology/vmm-install.log")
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
