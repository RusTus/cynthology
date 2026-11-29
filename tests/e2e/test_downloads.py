"""Download Station on the e2e VM (after test_e2e.py: pool, share "e2e"): install, a user downloads a file
into a shared folder (it becomes theirs), another user can't see or remove it, folders without write
access and odd link types are refused.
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
FILE_URL = "https://deb.debian.org/debian/README.html"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def wait(cond, timeout=600, step=5, what="condition"):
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


def login(user: str, pw: str) -> httpx.Client:
    c = httpx.Client(base_url=URL, verify=False, timeout=120)      # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


@pytest.fixture(scope="module")
def admin():
    return login(USER, PASS)


@pytest.fixture(scope="module")
def users(admin):
    out = {}
    for name in ("dl1", "dl2"):
        pw = f"{name}-Pw-2026!"
        admin.post("/api/users", json={"name": name, "password": pw, "full_name": name})
        out[name] = login(name, pw)
    return out


def test_install(admin):
    if not admin.get("/api/downloads/status").json()["installed"]:
        assert admin.post("/api/downloads/install").status_code == 200
    wait(lambda: (lambda s: s["installed"] and s["running"])(admin.get("/api/downloads/status").json()), what="install")
    assert "active" in ssh("systemctl is-active cyn-aria2")
    assert "127.0.0.1:6800" in ssh("sudo ss -ltn")            # (RPC only on the NAS itself)


def test_user_downloads_into_a_shared_folder(users):
    c = users["dl1"]
    r = c.post("/api/downloads", json={"urls": [FILE_URL], "dest": "e2e"})
    assert r.status_code == 200, r.text
    d = wait(lambda: next((x for x in c.get("/api/downloads").json() if x["status"] == "complete" and x.get("delivered")), None),
             what="download")       # (downloaded into a private staging folder, then copied over as dl1)
    assert d["name"] == "README.html" and d["owner"] == "dl1" and not d.get("deliver_error")
    assert "dl1 users" in ssh("sudo sh -c \"stat -c '%U %G' /volume*/e2e/README.html\"")


def test_other_users_cant_see_or_remove(users):
    gid = users["dl1"].get("/api/downloads").json()[0]["gid"]
    assert users["dl2"].get("/api/downloads").json() == []
    assert users["dl2"].delete(f"/api/downloads/{gid}").status_code == 404


def test_refused(users):
    c = users["dl2"]
    assert c.post("/api/downloads", json={"urls": ["file:///etc/shadow"], "dest": "e2e"}).status_code == 400
    assert c.post("/api/downloads", json={"urls": [FILE_URL], "dest": "nonexistent"}).status_code in (403, 404)


def test_downloader_cannot_reach_the_nas_itself(users):
    """Download links to the NAS's own services (or the local network) are refused by the firewall."""
    c = users["dl1"]
    r = c.post("/api/downloads", json={"urls": ["http://127.0.0.1:5000/"], "dest": "e2e"})
    assert r.status_code == 200, r.text
    gid = r.json()["gids"][0]
    d = wait(lambda: next((x for x in c.get("/api/downloads").json() if x["gid"] == gid and x["status"] in ("error", "complete")), None),
             timeout=180, what="refused download")
    assert d["status"] == "error", d
    assert "cynthology_dl" in ssh("sudo nft list tables")
