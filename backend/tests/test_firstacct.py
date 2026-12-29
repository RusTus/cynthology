import os

os.environ["CYN_DEV"] = "1"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import firstacct  # noqa: E402


def _client(host):
    app = FastAPI()
    app.include_router(firstacct.router)
    return TestClient(app, client=(host, 50000))


def test_only_from_the_local_network():
    for ip in ("192.168.1.20", "10.0.0.5", "172.16.1.7", "127.0.0.1", "fe80::1", "fd00::5", "::ffff:192.168.0.9"):
        assert firstacct.local_client(ip), ip
    for ip in ("8.8.8.8", "100.64.1.1", "2001:4860::1", "testclient", ""):
        assert not firstacct.local_client(ip), ip


def test_first_account_once(tmp_path, monkeypatch):
    marker = tmp_path / "first-account"
    monkeypatch.setattr(firstacct, "MARKER", str(marker))
    who = []
    monkeypatch.setattr(firstacct, "people", lambda: list(who))
    c = _client("192.168.1.20")
    assert c.get("/api/first-account").json() == {"open": False}          # (not an image: never)
    marker.write_text("x")
    assert c.get("/api/first-account").json() == {"open": True}
    assert _client("8.8.8.8").get("/api/first-account").json() == {"open": False}
    assert _client("8.8.8.8").post("/api/first-account", json={"username": "kim", "password": "Long-enough-1"}).status_code == 403
    for bad in ("root", "admin", "Kim", "1kim", "kim smith", "a" * 40):
        assert c.post("/api/first-account", json={"username": bad, "password": "Long-enough-1"}).status_code == 400, bad
    r = c.post("/api/first-account", json={"username": "kim", "password": "Long-enough-1"})
    assert r.status_code == 200, r.text
    assert not marker.exists()                                              # (gone: never offered again)
    assert c.get("/api/first-account").json() == {"open": False}
    assert c.post("/api/first-account", json={"username": "lee", "password": "Long-enough-1"}).status_code == 409


def test_closed_when_someone_already_has_an_account(tmp_path, monkeypatch):
    marker = tmp_path / "first-account"
    marker.write_text("x")
    monkeypatch.setattr(firstacct, "MARKER", str(marker))
    monkeypatch.setattr(firstacct, "people", lambda: ["sam"])
    assert _client("192.168.1.20").get("/api/first-account").json() == {"open": False}
