"""Soak test on an e2e VM: everyday activity for a long time, with reboots in between, then checks that nothing
broke, failed or leaked, and that every shutdown unmounted the pools cleanly. Run after test_scale.py (share "scale"). Length: CYN_SOAK_MINUTES (default 60),
a reboot every CYN_SOAK_REBOOT_EVERY rounds (default 4).

Every round: upload and delete files, take a snapshot, start Search and Photos indexing, list a big folder,
search; then check the health page, that services run, that no systemd unit failed and that the web
service hasn't crashed (no Python tracebacks in its log). Memory of the web service between reboots must
not keep growing.

    CYN_E2E_PASS=... CYN_SOAK_MINUTES=60 pytest -q tests/scale/test_soak.py -s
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
MINUTES = int(os.environ.get("CYN_SOAK_MINUTES", "60"))
REBOOT_EVERY = int(os.environ.get("CYN_SOAK_REBOOT_EVERY", "4"))
SERVICES = ["cairnstone-ui", "smbd", "ssh"]

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    try:
        r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
                                  "-o", "ConnectTimeout=10", cmd], capture_output=True, text=True, timeout=timeout)
        return r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return ""


def login() -> httpx.Client | None:
    try:
        c = httpx.Client(base_url=URL, verify=False, timeout=300)     # (the VM's own self-signed certificate)
        r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
        if r.status_code != 200:
            return None
        c.headers["Authorization"] = "Bearer " + r.json()["token"]
        return c
    except httpx.HTTPError:
        return None


def wait_up(timeout=900) -> httpx.Client:
    end = time.time() + timeout
    while time.time() < end:
        if "active" == ssh("systemctl is-active cairnstone-ui", timeout=20).strip():
            c = login()
            if c:
                return c
        time.sleep(10)
    raise AssertionError("the NAS didn't come back")


def round_of_activity(c: httpx.Client, n: int) -> None:
    for i in range(20):
        r = c.post("/api/files/upload", params={"path": "scale", "name": f"soak-{n}-{i}.txt", "overwrite": True},
                   content=os.urandom(64 * 1024), headers={"Content-Type": "application/octet-stream"})
        assert r.status_code == 200, r.text
    if n:
        r = c.post("/api/files/delete", json={"paths": [f"scale/soak-{n - 1}-{i}.txt" for i in range(10)]})
        assert r.status_code == 200, r.text
    assert c.post("/api/snapshots/scale").status_code == 200
    c.post("/api/search/reindex")
    c.post("/api/photos/refresh")
    assert c.get("/api/files/list", params={"path": "scale/big-folder"}).status_code == 200
    assert c.get("/api/search", params={"q": "unique12345"}).status_code == 200
    assert c.get("/api/photos/items", params={"limit": 240}).status_code == 200


def check(c: httpx.Client, where: str, problems: list) -> None:
    h = c.get("/api/health").json()
    bad = [i for i in h["issues"] if i["level"] == "critical"]
    if bad:
        problems.append(f"{where}: critical health issues {bad}")
    for s in SERVICES:
        st = ssh(f"systemctl is-active {s}").strip()
        if st != "active":
            problems.append(f"{where}: {s} is {st}")
    failed = ssh("systemctl --failed --no-legend --plain | awk '{print $1}'").split()
    failed = [u for u in failed if u.startswith(("cairnstone", "cynthology", "cyn-", "smbd", "nmbd", "ssh", "docker", "mdmonitor"))
              and not u.startswith("cyn-task-")]          # (users' own scheduled tasks may fail - their business)
    if failed:
        problems.append(f"{where}: failed units {failed}")
    tb = ssh("sudo journalctl -u cairnstone-ui -b --no-pager | grep -c Traceback").strip()
    if tb and tb != "0":
        problems.append(f"{where}: {tb} Python traceback(s) in the web service's log since boot")


def test_soak():
    c = wait_up()
    problems: list[str] = []
    mem: list[tuple[int, int]] = []          # (boot number, MB)
    boots, n, end = 0, 0, time.time() + MINUTES * 60
    while time.time() < end:
        round_of_activity(c, n)
        time.sleep(20)
        check(c, f"round {n}", problems)
        mem.append((boots, int(ssh("systemctl show -p MemoryCurrent --value cairnstone-ui").strip() or 0) >> 20))
        print(f"round {n} (boot {boots}): ui {mem[-1][1]} MB, problems so far {len(problems)}", flush=True)
        n += 1
        if REBOOT_EVERY and n % REBOOT_EVERY == 0 and time.time() < end - 300:
            ssh("sudo systemctl reboot", timeout=30)
            time.sleep(30)
            c = wait_up()
            boots += 1
            assert any(p.get("mount") for p in c.get("/api/storage/pools").json()), "pools after reboot"
            check(c, f"after reboot {boots}", problems)
            bad = ssh("sudo journalctl -b -1 --no-pager | grep -E 'Failed unmounting volume|blkdeactivate.*volume.*skipping' | head -3").strip()
            if bad:
                problems.append(f"reboot {boots}: storage pool not cleanly unmounted at shutdown: {bad}")
    # memory: within one boot, the last reading may not be far above the first
    for b in {b for b, _ in mem}:
        series = [m for bb, m in mem if bb == b]
        if len(series) >= 3 and series[-1] > series[0] + 150:
            problems.append(f"boot {b}: web service memory grew from {series[0]} to {series[-1]} MB")
    os.makedirs("e2e-artifacts", exist_ok=True)
    with open("e2e-artifacts/soak.json", "w") as f:
        json.dump({"rounds": n, "reboots": boots, "memory_mb": mem, "problems": problems}, f, indent=1)
    assert not problems, "\n".join(problems)
