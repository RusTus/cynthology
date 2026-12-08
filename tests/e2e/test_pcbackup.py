"""Active Backup for PCs, on the e2e VM (after test_e2e.py made the "E2E" pool), with the VM itself as the
computer: turn on the Backup Vault, add a Linux computer, run its setup script (restic from GitHub via the
NAS, checked by hash; HTTPS with the NAS certificate), its first backup arrives; browse, restore a file
into a shared folder; the computer can't delete its own backups (append-only); remove it.
"""
import os
import shlex
import subprocess
import time

import httpx
import pytest

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
USER = os.environ.get("CYN_E2E_USER", "nasadmin")
PASS = os.environ.get("CYN_E2E_PASS", "")
PC = "e2e-pc"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 600, stdin: str | None = None) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout, input=stdin)
    return r.stdout + r.stderr


def wait(cond, timeout=600, step=10, what="condition"):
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


def device(api) -> dict:
    return next(d for d in api.get("/api/pcbackup").json()["devices"] if d["name"] == PC)


def test_vault_and_device(api):
    if not api.get("/api/pcbackup").json()["vault"]["ready"]:
        pool = next(p for p in api.get("/api/storage/pools").json() if p["label"] == "E2E")
        r = api.put("/api/vault", json={"enabled": True, "port": 6281, "pool_id": pool["id"], "append_only": True})
        assert r.status_code == 200, r.text
    r = api.post("/api/pcbackup/devices", json={"name": PC, "os": "linux", "paths": ["/home/nasadmin/pcdata"], "time": "03:00"})
    assert r.status_code == 200, r.text
    assert device(api)["state"] == "waiting"


def test_setup_script_and_first_backup(api):
    ssh("mkdir -p ~/pcdata && echo 'the only copy of my thesis' > ~/pcdata/thesis.txt")
    ip = ssh("hostname -I | awk '{print $1}'").strip()
    r = api.get(f"/api/pcbackup/devices/{PC}/script", params={"host": ip})
    assert r.status_code == 200, r.text
    assert "BEGIN CERTIFICATE" in r.text and "--cacert" in r.text
    out = ssh("cat > /tmp/setup.sh && sudo sh /tmp/setup.sh && rm /tmp/setup.sh", stdin=r.text)
    assert "Set up" in out, out[-2000:]
    wait(lambda: device(api)["versions"] >= 1, what="first backup", step=15)
    assert device(api)["state"] == "ok"


def test_browse_and_restore(api):
    ver = api.get(f"/api/pcbackup/devices/{PC}/versions").json()[0]["id"]
    items = api.get(f"/api/pcbackup/devices/{PC}/versions/{ver}/ls", params={"path": "/home/nasadmin/pcdata"}).json()
    assert [i["name"] for i in items] == ["thesis.txt"]
    r = api.post(f"/api/pcbackup/devices/{PC}/restore", json={"version": ver, "paths": ["/home/nasadmin/pcdata/thesis.txt"], "dest": "e2e"})
    assert r.status_code == 200, r.text
    assert "the only copy of my thesis" in ssh(f"sudo cat '{r.json()['folder']}/home/nasadmin/pcdata/thesis.txt'")


def test_computer_cannot_delete_its_backups(api):
    snap = api.get(f"/api/pcbackup/devices/{PC}/versions").json()[0]["id"]
    ssh("sudo sh -c 'D=/opt/cairnstone-backup; export RESTIC_REPOSITORY_FILE=$D/repository.txt RESTIC_PASSWORD_FILE=$D/password.txt; "
        f"$D/restic --cacert $D/nas.pem forget {snap} --prune'")
    assert snap in [v["id"] for v in api.get(f"/api/pcbackup/devices/{PC}/versions").json()], "append-only didn't hold"


def test_remove(api):
    assert api.delete(f"/api/pcbackup/devices/{PC}", params={"delete_backups": True}).status_code == 200
    assert PC not in [d["name"] for d in api.get("/api/pcbackup").json()["devices"]]
    ssh("sudo systemctl disable --now cairnstone-backup.timer")
