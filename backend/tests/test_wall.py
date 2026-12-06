"""Wall display: the secret link, local network only, what Jellyfin is playing, the snapshot."""
import os

import pytest

os.environ["CYN_DEV"] = "1"

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import wall  # noqa: E402


@pytest.fixture
def conf(tmp_path, monkeypatch):
    monkeypatch.setattr(wall, "CONF", str(tmp_path / "wall.json"))
    monkeypatch.setattr(wall, "start", lambda: None)
    wall._cache["v"] = None
    return tmp_path


def test_jellyfin_sessions():
    s = [{"DeviceName": "Bedroom", "UserName": "bob", "PlayState": {"PositionTicks": 50, "IsPaused": True, "PlayMethod": "Transcode"},
          "NowPlayingItem": {"Name": "Pilot", "Type": "Episode", "SeriesName": "Some Show", "ParentIndexNumber": 1, "IndexNumber": 2, "RunTimeTicks": 200}},
         {"DeviceName": "idle phone"}]
    out = wall.parse_jellyfin(s, show_users=False)
    assert out == [{"title": "Pilot", "sub": "Some Show · S1E2", "kind": "Episode", "device": "Bedroom", "user": "",
                    "paused": True, "transcoding": True, "progress": 25.0}]
    assert wall.parse_jellyfin(s, show_users=True)[0]["user"] == "bob"


def test_local_network_only():
    cfg = {"lan_only": True}
    for ip in ("192.168.1.5", "10.0.0.2", "127.0.0.1", "100.100.1.1", "fd00::1", "::ffff:192.168.1.9"):
        assert wall.allowed(ip, cfg), ip
    for ip in ("8.8.8.8", "2001:4860:4860::8888", "", "garbage"):
        assert not wall.allowed(ip, cfg), ip
    assert wall.allowed("8.8.8.8", {"lan_only": False})


def test_link_needed_and_settings(conf):
    r = wall.put_wall(wall.Wall(enabled=True, port=18090, title="FAGIN", jellyfin_key="secret-key"), _=None)
    assert r["path"].startswith("/?k=") and r["has_jellyfin_key"] and "jellyfin_key" not in r and "token" not in r
    assert oct(os.stat(conf / "wall.json").st_mode & 0o777) == "0o600"
    k = r["path"][4:]
    c = TestClient(wall.wall_app)                       # (the test client's address is "testclient": not local)
    assert c.get("/data", params={"k": k}).status_code == 403
    wall.put_wall(wall.Wall(enabled=True, port=18090, lan_only=False), _=None)
    assert wall.load()["jellyfin_key"] == "secret-key"   # (kept when not sent)
    assert c.get("/data", params={"k": "nope"}).status_code == 404
    assert c.get("/data").status_code == 404
    d = c.get("/data", params={"k": k})
    assert d.status_code == 200 and d.headers["cache-control"] == "no-store"
    j = d.json()
    assert {"health", "load", "volumes", "jellyfin", "downloads", "jobs", "backups", "devices", "security"} <= set(j)
    assert all("users" not in x for x in j["devices"])  # (user names hidden by default)
    page = c.get("/", params={"k": k})
    assert page.status_code == 200 and "Content-Security-Policy" in page.headers
    old = k
    k = wall.new_link(_=None)["path"][4:]
    assert k != old and c.get("/data", params={"k": old}).status_code == 404
    wall.put_wall(wall.Wall(enabled=False, lan_only=False), _=None)
    assert c.get("/data", params={"k": k}).status_code == 404


def test_bad_settings(conf):
    for bad in ({"jellyfin_url": "file:///etc/passwd"}, {"jellyfin_url": "javascript:x"}):
        with pytest.raises(HTTPException):
            wall.put_wall(wall.Wall(**bad), _=None)
    with pytest.raises(Exception):
        wall.Wall(port=80)


def test_port_in_use(conf):
    import socket
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", 0))
    s.listen(1)
    try:
        with pytest.raises(HTTPException):
            wall.put_wall(wall.Wall(enabled=True, port=s.getsockname()[1]), _=None)
    finally:
        s.close()
