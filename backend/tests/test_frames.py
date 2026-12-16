import os
import shutil
import subprocess
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import auth, files, frames, preview, shares  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_how_many_and_the_command():
    assert frames.count(60, 25, 0, 0, 0) == 1500                     # every frame
    assert frames.count(60, 25, 8, 10, 5) == 40                      # 8 a second, 10s in, 5s of it
    assert frames.count(60, None, 0, 59, 0) == 30
    cmd = frames.command(5, 0, 2.5, 3, "png")
    assert cmd[cmd.index("-ss") + 1] == "2.500" and cmd.index("-ss") < cmd.index("-i") and cmd[cmd.index("-fd") + 1:cmd.index("-fd") + 4] == ["5", "-i", "fd:"]
    assert cmd[cmd.index("-t") + 1] == "3.000" and "passthrough" in cmd and cmd[-3:] == ["-vcodec", "png", "-"]
    cmd = frames.command(5, 8, 0, 0, "jpg")
    assert "-ss" not in cmd and "-t" not in cmd and cmd[cmd.index("-vf") + 1] == "fps=8" and "mjpeg" in cmd
    assert frames.frame_name(0, "png") == "frame_00001.png"


def test_pictures_are_split_off_the_pipe_whole():
    import zlib
    def png(payload):
        chunk = lambda k, d: len(d).to_bytes(4, "big") + k + d + zlib.crc32(k + d).to_bytes(4, "big")  # noqa: E731
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"x" * 13) + chunk(b"IDAT", payload) + chunk(b"IEND", b"")
    a, b = png(b"IEND\xaeB`\x82 inside the data"), png(b"two")
    buf = bytearray(a + b[:20])
    assert list(frames.split(buf, "png")) == [a] and bytes(buf) == b[:20]          # (the second hasn't all come yet)
    buf += b[20:]
    assert list(frames.split(buf, "png")) == [b] and not buf
    buf = bytearray(b"\xff\xd8one\xff\xd9\xff\xd8tw")
    assert list(frames.split(buf, "jpg")) == [b"\xff\xd8one\xff\xd9"] and bytes(buf) == b"\xff\xd8tw"


@needs_ffmpeg
def test_extracting_frames_into_a_new_folder(tmp_path, monkeypatch):
    root = tmp_path / "videos"
    root.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", str(root / "Trip.mp4")], check=True)
    (tmp_path / "ro").mkdir()
    shutil.copy(root / "Trip.mp4", tmp_path / "ro" / "x.mp4")
    sh = [{"name": "videos", "path": str(root), "read_users": ["alice"], "write_users": ["alice"]},
          {"name": "ro", "path": str(tmp_path / "ro"), "read_users": ["alice"], "write_users": []}]
    monkeypatch.setattr(shares, "load", lambda: sh)
    monkeypatch.setattr(auth, "_is_admin", lambda u: False)
    monkeypatch.setattr(files, "_matches", lambda u, lst: u in lst)
    monkeypatch.setattr(frames, "_jobs", {})
    app = FastAPI()
    app.include_router(frames.router)
    app.dependency_overrides[preview.FILES_USER] = lambda: {"user": "alice", "admin": False}
    c = TestClient(app)

    def wait(j):
        for _ in range(200):
            j = c.get(f"/api/frames/{j['id']}").json()
            if j["state"] != "working":
                return j
            time.sleep(0.05)
        raise AssertionError(j)

    j = c.post("/api/frames", json={"path": "/videos/Trip.mp4"}).json()
    assert j["total"] == 30
    j = wait(j)
    assert j["state"] == "done" and j["done"] == 30 and j["out"] == "/videos/Trip - frames (10 fps)"
    got = sorted(os.listdir(root / "Trip - frames (10 fps)"))
    assert len(got) == 30 and got[0] == "frame_00001.png" and got[-1] == "frame_00030.png"
    from PIL import Image
    assert Image.open(root / "Trip - frames (10 fps)" / "frame_00030.png").size == (160, 120)
    j = wait(c.post("/api/frames", json={"path": "/videos/Trip.mp4", "fps": 4, "start": 1, "length": 1, "fmt": "jpg"}).json())
    assert j["state"] == "done" and j["done"] == 4 and j["out"] == "/videos/Trip - frames (4 fps)"
    assert sorted(os.listdir(root / "Trip - frames (4 fps)"))[0] == "frame_00001.jpg"
    j = wait(c.post("/api/frames", json={"path": "/videos/Trip.mp4", "fps": 4, "length": 1}).json())
    assert j["out"] == "/videos/Trip - frames (4 fps) (2)"                                        # (never into the first)
    assert frames.fps_tag(29.97002997) == " (29.97 fps)" and frames.fps_tag(None) == ""
    assert c.post("/api/frames", json={"path": "/ro/x.mp4"}).status_code == 403
    assert c.post("/api/frames", json={"path": "/videos/Trip - frames/frame_00001.png"}).status_code == 415
    assert c.post("/api/frames", json={"path": "/videos/Trip.mp4", "start": 10}).status_code == 400


def test_natural_order_and_the_video_command():
    assert frames.video_name("Trip - frames (29.97 fps)") == "Trip - frames"
    assert frames.video_name("Trip - make it snow (frames, 8 fps)") == "Trip - make it snow"
    assert frames.video_name("Trip - make it snow (frames)") == "Trip - make it snow" and frames.video_name("Holiday") == "Holiday"
    names = ["frame_10.png", "frame_2.png", "Frame_1.png"]
    assert sorted(names, key=frames.natural_key) == ["Frame_1.png", "frame_2.png", "frame_10.png"]
    cmd = frames.video_args("png", 8, (641, 481), "/x/song.mp3", 12, "/out.mp4")
    assert cmd[cmd.index("-f") + 1] == "image2pipe" and cmd[cmd.index("-framerate") + 1] == "8" and cmd[cmd.index("-i") + 1] == "-"
    assert cmd[cmd.index("-ss") + 1] == "12" and "/x/song.mp3" in cmd and "-shortest" in cmd and "1:a:0?" in cmd
    assert "scale=640:480:force_original_aspect_ratio=decrease,pad=640:480" in cmd[cmd.index("-vf") + 1]
    cmd = frames.video_args("mjpeg", 24, None, None, 0, "/out.mp4")
    assert "-ss" not in cmd and "-shortest" not in cmd and cmd[cmd.index("-c:v") + 1] == "mjpeg" and cmd[-1] == "/out.mp4"


@needs_ffmpeg
def test_pictures_back_into_a_video(tmp_path, monkeypatch):
    from PIL import Image
    root = tmp_path / "videos"
    pics = root / "Trip - frames"
    pics.mkdir(parents=True)
    for i in range(1, 13):                                   # 12 pictures, numbered without zeros (2 before 10)
        Image.new("RGB", (160, 120) if i != 5 else (90, 200), (i * 20, 0, 0)).save(pics / f"frame_{i}.png")
    Image.new("RGB", (160, 120)).save(pics / "odd one.jpg")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=5", str(root / "song.mp3")], check=True)
    sh = [{"name": "videos", "path": str(root), "read_users": ["alice"], "write_users": ["alice"]}]
    monkeypatch.setattr(shares, "load", lambda: sh)
    monkeypatch.setattr(auth, "_is_admin", lambda u: False)
    monkeypatch.setattr(files, "_matches", lambda u, lst: u in lst)
    monkeypatch.setattr(frames, "_jobs", {})
    app = FastAPI()
    app.include_router(frames.router)
    app.dependency_overrides[preview.FILES_USER] = lambda: {"user": "alice", "admin": False}
    c = TestClient(app)

    def wait(j):
        for _ in range(400):
            j = c.get(f"/api/frames/{j['id']}").json()
            if j["state"] != "working":
                return j
            time.sleep(0.05)
        raise AssertionError(j)

    assert c.post("/api/frames/video", json={"paths": ["/videos/Trip - frames/frame_1.png", "/videos/Trip - frames/odd one.jpg"]}).status_code == 400
    assert c.post("/api/frames/video", json={"paths": ["/videos/song.mp3"]}).status_code == 415
    r = c.post("/api/frames/video", json={"folder": "/videos/Trip - frames"})
    assert r.status_code == 400                                                   # (the folder has a JPG in it too)
    (pics / "odd one.jpg").unlink()
    j = wait(c.post("/api/frames/video", json={"folder": "/videos/Trip - frames", "fps": 4, "sound": "/videos/song.mp3", "sound_start": 1}).json())
    assert j["state"] == "done" and j["done"] == 12 and j["result"] == "/videos/Trip - frames.mp4", j
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json",
                          str(root / "Trip - frames.mp4")], capture_output=True, text=True).stdout
    import json
    d = json.loads(out)
    v = [s for s in d["streams"] if s["codec_type"] == "video"][0]
    assert (v["width"], v["height"]) == (160, 120) and v["r_frame_rate"] == "4/1" and abs(float(d["format"]["duration"]) - 3) < 0.3
    assert any(s["codec_type"] == "audio" for s in d["streams"])
    j = wait(c.post("/api/frames/video", json={"paths": ["/videos/Trip - frames/frame_10.png", "/videos/Trip - frames/frame_2.png"], "fps": 1}).json())
    assert j["result"] == "/videos/Trip - frames (2).mp4"                         # (never over the first)
