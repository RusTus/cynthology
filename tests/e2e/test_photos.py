"""Photos on the e2e VM (after test_e2e.py: pool, share "e2e"): users' own Photos folders and a shared folder
are indexed (EXIF date and camera), everyone sees their own and what they may open, thumbnails come from
the unprivileged worker, albums and favorites, and a planted link is never followed.
"""
import io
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

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 120) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def login(user: str, pw: str) -> httpx.Client:
    c = httpx.Client(base_url=URL, verify=False, timeout=120)      # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


def jpeg(taken: str, model: str) -> bytes:
    from PIL import Image
    img = Image.new("RGB", (120, 80), (30, 140, 200))
    ex = Image.Exif()
    ex[271], ex[272] = "Canon", model
    ex.get_ifd(0x8769)[36867] = taken
    out = io.BytesIO()
    img.save(out, "JPEG", exif=ex)
    return out.getvalue()


def upload(c: httpx.Client, folder: str, name: str, data: bytes) -> None:
    r = c.post("/api/files/upload", params={"path": folder, "name": name, "overwrite": True}, content=data,
               headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text


def reindex(admin: httpx.Client) -> dict:
    before = admin.get("/api/photos/status").json().get("updated", 0)
    admin.put("/api/photos/settings", json={"shares": ["e2e"], "personal": True})     # (also starts a run)
    end = time.time() + 300
    while time.time() < end:
        s = admin.get("/api/photos/status").json()
        if s.get("updated", 0) != before and not s["indexing"]:
            return s
        time.sleep(3)
    raise AssertionError("indexing timed out: " + ssh("sudo journalctl -u cairnstone-photos -n 20 --no-pager"))


@pytest.fixture(scope="module")
def admin():
    return login(USER, PASS)


@pytest.fixture(scope="module")
def users(admin):
    assert admin.put("/api/shares/homes", json={"enabled": True}).status_code == 200
    out = {}
    for name in ("ph1", "ph2"):
        pw = f"{name}-Pw-2026!"
        admin.post("/api/users", json={"name": name, "password": pw, "full_name": name})
        c = login(name, pw)
        c.get("/api/files/shares")                  # (makes the home folder)
        c.post("/api/files/mkdir", json={"path": "home", "name": "Photos"})
        out[name] = c
    return out


def test_index_and_who_sees_what(admin, users):
    upload(users["ph1"], "home/Photos", "mine.jpg", jpeg("2021:04:05 10:11:12", "EOS R6"))
    upload(admin, "e2e", "shared-photo.jpg", jpeg("2020:01:01 08:00:00", "EOS 5D"))
    # a link planted in the Photos folder: never followed (it points at a system file)
    ssh("H=$(ls -d /volume*/homes/ph1 | head -1); sudo -u ph1 ln -sf /etc/shadow $H/Photos/shadow.jpg")
    reindex(admin)
    mine = users["ph1"].get("/api/photos/items", params={"space": "personal"}).json()
    assert mine["total"] == 1, mine
    it = users["ph1"].get(f"/api/photos/item/{mine['items'][0]['id']}").json()
    assert it["taken"] == "2021-04-05 10:11:12" and it["camera"] == "Canon EOS R6" and it["path"] == "home/Photos/mine.jpg"
    # ph2 doesn't see ph1's photo, by any route
    assert users["ph2"].get("/api/photos/items", params={"space": "personal"}).json()["total"] == 0
    assert users["ph2"].get(f"/api/photos/thumb/{it['id']}").status_code == 404
    assert users["ph2"].get(f"/api/photos/original/{it['id']}").status_code == 404
    # administrators see shared folders, not others' own photos
    taken = [i["taken"] for i in admin.get("/api/photos/items", params={"limit": 1000}).json()["items"]]
    assert "2020-01-01 08:00:00" in taken and "2021-04-05 10:11:12" not in taken


def test_thumbnail_original_album_favorite(users):
    c = users["ph1"]
    iid = c.get("/api/photos/items", params={"space": "personal"}).json()["items"][0]["id"]
    r = c.get(f"/api/photos/thumb/{iid}")
    assert r.status_code == 200 and r.content[:4] == b"RIFF", r.text[:200]
    r = c.get(f"/api/photos/original/{iid}", params={"download": True})
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    aid = c.post("/api/photos/albums", json={"name": "Spring"}).json()["id"]
    assert c.post(f"/api/photos/albums/{aid}/items", json={"ids": [iid]}).json() == {"added": 1}
    assert c.get("/api/photos/items", params={"album": aid}).json()["total"] == 1
    assert users["ph2"].get("/api/photos/items", params={"album": aid}).status_code == 404
    c.post(f"/api/photos/fav/{iid}")
    assert c.get("/api/photos/items", params={"fav": True}).json()["items"][0]["fav"] is True


def test_cleanup(admin, users):
    for n in ("ph1", "ph2"):
        assert admin.delete(f"/api/users/{n}").status_code == 200
    admin.post("/api/files/delete", json={"paths": ["e2e/shared-photo.jpg"]})
