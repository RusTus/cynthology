"""Universal Search on the e2e VM (after test_e2e.py: share "e2e"): index names and contents, find by words
inside a file, only in folders the searcher can open.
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

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def login(user: str, pw: str) -> httpx.Client:
    c = httpx.Client(base_url=URL, verify=False, timeout=120)      # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


def test_index_and_find():
    admin = login(USER, PASS)
    admin.post("/api/shares", json={"name": "private", "pool_id": admin.get("/api/storage/pools").json()[0]["id"],
                                    "write_users": ["@cynthology-admin"]})
    ssh("echo 'Quarterly figures for the Rotterdam branch' | sudo tee \"$(ls -d /volume*/e2e | head -1)/report-q3.txt\" >/dev/null; "
        "echo 'Salary review: Rotterdam team' | sudo tee \"$(ls -d /volume*/private | head -1)/salaries.txt\" >/dev/null")
    before = admin.get("/api/search/status").json().get("updated", 0)
    time.sleep(1)
    assert admin.post("/api/search/reindex").status_code == 200
    end = time.time() + 300
    while time.time() < end:
        st = admin.get("/api/search/status").json()
        if st.get("updated", 0) > before and not st.get("indexing"):
            break
        time.sleep(5)
    hits = admin.get("/api/search", params={"q": "rotterdam"}).json()["results"]
    assert {h["name"] for h in hits} >= {"report-q3.txt", "salaries.txt"}
    assert any("[[Rotterdam]]" in h["snippet"] for h in hits)
    assert [h["name"] for h in admin.get("/api/search", params={"q": "report-q3"}).json()["results"]][:1] == ["report-q3.txt"]
    # a regular user only finds what they can open
    admin.post("/api/users", json={"name": "searcher", "password": "Searcher-Pw-2026!", "full_name": "S"})
    u = login("searcher", "Searcher-Pw-2026!")
    names = [h["name"] for h in u.get("/api/search", params={"q": "rotterdam"}).json()["results"]]
    assert "report-q3.txt" in names and "salaries.txt" not in names
