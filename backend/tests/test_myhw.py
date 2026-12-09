import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import auth, health, myhw, storage  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(myhw, "DIR", str(tmp_path / "hw"))
    monkeypatch.setattr(myhw, "CFG", str(tmp_path / "hw" / "pins.json"))
    monkeypatch.setattr(health, "STATE_FILE", str(tmp_path / "health.json"))
    app = FastAPI()
    app.include_router(myhw.router)
    app.dependency_overrides[auth.require_admin] = lambda: {"name": "admin"}
    return TestClient(app)


def test_photo_upload_checks_and_pins(c):
    assert c.put("/api/myhardware/photos/board", content=b"<script>").status_code == 400
    assert c.put("/api/myhardware/photos/nosuch", content=JPEG).status_code == 404
    assert c.put("/api/myhardware/photos/board", content=JPEG).status_code == 200
    r = c.get("/api/myhardware/photos/board")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == JPEG
    assert c.put("/api/myhardware/photos/board/pins", json={"pins": [{"x": .5, "y": .5, "kind": "sata", "bind": "fan1"}]}).status_code == 400
    assert c.put("/api/myhardware/photos/board/pins", json={"pins": [{"x": 2, "y": .5, "kind": "sata", "bind": "sata:1"}]}).status_code == 422
    pins = c.put("/api/myhardware/photos/board/pins", json={"pins": [{"x": .8, "y": .5, "kind": "sata", "bind": "sata:5", "label": "SATA6G_5"}]}).json()["pins"]
    assert pins[0]["id"] and pins[0]["label"] == "SATA6G_5"
    d = c.get("/api/myhardware").json()
    board = next(p for p in d["photos"] if p["id"] == "board")
    assert board["has"] and board["pins"][0]["bind"] == "sata:5"
    assert "sata:5" in d["live"]["ports"] and d["live"]["ports"]["sata:5"]["drive"] == "sdc"
    assert c.delete("/api/myhardware/photos/board").status_code == 200
    assert c.get("/api/myhardware/photos/board").status_code == 404
    assert not c.get("/api/myhardware").json()["photos"][0]["pins"]


def test_alerts_name_the_port_and_the_pin(c, tmp_path):
    port = {"kind": "sata", "n": 9, "label": "SATA port 9"}
    assert myhw.where("sdf", port) == "sdf (SATA 9)"
    assert myhw.hint(port) == ""
    c.put("/api/myhardware/photos/board/pins", json={"pins": [{"x": .1, "y": .1, "kind": "sata", "bind": "sata:9", "label": "SATA6G_9"}]})
    assert "SATA6G_9" in myhw.hint(port) and "motherboard" in myhw.hint(port)
    assert myhw.where("sdc1") == "sdc1 (SATA 5)"             # (a partition: its drive's port)
    import json
    json.dump({"disk-x-smart": {"level": "critical", "title": "Drive sdc is failing", "drive": "sdc"}}, open(health.STATE_FILE, "w"))
    live = myhw.live()
    assert live["ports"]["sata:5"]["status"] == "bad" and live["ports"]["sata:1"]["status"] == "ok"
    assert storage.MOCK_DISKS  # (dev drives)
