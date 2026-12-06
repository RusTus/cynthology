"""Wall display: the secret link, local network only, what Jellyfin is playing, the snapshot."""
import os

import pytest

os.environ["CYN_DEV"] = "1"

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import wall  # noqa: E402

REAL_START = wall.start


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
    out = [{k: v for k, v in x.items() if not k.startswith("_")} for x in wall.parse_jellyfin(s, show_users=False)]
    assert out == [{"title": "Pilot", "sub": "Some Show · S1E2", "kind": "Episode", "device": "Bedroom", "user": "",
                    "paused": True, "transcoding": True, "progress": 25.0}]
    assert wall.parse_jellyfin(s, show_users=True)[0]["user"] == "bob"


def test_local_network_only():
    cfg = {"lan_only": True}
    for ip in ("192.168.1.5", "10.0.0.2", "127.0.0.1", "100.100.1.1", "fd00::1", "::ffff:192.168.1.9"):
        assert wall.allowed(ip, cfg), ip
    for ip in ("8.8.8.8", "2001:4860:4860::8888", "", "garbage", "2001::1", "2002:c000:204::1", "198.18.0.1", "240.0.0.1"):
        assert not wall.allowed(ip, cfg), ip
    assert wall.allowed("8.8.8.8", {"lan_only": False})


def test_link_needed_and_settings(conf):
    r = wall.put_wall(wall.Wall(enabled=True, port=18090, title="FAGIN", jellyfin_key="secret-key"), user=None)
    assert r["path"].startswith("/?k=") and r["has_jellyfin_key"] and "jellyfin_key" not in r and "token" not in r
    assert oct(os.stat(conf / "wall.json").st_mode & 0o777) == "0o600"
    k = r["path"][4:]
    c = TestClient(wall.wall_app)                       # (the test client's address is "testclient": not local)
    assert c.get("/data", params={"k": k}).status_code == 403
    wall.put_wall(wall.Wall(enabled=True, port=18090, lan_only=False), user=None)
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
    wall.put_wall(wall.Wall(enabled=False, lan_only=False), user=None)
    assert c.get("/data", params={"k": k}).status_code == 404


def test_bad_settings(conf):
    for bad in ({"jellyfin_url": "file:///etc/passwd"}, {"jellyfin_url": "javascript:x"}):
        with pytest.raises(HTTPException):
            wall.put_wall(wall.Wall(**bad), user=None)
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
            wall.put_wall(wall.Wall(enabled=True, port=s.getsockname()[1]), user=None)
    finally:
        s.close()


def test_jellyfin_redirect_not_followed(conf):
    """The API key must not travel to wherever Jellyfin (or something pretending) redirects."""
    import http.server
    import threading
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            if self.path.startswith("/Sessions"):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"[]")

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    wall.DEV, dev = False, wall.DEV
    try:
        with pytest.raises(Exception):
            wall._jellyfin({"jellyfin_key": "KEY", "jellyfin_url": f"http://127.0.0.1:{srv.server_port}", "show_users": False})
    finally:
        wall.DEV = dev
        srv.server_close()
    assert [p for p, _ in seen] == ["/Sessions?activeWithinSeconds=120"]


def test_live_server_drops_idle_requests(conf, monkeypatch):
    """The real port: with the token it answers; a half-sent request is closed after about 10 s."""
    pytest.importorskip("uvicorn")
    import socket
    import time
    import urllib.request
    s0 = socket.socket()
    s0.bind(("127.0.0.1", 0))
    port = s0.getsockname()[1]
    s0.close()
    wall._save({**wall.DEFAULTS, "enabled": True, "port": port, "token": "tok"})
    monkeypatch.setenv("CYN_BIND", "127.0.0.1")
    REAL_START()
    try:
        for _ in range(50):
            try:
                assert urllib.request.urlopen(f"http://127.0.0.1:{port}/data?k=tok", timeout=3).status == 200
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the wall port never answered")
        c = socket.create_connection(("127.0.0.1", port))
        c.sendall(b"GET /data?k=tok HTTP/1.1\r\nHost: x\r\n")     # (never finished)
        c.settimeout(15)
        t = time.time()
        assert c.recv(100) == b"" and 8 < time.time() - t < 13
        c.close()
    finally:
        wall.stop()



def test_ratings_and_who_gets_stills():
    assert [wall.rating_level(r) for r in ("G", "TV-PG", "PG-13", "R", "TV-MA", "DE-12", "GB-15", "FSK-18", "", "weird")] == [0, 1, 2, 3, 3, 2, 3, 4, 9, 9]
    movie = {"_id": "m1", "kind": "Movie", "_user": "Bob", "_rating": "R"}
    cfg = {"frames": True, "frames_max_rating": "", "frames_hide_users": []}
    assert wall.frame_allowed(movie, cfg)
    assert not wall.frame_allowed(movie, {**cfg, "frames": False})                       # (off by default)
    assert not wall.frame_allowed(movie, {**cfg, "frames_max_rating": "pg13"})           # (above the limit)
    assert wall.frame_allowed({**movie, "_rating": "PG"}, {**cfg, "frames_max_rating": "pg13"})
    assert not wall.frame_allowed({**movie, "_rating": ""}, {**cfg, "frames_max_rating": "pg13"})   # (unrated: no still with a limit)
    assert not wall.frame_allowed(movie, {**cfg, "frames_hide_users": [" bob "]})        # (left out, any case)
    assert not wall.frame_allowed({**movie, "kind": "Audio"}, cfg)                       # (music: nothing to show)


def test_posters_and_stills_only_for_whats_playing(conf):
    s = [{"DeviceName": "TV", "UserName": "bob", "PlayState": {"PositionTicks": 6e9},
          "NowPlayingItem": {"Id": "ep9", "SeriesId": "show1", "Name": "Pilot", "Type": "Episode", "RunTimeTicks": 2e10,
                             "OfficialRating": "TV-14", "Path": "/media/video/Show/S01E01.mkv"}}]
    cfg = {**wall.DEFAULTS, "frames": True}
    out = wall.add_media(wall.parse_jellyfin(s, False), cfg)
    assert not any(k.startswith("_") for k in out[0])                 # (paths, ratings, user names never reach the page)
    assert out[0]["poster"].startswith("art/") and "?b=" in out[0]["frame"]
    poster_slot = out[0]["poster"][4:]
    assert wall._slots[poster_slot] == {"kind": "poster", "item": "show1"}               # (an episode shows its series' poster)
    assert wall.add_media(wall.parse_jellyfin(s, False), {**cfg, "frames": False, "posters": False})[0].keys().isdisjoint({"poster", "frame"})
    wall.put_wall(wall.Wall(enabled=True, port=18090, lan_only=False), user=None)
    k = wall.load()["token"]
    c = TestClient(wall.wall_app)
    j = c.get("/data", params={"k": k}).json()                        # (DEV sample: one movie, posters on by default)
    assert j["jellyfin"][0]["poster"] and "frame" not in j["jellyfin"][0]
    r = c.get("/" + j["jellyfin"][0]["poster"], params={"k": k})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert c.get("/" + j["jellyfin"][0]["poster"], params={"k": "nope"}).status_code == 404
    assert c.get("/art/" + "0" * 20, params={"k": k}).status_code == 404               # (nothing playing under that name)
    assert c.get("/art/..%2Fwall.json", params={"k": k}).status_code == 404
    wall.add_media([], cfg)                                           # (stopped playing: slot and picture forgotten)
    assert c.get("/" + j["jellyfin"][0]["poster"], params={"k": k}).status_code == 404 and not wall._imgs


def test_jellyfin_paths_map_to_the_nas(tmp_path, monkeypatch):
    from cynthology import apps
    (tmp_path / "compose.yaml").write_text("services:\n  jellyfin:\n    volumes:\n      - ./config:/config\n"
                                           "      - /volume1/video:/media/video:ro\n      - /volume2/music:/media/music:ro\n")
    monkeypatch.setattr(apps, "_app_dir", lambda app_id: str(tmp_path))
    assert wall._host_path("/media/video/Movies/A (2024)/a.mkv") == "/volume1/video/Movies/A (2024)/a.mkv"
    assert wall._host_path("/media/music/x.flac") == "/volume2/music/x.flac"
    assert wall._host_path("/media/videos/x.mkv") is None            # (not a mapped folder)
    assert wall._host_path("/media/video/../../etc/shadow") is None
    assert wall._host_path("/config/data/x") is None                 # (relative host side: not a share)


def test_still_taken_at_the_viewers_position(tmp_path):
    import shutil
    import subprocess
    import sys
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    pytest.importorskip("PIL")
    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=8:size=640x360:rate=5", str(v)], check=True)
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outs = []
    for at in ("1", "6"):
        fd = os.open(v, os.O_RDONLY)
        try:
            r = subprocess.run([sys.executable, "-m", "cynthology.thumbworker", "video", "320", str(fd), at], capture_output=True,
                               pass_fds=(fd,), cwd=backend, env={**os.environ, "PYTHONPATH": backend}, timeout=60)
        finally:
            os.close(fd)
        assert r.returncode == 0 and r.stdout[:4] == b"RIFF", r.stderr
        outs.append(r.stdout)
    assert outs[0] != outs[1]                                          # (a different moment, a different picture)


def test_recently_added_one_per_series():
    items = [{"Id": "e1", "SeriesId": "s1", "SeriesName": "Show", "Type": "Episode"},
             {"Id": "e2", "SeriesId": "s1", "SeriesName": "Show", "Type": "Episode"},
             {"Id": "m1", "Name": "Film", "Type": "Movie", "ProductionYear": 2025},
             {"Id": "m2", "Name": "", "Type": "Movie"}]
    out = wall.parse_recent(items)
    assert [(x["title"], x["sub"], x["_poster"]) for x in out] == [("Show", "new episode", "s1"), ("Film", "2025", "m1")]


def test_cameras_photos_recent_and_screen_settings(conf):
    wall.put_wall(wall.Wall(enabled=True, port=18090, lan_only=False, cameras=True, photo_frame=True, dim=True,
                            dim_from="22:30", dim_to="06:45"), user={"user": "admin", "admin": True})
    k = wall.load()["token"]
    c = TestClient(wall.wall_app)
    j = c.get("/data", params={"k": k}).json()
    assert [x["name"] for x in j["cameras"]] == ["Front door", "Garage"] and j["photos"] and j["recent"]
    assert j["screen"] == {"takeover": True, "dim": True, "dim_from": "22:30", "dim_to": "06:45"}
    assert set(j["graphs"]) == {"cpu", "mem", "temp", "rx", "tx"} and j["power"]["watts"]
    assert j["volumes"][0]["full_in_days"] == 163
    for url in (j["cameras"][0]["pic"], j["photos"][0]["pic"], j["recent"][0]["poster"]):
        r = c.get("/" + url, params={"k": k})
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/"), url
    wall.put_wall(wall.Wall(enabled=True, port=18090, lan_only=False), user={"user": "admin", "admin": True})
    assert c.get("/" + j["cameras"][0]["pic"], params={"k": k}).status_code == 404   # (switched off: gone at once)
    j = c.get("/data", params={"k": k}).json()
    assert j["cameras"] == [] and j["photos"] == []                              # (both off by default)
    with pytest.raises(Exception):
        wall.Wall(dim_from="25:00")


def test_albums_are_the_saving_admins_own(conf, monkeypatch):
    from cynthology import photos
    monkeypatch.setattr(photos, "albums", lambda user: [{"id": 7}] if user["user"] == "ann" else [{"id": 9}])
    ann, ben = {"user": "ann", "admin": True}, {"user": "ben", "admin": True}
    wall.put_wall(wall.Wall(photo_frame=True, photo_albums=[7]), user=ann)
    assert wall.load()["photo_owner"] == "ann"
    wall.put_wall(wall.Wall(photo_frame=True, photo_albums=[7], title="x"), user=ben)    # (albums unchanged: still ann's)
    assert wall.load()["photo_owner"] == "ann"
    with pytest.raises(HTTPException):
        wall.put_wall(wall.Wall(photo_frame=True, photo_albums=[7, 9]), user=ben)         # (ann's album isn't ben's to pick)
    wall.put_wall(wall.Wall(photo_frame=True, photo_albums=[9]), user=ben)
    assert wall.load()["photo_owner"] == "ben"
