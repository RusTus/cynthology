"""Package Center against the real SynoCommunity source, on the e2e VM (after test_e2e.py made a pool):

- two packages that share SynoCommunity's "synocommunity" group (a second one was once refused)
- a PHP web app through the Web Station / PHP stand-ins (Adminer), a static web app (AriaNg)
- a package that needs the MariaDB 10 stand-in (MantisBT): database set up, page answers
- one package's PHP can't read another package's web folder
- uninstall removes the package and its web page

    CYN_E2E_URL=... CYN_E2E_SSH=... CYN_E2E_USER=... CYN_E2E_PASS=... pytest -q tests/e2e/test_packages.py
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
SOURCE = "SynoCommunity"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


@pytest.fixture(scope="module")
def api():
    c = httpx.Client(base_url=URL, verify=False, timeout=1800)     # (the VM's own self-signed certificate; installs take a while)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


def installed(api) -> dict:
    return {p["package"]: p for p in api.get("/api/packages/installed").json()}


def install(api, name: str) -> None:
    if name in installed(api):
        return
    r = api.post("/api/packages/prepare", json={"source": SOURCE, "package": name})
    assert r.status_code == 200, f"{name}: prepare: {r.text}"
    staged = r.json()
    assert not staged["problems"], f"{name}: {staged['problems']}"
    answers = {}
    for step in staged.get("wizard") or []:          # (the defaults, like clicking through the install questions)
        for item in step.get("items", []):
            for sub in item.get("subitems", []):
                if "key" not in sub:
                    continue
                if item.get("type") in ("singleselect", "multiselect"):
                    answers[sub["key"]] = bool(sub.get("defaultValue"))
                elif item.get("type") == "password" and not sub.get("defaultValue"):
                    answers[sub["key"]] = "Pkg-test-Pw-2026!"      # (what a person types: strong, as the wizards ask)
                else:
                    answers[sub["key"]] = sub.get("defaultValue", "")
    r = api.post("/api/packages/install", json={"staging": staged["staging"], "wizard": answers})
    assert r.status_code == 200, f"{name}: install: {r.text}"
    assert name in installed(api)


def page(path: str, want=(200,), body: str = "") -> int:
    """HTTP status of a package's page, asked from the NAS's own LAN address (packages often allow only local
    networks). Right after an install PHP-FPM is still reloading its pools: up to 2 minutes for a wanted answer."""
    end, code = time.time() + 120, 0
    while True:
        out = ssh(f"curl -sk -o /tmp/page -w '%{{http_code}}' https://$(hostname -I | awk '{{print $1}}'){path}; echo; cat /tmp/page")
        first, _, text = out.partition("\n")
        code = int(first.strip()[-3:] or 0)
        if code in want and body in text or time.time() > end:
            return code if body in text else -code
        time.sleep(5)


def test_two_synocommunity_packages(api):
    install(api, "adminer")
    install(api, "ariang")          # (same "synocommunity" group as adminer: must be accepted)
    pk = installed(api)
    assert pk["adminer"]["running"] and pk["ariang"]["running"]
    assert page("/adminer/") == 200
    assert page("/ariang/") == 200


def test_package_needing_mariadb10(api):
    install(api, "mantisbt")
    assert "MariaDB10" in installed(api)          # (the stand-in came along as a dependency)
    assert "active" in ssh("systemctl is-active mariadb")
    # (its own database and user, made from its conf/resource; the page talks to it - no database error)
    assert "mantisbt" in ssh("sudo mariadb -S /run/mysqld/mysqld10.sock -N -e 'show databases'")
    assert page("/mantisbt/", want=(200, 302)) in (200, 302)
    assert "Error received from database" not in ssh("curl -sk -L https://$(hostname -I | awk '{print $1}')/mantisbt/")


def test_web_folders_kept_apart(api):
    root = "/var/lib/cairnstone/web_packages"
    denied = ssh(f"sudo -u sc-adminer cat {root}/ariang/index.html >/dev/null 2>&1 && echo READABLE || echo denied")
    assert "denied" in denied, "one package's account could read another package's web folder"
    assert "ok" in ssh(f"sudo -u www-data test -r {root}/adminer/index.php && echo ok")


def test_uninstall(api):
    r = api.delete("/api/packages/installed/ariang")
    assert r.status_code == 200, r.text
    assert "ariang" not in installed(api)
    assert page("/ariang/", want=(403, 404)) in (403, 404)
