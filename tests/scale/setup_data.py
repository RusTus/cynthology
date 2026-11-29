"""Make the scale test's data on an e2e VM: a shared folder "scale" on the first pool, filled by mkscale.py."""
import os
import shlex
import subprocess
import sys

import httpx

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
c = httpx.Client(base_url=URL, verify=False, timeout=300)     # (the VM's own self-signed certificate)
tok = c.post("/api/auth/login", json={"username": os.environ.get("CYN_E2E_USER", "nasadmin"), "password": os.environ["CYN_E2E_PASS"]}).json()["token"]
c.headers["Authorization"] = "Bearer " + tok
pool = c.get("/api/storage/pools").json()[0]["id"]
r = c.post("/api/shares", json={"name": "scale", "pool_id": pool})
assert r.status_code in (200, 409), r.text
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "mkscale.py")) as f:
    p = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
                              "cat > /tmp/mkscale.py && sudo python3 /tmp/mkscale.py $(ls -d /volume*/scale | head -1) 100000 5000"],
                       stdin=f, timeout=7200)
sys.exit(p.returncode)
