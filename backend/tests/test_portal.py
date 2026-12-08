import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import auth, portal, settings, tls  # noqa: E402


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(portal, "BG", str(tmp_path / "bg.img"))
    monkeypatch.setattr(tls, "cert_info", lambda: {"kind": "self-signed"})
    app = FastAPI()
    app.include_router(portal.router)
    app.dependency_overrides[auth.require_admin] = lambda: {"user": "admin", "admin": True}
    return TestClient(app)


def test_public_page_settings(c):
    r = c.put("/api/portal/settings", json={"title": "Family\nNAS", "message": "Hi!\nSign in.", "background": "aurora"})
    assert r.status_code == 200
    pub = c.get("/api/portal").json()
    assert pub["title"] == "FamilyNAS" and pub["message"] == "Hi!\nSign in." and pub["background"] == "aurora"
    assert "domain" not in pub and "hsts" not in pub
    assert c.put("/api/portal/settings", json={"background": "custom"}).status_code == 400      # no picture yet
    assert c.put("/api/portal/background", content=b"\xff\xd8\xff" + b"0" * 50).status_code == 200
    assert c.put("/api/portal/settings", json={"background": "custom"}).status_code == 200
    assert c.get("/api/portal/background").headers["content-type"] == "image/jpeg"


@pytest.mark.parametrize("domain", ["nas", "-bad.example.com", "a b.com", "http://nas.example.com"])
def test_bad_domain(c, domain):
    assert c.put("/api/portal/settings", json={"domain": domain}).status_code == 400


def test_hsts_needs_domain_and_trusted_cert(c, monkeypatch):
    assert c.put("/api/portal/settings", json={"domain": "nas.example.com", "hsts": True}).status_code == 400
    monkeypatch.setattr(tls, "cert_info", lambda: {"kind": "letsencrypt"})
    assert c.put("/api/portal/settings", json={"hsts": True}).status_code == 400              # no domain
    assert c.put("/api/portal/settings", json={"domain": "NAS.Example.com.", "hsts": True}).status_code == 200

    class R:
        def __init__(self, scheme, host):
            self.url = type("U", (), {"scheme": scheme, "hostname": host})()
    assert portal.hsts_header(R("https", "nas.example.com")) == portal.HSTS_VALUE
    assert portal.hsts_header(R("https", "192.168.1.20")) is None
    assert portal.hsts_header(R("http", "nas.example.com")) is None


def test_sharelinks_prefer_domain(c):
    from cynthology import sharelinks
    c.put("/api/portal/settings", json={"domain": "nas.example.com", "external_port": 443})
    assert sharelinks.addresses(None)["preferred"] == "https://nas.example.com"
    c.put("/api/portal/settings", json={"domain": "nas.example.com"})
    assert sharelinks.addresses(None)["preferred"] == "https://nas.example.com:5001"


def test_app_urls_and_alias(monkeypatch):
    from fastapi.testclient import TestClient
    from cynthology import portal
    from cynthology.main import app
    monkeypatch.setattr(portal, "installed_apps", lambda: [
        {"id": "jellyfin", "name": "Jellyfin", "port": 8096, "path": None, "scheme": None, "running": True, "project": "app-jellyfin"},
        {"id": "vaultwarden", "name": "Vaultwarden", "port": 8222, "path": "/", "scheme": "https", "running": True, "project": "app-vaultwarden"},
        {"id": "noweb", "name": "No web", "port": None, "path": None, "scheme": None, "running": True, "project": "app-noweb"}])
    monkeypatch.setattr(portal, "installed_packages", lambda: [
        {"id": "qbittorrent", "name": "qBittorrent", "port": 8095, "path": "/", "scheme": "http", "running": True, "project": None},
        {"id": "jellyfin", "name": "Jellyfin (package)", "port": 9999, "path": "/", "scheme": "http", "running": True, "project": None}])
    assert portal.app_url({"port": 8096}, "nas.local") == "http://nas.local:8096/"
    assert portal.app_url({"port": 8096}, "fe80::1") == "http://[fe80::1]:8096/"
    c = TestClient(app)
    r = c.get("/go/jellyfin", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "http://testserver:8096/"
    assert c.get("/go/vaultwarden", follow_redirects=False).headers["location"] == "https://testserver:8222/"
    assert c.get("/go/qbittorrent", follow_redirects=False).headers["location"] == "http://testserver:8095/"
    assert [a["id"] for a in portal.all_apps()].count("jellyfin") == 1        # (the app wins over a same-named package)
    for bad in ("noweb", "nosuch", "..%2Fetc"):
        assert c.get(f"/go/{bad}", follow_redirects=False).status_code == 404


def test_packages_with_web_pages(monkeypatch):
    from cynthology import portal, spk
    monkeypatch.setattr(spk, "installed_list", lambda: [
        {"package": "qbittorrent", "dname": "qBittorrent", "running": True, "standin": False, "url": {"protocol": "http", "port": "8095", "path": "/"}},
        {"package": "jellyfin", "dname": "Jellyfin", "running": False, "standin": False, "url": {"protocol": "http", "port": 8096, "path": "/web/"}},
        {"package": "PHP8.3", "dname": "PHP 8.3", "running": True, "standin": True, "url": None},
        {"package": "cli-only", "dname": "Tool", "running": True, "standin": False, "url": None}])
    got = {p["id"]: p for p in portal.installed_packages()}
    assert set(got) == {"qbittorrent", "jellyfin"}
    assert got["qbittorrent"]["port"] == 8095 and got["jellyfin"]["path"] == "/web/" and not got["jellyfin"]["running"]
    assert portal.app_url(got["jellyfin"], "fagin") == "http://fagin:8096/web/"


def test_menu_launchers_for_admins_and_users(monkeypatch):
    from cynthology import portal
    monkeypatch.setattr(portal, "installed_apps", lambda: [
        {"id": "openwebui", "name": "Open WebUI", "port": 3000, "path": "/", "scheme": "https", "running": True,
         "status": "running", "project": "app-openwebui"}])
    monkeypatch.setattr(portal, "installed_packages", lambda: [
        {"id": "qbittorrent", "name": "qBittorrent", "port": 8095, "path": "/", "scheme": "http", "running": False,
         "status": "stopped", "project": None, "kind": "package", "package": "qbittorrent"}])
    app = FastAPI()
    app.include_router(portal.router)
    for admin in (True, False):
        app.dependency_overrides[auth.current_user] = lambda admin=admin: {"user": "x", "admin": admin}
        r = TestClient(app).get("/api/portal/launchers").json()
        got = {a["id"]: a for a in r["apps"]}
        assert r["admin"] is admin
        assert got["openwebui"]["url"] == "https://testserver:3000/" and got["openwebui"]["kind"] == "app"
        assert got["qbittorrent"]["kind"] == "package" and not got["qbittorrent"]["running"]
        if admin:
            assert got["openwebui"]["project"] == "app-openwebui" and got["qbittorrent"]["package"] == "qbittorrent"
        else:                                                   # (users can open apps, not run them)
            assert "project" not in got["openwebui"] and "package" not in got["qbittorrent"]
