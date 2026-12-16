"""Tape Capture's sandbox on the e2e VM (after test_e2e.py: share "e2e"): the clean-up job starts in a folder whose
name has spaces (and a quote) - systemd gets it as one path - and can write there, and only there.
"""
import os
import shlex
import subprocess

import pytest

SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
PASS = os.environ.get("CYN_E2E_PASS", "")

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")

SCRIPT = r'''
import os, subprocess, sys
sys.path.insert(0, "/opt/cairnstone/backend")
from cairnstone import capture
capture._ensure_account()
share = sorted(d for d in os.listdir("/") if d.startswith("volume") and os.path.isdir(f"/{d}/e2e"))[0]
folder = f"/{share}/e2e/Dash Cam \"2026\""
os.makedirs(folder, exist_ok=True)
subprocess.run(["chown", "cyn-capture", folder], check=True)
for d in capture.traverse_dirs(f"/{share}/e2e", folder):          # (as File Station does: let it through to the folder)
    subprocess.run(["setfacl", "-m", "u:cyn-capture:x", d], check=True)
props = capture.unit_props([capture.HOME, folder], devices=False)
for target, unit in ((folder + "/ok.txt", "cyn-e2e-rw"), (f"/{share}/e2e/outside.txt", "cyn-e2e-ro")):
    r = subprocess.run(["systemd-run", "--wait", "--collect", f"--unit={unit}", *props,
                        "/usr/bin/touch", target], capture_output=True, text=True)
    print(unit, r.returncode, os.path.exists(target), " | ".join(r.stderr.strip().splitlines()[-3:]))
    j = subprocess.run(["journalctl", "-u", unit, "-n", "8", "-o", "cat", "--no-pager"], capture_output=True, text=True)
    print("journal", unit, " | ".join(j.stdout.strip().splitlines()))
'''


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def test_cleanup_sandbox_takes_folders_with_spaces():
    out = ssh("sudo python3 -I -c " + shlex.quote(SCRIPT))
    lines = {ln.split()[0]: ln.split()[1:3] for ln in out.splitlines() if ln.startswith("cyn-e2e-")}
    assert lines.get("cyn-e2e-rw") == ["0", "True"], out          # (started, and wrote in its folder)
    assert lines.get("cyn-e2e-ro", ["", ""])[1] == "False", out    # (but nowhere else)
