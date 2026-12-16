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
    assert j["state"] == "done" and j["done"] == 30 and j["out"] == "/videos/Trip - frames"
    got = sorted(os.listdir(root / "Trip - frames"))
    assert len(got) == 30 and got[0] == "frame_00001.png" and got[-1] == "frame_00030.png"
    from PIL import Image
    assert Image.open(root / "Trip - frames" / "frame_00030.png").size == (160, 120)
    j = wait(c.post("/api/frames", json={"path": "/videos/Trip.mp4", "fps": 4, "start": 1, "length": 1, "fmt": "jpg"}).json())
    assert j["state"] == "done" and j["done"] == 4 and j["out"] == "/videos/Trip - frames (2)"            # (never into the first)
    assert sorted(os.listdir(root / "Trip - frames (2)"))[0] == "frame_00001.jpg"
    assert c.post("/api/frames", json={"path": "/ro/x.mp4"}).status_code == 403
    assert c.post("/api/frames", json={"path": "/videos/Trip - frames/frame_00001.png"}).status_code == 415
    assert c.post("/api/frames", json={"path": "/videos/Trip.mp4", "start": 10}).status_code == 400
