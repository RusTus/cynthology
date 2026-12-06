"""Photos: the index (EXIF date, camera, position; videos), who sees what, albums, favorites, folders, links."""
import os
import shutil
import subprocess

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import files, photos, preview, shares  # noqa: E402

PIL = pytest.importorskip("PIL.Image")


def _jpeg(path, taken="2023:07:14 18:30:00", gps=True, model="Pixel 7", make="Google", size=(64, 48)):
    from PIL import Image
    img = Image.new("RGB", size, (200, 100, 50))
    ex = Image.Exif()
    ex[271], ex[272] = make, model
    ex.get_ifd(0x8769)[36867] = taken
    if gps:
        ex.get_ifd(0x8825).update({1: "N", 2: (52.0, 22.0, 12.0), 3: "E", 4: (4.0, 53.0, 0.0)})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "JPEG", exif=ex)


@pytest.fixture
def env(tmp_path, monkeypatch):
    photo, other, homes = tmp_path / "photo", tmp_path / "private", tmp_path / "homes"
    _jpeg(str(photo / "2023" / "beach.jpg"))
    _jpeg(str(photo / "cat.jpg"), taken="2024:01:02 09:00:00", gps=False, model="iPhone 15", make="Apple")
    _jpeg(str(other / "secret.jpg"))
    _jpeg(str(homes / "bob" / "Photos" / "mine.jpg"), taken="2025:05:05 05:05:05")
    _jpeg(str(homes / "eve" / "Photos" / "hers.jpg"), taken="2025:06:06 06:06:06")
    (photo / "notes.txt").write_text("not a photo")
    os.symlink("/etc", photo / "link-to-etc")
    os.symlink(str(other / "secret.jpg"), photo / "linked.jpg")
    sh = [{"name": "photo", "path": str(photo), "read_users": ["bob"], "write_users": []},
          {"name": "private", "path": str(other), "read_users": [], "write_users": []},
          {"name": "homes", "path": str(homes), "homes": True}]
    monkeypatch.setattr(shares, "load", lambda: sh)
    monkeypatch.setattr(photos, "DB", str(tmp_path / "p.db"))
    monkeypatch.setattr(photos, "CFG", str(tmp_path / "p.json"))
    monkeypatch.setattr(preview, "CACHE", str(tmp_path / "thumbs"))
    who = {"user": "bob", "admin": False}
    app = FastAPI()
    app.include_router(photos.router)
    app.dependency_overrides[photos.APP_USER] = lambda: dict(who)
    return TestClient(app), who, tmp_path


def test_index_reads_exif_and_skips_links(env):
    c, who, _ = env
    r = photos.update_index()
    assert r["total"] == 4                    # beach, cat, bob's, eve's (no links, no text, "private" not chosen)
    items = c.get("/api/photos/items").json()
    assert [i["taken"] for i in items["items"]] == ["2025-05-05 05:05:05", "2024-01-02 09:00:00", "2023-07-14 18:30:00"]
    beach = c.get(f"/api/photos/item/{items['items'][2]['id']}").json()
    assert beach["camera"] == "Google Pixel 7" and beach["path"] == "photo/2023/beach.jpg"
    assert abs(beach["lat"] - 52.37) < 0.01 and abs(beach["lon"] - 4.883) < 0.01
    assert beach["w"] == 64 and beach["h"] == 48
    cat = c.get(f"/api/photos/item/{items['items'][1]['id']}").json()
    assert cat["camera"] == "Apple iPhone 15" and cat["lat"] is None


def test_who_sees_what(env):
    c, who, _ = env
    photos.update_index()
    assert c.get("/api/photos/items", params={"space": "personal"}).json()["total"] == 1     # bob's own only
    who.update(user="eve")
    seen = c.get("/api/photos/items").json()
    assert seen["total"] == 1                     # eve: her own; "photo" isn't hers to open
    hidden = photos._db().execute("SELECT id FROM items WHERE space='s:photo'").fetchone()[0]
    assert c.get(f"/api/photos/item/{hidden}").status_code == 404
    assert c.get(f"/api/photos/thumb/{hidden}").status_code == 404
    assert c.get(f"/api/photos/original/{hidden}").status_code == 404
    who.update(user="root", admin=True)          # (administrators: shared folders, but not other people's own photos)
    taken = [i["taken"] for i in c.get("/api/photos/items").json()["items"]]
    assert "2025-05-05 05:05:05" not in taken and "2025-06-06 06:06:06" not in taken and len(taken) == 2


def test_thumb_original_and_albums(env):
    c, who, _ = env
    photos.update_index()
    ids = [i["id"] for i in c.get("/api/photos/items").json()["items"]]
    r = c.get(f"/api/photos/thumb/{ids[0]}")
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    r = c.get(f"/api/photos/original/{ids[0]}", params={"download": True})
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8" and "attachment" in r.headers["content-disposition"]
    aid = c.post("/api/photos/albums", json={"name": "Summer"}).json()["id"]
    assert c.post(f"/api/photos/albums/{aid}/items", json={"ids": ids + [99999]}).json() == {"added": 3}
    assert c.get("/api/photos/items", params={"album": aid}).json()["total"] == 3
    assert c.get("/api/photos/albums").json()[0]["count"] == 3
    c.post(f"/api/photos/albums/{aid}/remove", json={"ids": ids[:1]})
    assert c.get("/api/photos/items", params={"album": aid}).json()["total"] == 2
    c.post(f"/api/photos/fav/{ids[1]}")
    favs = c.get("/api/photos/items", params={"fav": True}).json()
    assert [i["id"] for i in favs["items"]] == [ids[1]] and favs["items"][0]["fav"]
    who.update(user="eve")                        # (someone else's album: not there)
    assert c.get("/api/photos/items", params={"album": aid}).status_code == 404
    assert c.post(f"/api/photos/albums/{aid}/items", json={"ids": ids}).status_code == 404


def test_folders_and_removal(env):
    c, who, tmp = env
    photos.update_index()
    f = {x["name"]: x for x in c.get("/api/photos/folders").json()}
    assert set(f) == {"Photos", "photo", "photo/2023"} and f["photo/2023"]["count"] == 1
    assert c.get("/api/photos/items", params={"folder": f["photo"]["key"]}).json()["total"] == 1
    os.remove(tmp / "photo" / "cat.jpg")
    assert photos.update_index()["removed"] == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_video_date_and_size(env):
    c, who, tmp = env
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=5", "-t", "1",
                    "-metadata", "creation_time=2022-03-04T05:06:07Z", str(tmp / "photo" / "clip.mp4")], check=True)
    photos.update_index()
    v = next(i for i in c.get("/api/photos/items").json()["items"] if i["kind"] == "video")
    assert v["w"] == 160 and v["h"] == 90 and v["duration"] == 1.0 and v["taken"].startswith("2022-03-0")


def test_thumbnails_made_ahead_of_time(env):
    c, who, tmp = env
    photos.update_index()
    full = str(tmp / "photo" / "cat.jpg")
    path = preview.cache_path(full, os.stat(full), 256)
    assert os.path.exists(path) and open(path, "rb").read(4) == b"RIFF"
    iid = photos._db().execute("SELECT id FROM items WHERE rel='cat.jpg'").fetchone()[0]
    assert c.get(f"/api/photos/thumb/{iid}").content == open(path, "rb").read()      # (served from that cache)


# ---------- places & people ----------

def test_places_offline_lookup():
    from cynthology import places
    assert places.lookup(52.3725, 4.8836)["city"] == "Amsterdam"
    assert places.lookup(48.8566, 2.3522)["city"] == "Paris"          # (not one of its districts)
    assert places.lookup(48.80, 2.13)["city"] == "Versailles"         # (not Paris, 15 km away)
    assert places.lookup(0, -150) is None                             # (the middle of the Pacific)
    assert places.lookup(None, None) is None


def test_places_in_index_and_filter(env):
    c, who, _ = env
    photos.update_index()
    pl = c.get("/api/photos/places").json()
    assert [(p["city"], p["country"], p["count"]) for p in pl] == [("Amsterdam", "The Netherlands", 2)]   # (the shared one + his own)
    assert c.get("/api/photos/items", params={"place": pl[0]["key"]}).json()["total"] == 2


def _fake_faces(monkeypatch):
    """Stand-in for OpenCV: who is in which photo, by file name."""
    import base64
    import numpy as np
    from cynthology import faces
    def vec(i):
        v = np.zeros(128, np.float32); v[i] = 1; v[i + 1] = 0.1
        return base64.b64encode((v / np.linalg.norm(v)).tobytes()).decode()
    who_in = {"beach.jpg": [0, 10], "cat.jpg": [0], "mine.jpg": [0, 0], "hers.jpg": [20]}
    real_ask = photos._Worker.ask
    def ask(self, kind, fd, timeout=60):
        if kind != "faces":
            return real_ask(self, kind, fd, timeout)
        name = os.path.basename(os.readlink(f"/proc/self/fd/{fd}"))
        return {"faces": [{"box": [0.1, 0.1, 0.2, 0.2], "score": 0.9, "emb": vec(p), "thumb": base64.b64encode(b"RIFFwebp").decode()}
                          for p in who_in.get(name, [])]}
    monkeypatch.setattr(photos._Worker, "ask", ask)
    monkeypatch.setattr(faces, "ready", lambda cfg: True)
    monkeypatch.setattr(faces, "SHOW_FROM", 1)


def test_people_grouped_per_scope_and_private(env, monkeypatch):
    c, who, _ = env
    _fake_faces(monkeypatch)
    photos.update_index()
    ppl = c.get("/api/photos/people").json()
    # bob: in the shared folder person 0 (beach + cat) and person 10; in his own Photos person 0 again - his own
    shared = sorted((p["count"], p["personal"]) for p in ppl)
    assert shared == [(1, False), (1, True), (2, False)], ppl
    mine = next(p for p in ppl if p["personal"])
    assert mine["editable"]
    assert c.get("/api/photos/items", params={"person": mine["id"]}).json()["total"] == 1
    # eve doesn't see bob's own people (nor the shared folder: she may not open it)
    who.update(user="eve")
    assert [p["personal"] for p in c.get("/api/photos/people").json()] == [True]
    assert c.get(f"/api/photos/items", params={"person": mine["id"]}).status_code == 404
    assert c.put(f"/api/photos/people/{mine['id']}", json={"name": "x"}).status_code == 404
    who.update(user="bob")
    # people in shared folders are named by administrators
    two = next(p for p in ppl if p["count"] == 2)
    assert c.put(f"/api/photos/people/{two['id']}", json={"name": "Alex"}).status_code == 403
    who.update(admin=True)
    assert c.put(f"/api/photos/people/{two['id']}", json={"name": "Alex"}).status_code == 200
    # a face picture only from a photo you may see
    assert c.get(f"/api/photos/face/{two['face']}").status_code == 200
    who.update(user="eve", admin=False)
    assert c.get(f"/api/photos/face/{two['face']}").status_code == 404


def test_people_merge_remove_and_turn_off(env, monkeypatch):
    c, who, _ = env
    _fake_faces(monkeypatch)
    who.update(admin=True)
    photos.update_index()
    ppl = [p for p in c.get("/api/photos/people").json() if not p["personal"]]
    a, b = sorted(ppl, key=lambda p: -p["count"])
    mine = next(p for p in c.get("/api/photos/people").json() if p["personal"])
    assert c.post(f"/api/photos/people/{a['id']}/merge", json={"into": mine["id"]}).status_code == 400   # (different scopes)
    c.put(f"/api/photos/people/{b['id']}", json={"name": "Sam"})
    assert c.post(f"/api/photos/people/{b['id']}/merge", json={"into": a["id"]}).status_code == 200
    merged = next(p for p in c.get("/api/photos/people").json() if p["id"] == a["id"])
    assert merged["name"] == "Sam" and merged["count"] == 2
    fs = c.get(f"/api/photos/people/{a['id']}/faces").json()
    assert len(fs) == 3
    c.post(f"/api/photos/people/{a['id']}/remove", json={"faces": [fs[0]["id"]]})
    assert len(c.get(f"/api/photos/people/{a['id']}/faces").json()) == 2
    photos.update_index()                                  # (a face taken out isn't put back)
    assert len(c.get(f"/api/photos/people/{a['id']}/faces").json()) == 2
    # hidden people
    c.put(f"/api/photos/people/{a['id']}", json={"hidden": True})
    assert a["id"] not in [p["id"] for p in c.get("/api/photos/people").json()]
    assert a["id"] in [p["id"] for p in c.get("/api/photos/people", params={"hidden": True}).json()]
    # turned off: every face and person is gone
    c.app.dependency_overrides[photos.require_admin] = lambda: dict(who)
    assert c.put("/api/photos/settings", json={"shares": ["photo"], "personal": True, "faces": True}).status_code == 200
    monkeypatch.setattr(__import__("cynthology.faces", fromlist=["x"]), "ready", lambda cfg: cfg.get("faces"))
    assert c.put("/api/photos/settings", json={"shares": ["photo"], "personal": True, "faces": False}).status_code == 200
    assert c.get("/api/photos/people", params={"hidden": True}).json() == []


def test_wall_photo_frame_never_shows_other_peoples_personal_photos(env):
    c, who, _ = env
    photos.update_index()
    db = photos._db()
    ids = {os.path.basename(rel): (iid, space) for iid, rel, space in db.execute("SELECT id, rel, space FROM items")}
    db.close()
    aid = c.post("/api/photos/albums", json={"name": "Wall"}).json()["id"]
    c.post(f"/api/photos/albums/{aid}/items", json={"ids": [ids["mine.jpg"][0], ids["cat.jpg"][0]]})
    got = {i for i, _ in photos.wall_items([aid], "bob", False)}
    assert got == {ids["mine.jpg"][0], ids["cat.jpg"][0]}                       # (the owner's album: own + shared photos)
    assert photos.wall_items([aid], "eve", False) == []                         # (someone else's album: nothing)
    day = {i for i, _ in photos.wall_items([], "bob", True, today="2026-07-14")}
    assert day == {ids["beach.jpg"][0]}                                         # (on this day: the shared folder only)
    assert photos.wall_items([], "bob", True, today="2026-06-06") == []         # (eve's personal photo of that day: never)
    assert photos.wall_items([], "bob", True, today="2023-07-14") == []         # (only earlier years)
    assert photos.wall_thumb(ids["mine.jpg"][0], "bob")[:4] == b"RIFF"
    for iid, owner in ((ids["hers.jpg"][0], "bob"), (ids["mine.jpg"][0], "eve"), (99999, "bob")):
        with pytest.raises(Exception) as e:
            photos.wall_thumb(iid, owner)
        assert getattr(e.value, "status_code", None) == 404
