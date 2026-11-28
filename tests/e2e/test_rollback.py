"""Update rollback, on a VM where this commit was installed as release 1.0.0-test.1
(tests/e2e/vm.sh with CYN_TEST_VERSION=1.0.0-test.1):

1. an update to a broken 1.0.0-test.2 (its web interface never starts) goes back by itself:
   version, settings and web interface are as before, the updater says so and exits non-zero
2. a good update to 1.0.0-test.2, then a setting is changed
3. "Go back to 1.0.0-test.1" from the Update page: version and settings as they were before that update

Updates come from local installer archives (get.sh CYN_FROM_FILE) built from this checkout.
Tests run in file order and build on each other.
"""
import io
import os
import shlex
import subprocess
import tarfile
import time

import httpx
import pytest

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
USER = os.environ.get("CYN_E2E_USER", "nasadmin")
PASS = os.environ.get("CYN_E2E_PASS", "")
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 1800, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                          capture_output=True, timeout=timeout, input=stdin)


def wait(cond, timeout=900, step=5, what="condition"):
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


def client() -> httpx.Client:
    c = httpx.Client(base_url=URL, verify=False, timeout=120)      # (the VM's own self-signed certificate)
    tok = wait(lambda: (lambda r: r.status_code == 200 and r.json()["token"])(
        c.post("/api/auth/login", json={"username": USER, "password": PASS})), timeout=600, what="sign-in")
    c.headers["Authorization"] = "Bearer " + tok
    return c


def version(c) -> str:
    return c.get("/api/update").json()["current"]


def title() -> str:
    return httpx.get(URL + "/api/portal", verify=False, timeout=60).json()["title"]


def archive(ver: str, broken: bool = False) -> bytes:
    """An installer archive of this checkout as release <ver> (broken: its web interface can't start)."""
    raw = subprocess.run(["git", "-C", REPO, "archive", "--format=tar", "--prefix=cynthology/", "HEAD"], capture_output=True, check=True).stdout
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(raw)) as src, tarfile.open(fileobj=out, mode="w:gz") as dst:
        for m in src.getmembers():
            data = src.extractfile(m).read() if m.isfile() else None
            if broken and m.name == "cynthology/backend/cynthology/main.py":
                data += b"\nraise SystemExit('broken on purpose (rollback test)')\n"
                m.size = len(data)
            dst.addfile(m, io.BytesIO(data) if data is not None else None)
        v = ver.encode() + b"\n"
        ti = tarfile.TarInfo("cynthology/VERSION")
        ti.size, ti.mode = len(v), 0o644
        dst.addfile(ti, io.BytesIO(v))
    return out.getvalue()


def update_from(data: bytes) -> subprocess.CompletedProcess:
    assert ssh("cat > /tmp/update.tar.gz", stdin=data).returncode == 0
    return ssh("sudo CYN_FROM_FILE=/tmp/update.tar.gz bash /usr/lib/cynthology/get.sh > /tmp/update.log 2>&1; rc=$?; cat /tmp/update.log; exit $rc")


def test_broken_update_goes_back_by_itself():
    c = client()
    assert version(c) == "1.0.0-test.1"
    c.put("/api/portal/settings", json={"title": "Before Update", "message": ""}).raise_for_status()
    r = update_from(archive("1.0.0-test.2", broken=True))
    log = r.stdout.decode(errors="replace")
    assert r.returncode != 0, log[-2000:]
    assert "going back to the previous one" in log and "Rolled back to 1.0.0-test.1" in log, log[-2000:]
    c = client()
    assert version(c) == "1.0.0-test.1"
    assert title() == "Before Update"
    pts = c.get("/api/update/rollback").json()["points"]
    assert pts and pts[0]["meta"]["from"] == "1.0.0-test.1" and pts[0]["meta"]["to"] == "1.0.0-test.2"


def test_good_update_then_go_back_by_hand():
    r = update_from(archive("1.0.0-test.2"))
    assert r.returncode == 0, r.stdout.decode(errors="replace")[-2000:]
    c = client()
    assert version(c) == "1.0.0-test.2"
    c.put("/api/portal/settings", json={"title": "After Update", "message": ""}).raise_for_status()
    point = c.get("/api/update/rollback").json()["points"][0]          # (newest first: saved before test.2)
    assert point["meta"]["from"] == "1.0.0-test.1"
    assert c.post(f"/api/update/rollback/{point['id']}").status_code == 200
    time.sleep(20)
    c = wait(lambda: (lambda x: version(x) == "1.0.0-test.1" and x)(client()), timeout=1200, step=15, what="rollback by hand")
    wait(lambda: not c.get("/api/update/log").json()["running"], timeout=300, what="rollback to finish")
    assert title() == "Before Update"
    assert "active" in ssh("systemctl is-active cynthology-ui").stdout.decode()
