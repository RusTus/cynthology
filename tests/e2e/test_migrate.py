"""Migration Assistant on the e2e VM (after test_e2e.py made a pool): an "old NAS" in a container (Debian with SSH
and rsync, Synology-like /volume1 layout, its own users, a group, home folders, a setuid file, a link to a
system file, @eaDir metadata and an unreadable file) is migrated: host key confirmation, discovery, users and
groups created with new passwords, shares created and copied with owners by name, nothing dangerous carried
over, and a second sync copies only what changed.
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
OLD_PW = "Old-Nas-Pw-2026!"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")

SETUP = r"""
set -e
docker rm -f oldnas >/dev/null 2>&1 || true
docker run -d --name oldnas -p 127.0.0.1:2299:22 debian:trixie-slim sleep infinity >/dev/null
docker exec oldnas sh -c '
  set -e
  apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server rsync >/dev/null
  mkdir -p /run/sshd
  useradd -m -u 1024 -s /bin/sh oldadmin && echo "oldadmin:PW" | chpasswd
  useradd -u 1026 -M -c "Migrated One" mig1 && useradd -u 1027 -M mig2
  groupadd -g 65536 family && usermod -aG family mig1 && usermod -aG family mig2
  mkdir -p "/volume1/Family Docs/sub" /volume1/music /volume1/homes/mig1 /volume1/@appstore "/volume1/Family Docs/@eaDir"
  echo hello > "/volume1/Family Docs/sub/a.txt" && chown mig1:family "/volume1/Family Docs/sub/a.txt"
  echo meta > "/volume1/Family Docs/@eaDir/thumb" && echo song > /volume1/music/song.mp3
  cp /bin/true "/volume1/Family Docs/suid" && chmod 4755 "/volume1/Family Docs/suid"
  ln -s /etc/shadow "/volume1/Family Docs/shadow-link"
  echo secret > /volume1/music/private.txt && chmod 600 /volume1/music/private.txt
  echo note > /volume1/homes/mig1/note.txt && chown -R mig1 /volume1/homes/mig1
  chmod -R a+rX "/volume1/Family Docs" /volume1/homes && chmod a+rx /volume1/music
  /usr/sbin/sshd
'
""".replace("PW", OLD_PW)


def ssh(cmd: str, timeout: int = 600) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


@pytest.fixture(scope="module")
def api():
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "sudo sh -s"],
                       input=SETUP, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    c = httpx.Client(base_url=URL, verify=False, timeout=300)     # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    c.post("/api/migrate/reset")
    c.put("/api/shares/homes", json={"enabled": True})
    yield c
    ssh("sudo docker rm -f oldnas")
    for u in ("mig1", "mig2"):
        c.delete(f"/api/users/{u}")
    for s in ("FamilyDocs", "music"):
        c.delete(f"/api/shares/{s}", params={"delete_data": True})
    c.post("/api/migrate/reset")


def wait_done(api, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        s = api.get("/api/migrate/status").json()
        if not s["running"] and all(j["status"] not in ("waiting", "copying") for j in s["jobs"]):
            return s
        time.sleep(3)
    raise AssertionError("copy timed out")


def test_connect_needs_the_fingerprint(api):
    src = {"host": "127.0.0.1", "port": 2299, "user": "oldadmin", "password": OLD_PW}
    r = api.post("/api/migrate/connect", json={**src, "fingerprint": ""})
    assert r.status_code == 200 and r.json()["confirm"][0].startswith("SHA256:"), r.text
    assert api.post("/api/migrate/connect", json={**src, "fingerprint": "SHA256:not-it"}).status_code == 409
    assert api.post("/api/migrate/connect", json={**src, "password": "wrong", "fingerprint": r.json()["confirm"][0]}).status_code == 401
    found = api.post("/api/migrate/connect", json={**src, "fingerprint": r.json()["confirm"][0]}).json()
    assert {s["name"] for s in found["shares"]} == {"Family Docs", "music"}            # (not homes, not @appstore)
    assert {u["name"] for u in found["users"]} == {"oldadmin", "mig1", "mig2"}
    assert found["groups"] == [{"name": "family", "members": ["mig1", "mig2"]}]
    assert "mig1" in found["homes"]


def test_start_creates_and_copies(api):
    pool = api.get("/api/storage/pools").json()[0]["id"]
    r = api.post("/api/migrate/start", json={"password": OLD_PW, "pool_id": pool, "users": ["mig1", "mig2"], "groups": ["family"],
                                             "homes": True, "shares": [{"source": "Family Docs", "name": "FamilyDocs", "access": "users"},
                                                                       {"source": "music", "name": "music", "access": "admins"}]})
    assert r.status_code == 200, r.text
    made = {u["name"]: u["password"] for u in r.json()["users"]}
    assert set(made) == {"mig1", "mig2"}
    s = wait_done(api)
    st = {j["label"]: j["status"] for j in s["jobs"]}
    assert st["FamilyDocs"] == "done" and st["home: mig1"] == "done", s
    assert st["music"] == "partly", s                      # (private.txt couldn't be read there - reported, not fatal)
    loc = ssh("ls -d /volume*/FamilyDocs | head -1").strip()
    out = ssh(f"sudo stat -c '%U:%G %a' {loc}/sub/a.txt; sudo stat -c '%a' {loc}/suid; sudo ls -la {loc}; "
              f"id mig1; sudo cat $(ls -d /volume*/homes/mig1 | head -1)/note.txt")
    lines = out.splitlines()
    assert lines[0].startswith("mig1:family") and len(lines[1]) == 3, out     # owner by name; setuid bit gone (no 4xxx)
    assert "@eaDir" not in out and "shadow-link -> /etc/shadow" in out, out   # (copied as a link, never followed)
    assert "family" in out and "note" in out
    # the new user can sign in with the new password
    assert httpx.post(f"{URL}/api/auth/login", json={"username": "mig1", "password": made["mig1"]}, verify=False).status_code == 200
    # "music" is administrators-only
    assert next(x for x in api.get("/api/shares").json() if x["name"] == "music")["write_users"] == []


def test_sync_copies_changes(api):
    ssh("sudo docker exec oldnas sh -c 'echo new > \"/volume1/Family Docs/new.txt\" && rm \"/volume1/Family Docs/sub/a.txt\"'")
    assert api.post("/api/migrate/sync", json={"password": OLD_PW, "delete": False}).status_code == 200
    wait_done(api)
    loc = ssh("ls -d /volume*/FamilyDocs | head -1").strip()
    assert "new.txt" in ssh(f"sudo ls {loc}") and "a.txt" in ssh(f"sudo ls {loc}/sub")
    assert api.post("/api/migrate/sync", json={"password": OLD_PW, "delete": True}).status_code == 200
    wait_done(api)
    assert "a.txt" not in ssh(f"sudo ls {loc}/sub")
