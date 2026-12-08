"""Proxmox Backup Server: the parts that need no container (the container itself is tested on a VM)."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import pbs, shares  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    s = tmp_path / "share"
    s.mkdir()
    monkeypatch.setattr(shares, "load", lambda: [{"name": "pve", "path": str(s), "read_users": [], "write_users": ["@administrators"]}])
    monkeypatch.setattr(pbs, "DIR", str(tmp_path / "state"))
    monkeypatch.setattr(pbs, "CFG", str(tmp_path / "state/config.json"))
    monkeypatch.setattr(pbs, "ETC", str(tmp_path / "state/etc"))
    app = FastAPI()
    app.include_router(pbs.router)
    app.dependency_overrides[pbs.require_admin] = lambda: {"user": "admin", "admin": True}
    return TestClient(app)


def test_token_output_parsed(monkeypatch):
    monkeypatch.setattr(pbs, "manager", lambda *a, **k: 'Result: {\n  "tokenid": "cynthology@pbs!x",\n  "value": "6b68-07f9"\n}\n')
    assert pbs.token("x") == "6b68-07f9"


def test_settings_validation_and_locking(client):
    assert client.put("/api/pbs/settings", json={"share": "nope"}).status_code == 400
    assert client.put("/api/pbs/settings", json={"share": "pve", "store": "bad name!"}).status_code == 400
    r = client.put("/api/pbs/settings", json={"share": "pve", "folder": "../x", "store": "nas", "keep_daily": 14})
    assert r.status_code == 200 and r.json()["config"]["folder"] == "x" and r.json()["config"]["keep_daily"] == 14
    assert "monitor" not in r.json()["config"]
    c = pbs.config()
    c["installed"] = True
    pbs._save(c)
    assert client.put("/api/pbs/settings", json={"share": "pve", "folder": "x", "store": "other"}).status_code == 409   # (can't move once set up)
    assert client.put("/api/pbs/settings", json={"share": "pve", "folder": "x", "store": "nas", "keep_daily": 3}).status_code == 200
    assert client.post("/api/pbs/setup").status_code == 400                                                           # (not in dev mode)


def test_key_checked(monkeypatch, tmp_path):
    import subprocess

    def fake_curl(cmd, **kw):
        open(cmd[cmd.index("-o") + 1], "wb").write(b"not the key")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(pbs.subprocess, "run", fake_curl)
    with pytest.raises(RuntimeError, match="isn't the expected one"):
        pbs.build_context(str(tmp_path))
