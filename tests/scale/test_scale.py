"""Scale test on an e2e VM: a shared folder "scale" with 100,000 text files in nested folders, 5,000 photos and one
folder with 10,000 files (made by tests/scale/mkscale.py). Measures how long indexing takes and how fast the
things people click on answer, and fails when something is clearly too slow.

The limits are generous: the CI VM is emulated (no KVM) and several times slower than real hardware.
Timings are printed and written to e2e-artifacts/scale.json.

    CYN_E2E_PASS=... pytest -q tests/scale/test_scale.py -s
"""
import json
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
RESULTS: dict = {}

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 600) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


@pytest.fixture(scope="module")
def api():
    c = httpx.Client(base_url=URL, verify=False, timeout=600)     # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    yield c
    os.makedirs("e2e-artifacts", exist_ok=True)
    with open("e2e-artifacts/scale.json", "w") as f:
        json.dump(RESULTS, f, indent=1)
    print("\nscale results:", json.dumps(RESULTS, indent=1))


def timed(name: str, fn, limit: float):
    t0 = time.time()
    out = fn()
    dt = round(time.time() - t0, 2)
    RESULTS[name] = dt
    print(f"  {name}: {dt}s (limit {limit}s)")
    assert dt <= limit, f"{name} took {dt}s (limit {limit}s)"
    return out


def wait_idle(api, path, key, before, timeout):
    end = time.time() + timeout
    while time.time() < end:
        s = api.get(path).json()
        if s.get("updated", 0) != before and not s.get("indexing"):
            return s
        time.sleep(5)
    raise AssertionError(f"{path} didn't finish in {timeout}s")


def test_search_index_and_queries(api):
    before = api.get("/api/search/status").json().get("updated", 0)
    api.post("/api/search/reindex")
    s = timed("search_index_s", lambda: wait_idle(api, "/api/search/status", "updated", before, 7200), 7200)
    assert s["total"] >= 115000, s
    r = timed("search_rare_word_s", lambda: api.get("/api/search", params={"q": "unique77777"}).json(), 3)
    assert any(x["name"].endswith("077777.txt") for x in r["results"]), r
    r = timed("search_common_word_s", lambda: api.get("/api/search", params={"q": "invoice budget"}).json(), 5)
    assert len(r["results"]) == 100
    timed("search_name_prefix_s", lambda: api.get("/api/search", params={"q": "contract-0123"}).json(), 3)


def test_file_station_big_folder(api):
    r = timed("files_list_10k_s", lambda: api.get("/api/files/list", params={"path": "scale/big-folder"}), 8)
    assert r.status_code == 200 and len(r.json()["items"] if isinstance(r.json(), dict) else r.json()) == 10000


def test_photos_index_and_browse(api):
    before = api.get("/api/photos/status").json().get("updated", 0)
    api.put("/api/photos/settings", json={"shares": ["scale"], "personal": True})
    s = timed("photos_index_s", lambda: wait_idle(api, "/api/photos/status", "updated", before, 7200), 7200)
    assert s["total"] >= 5000, s
    r = timed("photos_first_page_s", lambda: api.get("/api/photos/items", params={"limit": 240}).json(), 3)
    assert r["total"] >= 5000 and len(r["items"]) == 240
    timed("photos_deep_page_s", lambda: api.get("/api/photos/items", params={"limit": 240, "offset": 4700}).json(), 3)
    timed("photos_folders_s", lambda: api.get("/api/photos/folders").json(), 5)
    ids = [i["id"] for i in r["items"][:40]]
    timed("photos_40_thumbs_cold_s", lambda: [api.get(f"/api/photos/thumb/{i}").raise_for_status() for i in ids], 120)
    timed("photos_40_thumbs_cached_s", lambda: [api.get(f"/api/photos/thumb/{i}").raise_for_status() for i in ids], 10)


def test_snapshot_of_big_share(api):
    r = timed("snapshot_s", lambda: api.post("/api/snapshots/scale"), 30)
    assert r.status_code == 200, r.text


def test_memory_stays_reasonable(api):
    mem = int(ssh("systemctl show -p MemoryCurrent --value cairnstone-ui").strip() or 0)
    RESULTS["ui_memory_mb"] = mem >> 20
    print(f"  ui_memory_mb: {mem >> 20}")
    assert mem < 600 << 20, f"the web service uses {mem >> 20} MB"
