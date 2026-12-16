import io
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from cairnstone import preview  # noqa: E402


def test_kinds():
    assert preview.kind_of("a/IMG_0001.HEIC") == "image" and preview.kind_of("x.mkv") == "video"
    assert preview.kind_of("doc.pdf") == "pdf" and preview.kind_of("song.flac") == "audio"
    assert preview.kind_of("notes.md") == "text" and preview.kind_of("archive.zip") is None


def test_image_thumbnail_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "CACHE", str(tmp_path / "cache"))
    src = tmp_path / "photo.jpg"
    Image.new("RGB", (3000, 2000), (200, 30, 30)).save(src, "JPEG")
    data = preview.make_thumb(str(src), 256)
    im = Image.open(io.BytesIO(data))
    assert im.format == "WEBP" and max(im.size) == 256
    assert preview.make_thumb(str(src), 256) == data                         # from the cache
    assert sum(len(f) for _, _, f in os.walk(tmp_path / "cache")) == 1


def test_bad_file_gives_clean_error(tmp_path, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(preview, "CACHE", str(tmp_path / "cache"))
    src = tmp_path / "broken.jpg"
    src.write_bytes(b"not an image at all")
    with pytest.raises(HTTPException) as e:
        preview.make_thumb(str(src), 256)
    assert e.value.status_code == 422


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_video_thumbnail(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(preview, "CACHE", str(tmp_path / "cache"))
    src = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=4:size=640x360:rate=10",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    im = Image.open(io.BytesIO(preview.make_thumb(str(src), 256)))
    assert im.size[0] == 256


@pytest.mark.skipif(not __import__("shutil").which("pdftoppm"), reason="poppler not installed")
def test_pdf_thumbnail(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "CACHE", str(tmp_path / "cache"))
    src = tmp_path / "doc.pdf"
    Image.new("RGB", (595, 842), "white").save(src, "PDF")
    im = Image.open(io.BytesIO(preview.make_thumb(str(src), 256)))
    assert max(im.size) == 256


def test_videos_the_browser_cant_play_are_converted():
    from cairnstone.preview import needs_transcode, tc_command
    assert needs_transcode(".avi", {"vcodec": "msmpeg4v2"})                       # (old game capture)
    assert needs_transcode(".mkv", {"vcodec": "h264", "acodec": "aac"})           # (container)
    assert needs_transcode(".mp4", {"vcodec": "hevc", "acodec": "aac"})           # (codec)
    assert needs_transcode(".mp4", {"vcodec": "h264", "acodec": "ac3"})           # (sound)
    assert not needs_transcode(".mp4", {"vcodec": "h264", "acodec": "aac"})
    assert not needs_transcode(".mp3", {"acodec": "mp3"})
    cmd = tc_command(5, {"vcodec": "msmpeg4v2", "pix_fmt": "yuv420p"}, 30)
    assert cmd[cmd.index("-ss") + 1] == "30.00" and "libx264" in cmd and "-c:a" not in cmd   # (no sound track: none added)
    assert cmd[cmd.index("-fd") + 1:cmd.index("-fd") + 4] == ["5", "-i", "fd:"] and cmd.index("-ss") < cmd.index("-i")
    assert cmd[-3:] == ["-f", "mp4", "pipe:1"] and "frag_keyframe" in cmd[cmd.index("-movflags") + 1]
    cmd = tc_command(5, {"vcodec": "h264", "pix_fmt": "yuv420p", "acodec": "ac3"}, 0)
    assert "-ss" not in cmd and cmd[cmd.index("-c:v") + 1] == "copy" and cmd[cmd.index("-c:a") + 1] == "aac"


def test_conversion_works_for_an_account_that_cant_read_the_file(tmp_path):
    """On the NAS ffmpeg runs as cyn-thumb, which can't open the user's file by name - only use the open one."""
    import shutil
    import subprocess
    import pytest
    from cairnstone.preview import tc_command
    if os.geteuid() != 0 or not shutil.which("ffmpeg") or not shutil.which("setpriv"):
        pytest.skip("needs root, ffmpeg and setpriv")
    src = tmp_path / "old.avi"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=4:size=160x120",
                    "-c:v", "msmpeg4v2", str(src)], check=True)
    os.chmod(src, 0o600)
    os.chmod(tmp_path, 0o755)
    fd = os.open(src, os.O_RDONLY)
    try:
        r = subprocess.run(["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", "--"] +
                           tc_command(fd, {"vcodec": "msmpeg4v2", "pix_fmt": "yuv420p"}, 2), capture_output=True,
                           pass_fds=(fd,), timeout=60)
    finally:
        os.close(fd)
    assert r.returncode == 0 and len(r.stdout) > 1000, r.stderr[-300:]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_a_screenshot_from_the_video_player(tmp_path, monkeypatch):
    import subprocess
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from cairnstone import auth, files, shares
    root = tmp_path / "videos"
    root.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=25",
                    "-pix_fmt", "yuv420p", str(root / "Camping.mp4")], check=True)
    (tmp_path / "ro").mkdir()
    (tmp_path / "ro" / "x.mp4").write_bytes((root / "Camping.mp4").read_bytes())
    sh = [{"name": "videos", "path": str(root), "read_users": ["alice"], "write_users": ["alice"]},
          {"name": "ro", "path": str(tmp_path / "ro"), "read_users": ["alice"], "write_users": []}]
    monkeypatch.setattr(shares, "load", lambda: sh)
    monkeypatch.setattr(auth, "_is_admin", lambda u: False)
    monkeypatch.setattr(files, "_matches", lambda u, lst: u in lst)
    app = FastAPI()
    app.include_router(preview.router)
    app.dependency_overrides[preview.FILES_USER] = lambda: {"user": "alice", "admin": False}
    c = TestClient(app)
    assert preview.probe(str(root), str(root / "Camping.mp4"))["fps"] == 25
    r = c.post("/api/preview/frame", json={"path": "/videos/Camping.mp4", "t": 85.4 - 83})     # 2.4s in
    assert r.status_code == 200 and r.json()["name"] == "Camping - 0m02.40s.png"
    im = Image.open(root / "Camping - 0m02.40s.png")
    assert im.size == (320, 240)                                                              # full size, not the player's
    assert c.post("/api/preview/frame", json={"path": "/videos/Camping.mp4", "t": 2.4}).json()["name"] == "Camping - 0m02.40s (2).png"
    assert preview.frame_name("Trip", 85.4) == "Trip - 1m25.40s.png"
    assert c.post("/api/preview/frame", json={"path": "/ro/x.mp4", "t": 1}).status_code == 403          # can't write there
    assert c.post("/api/preview/frame", json={"path": "/videos/Camping - 0m02.40s.png", "t": 1}).status_code == 415


def test_what_a_video_is_made_of():
    data = {"streams": [{"codec_type": "video", "codec_name": "h264", "profile": "High", "width": 1920, "height": 1080,
                         "avg_frame_rate": "30000/1001", "field_order": "progressive", "bit_rate": "8000000", "display_aspect_ratio": "16:9"},
                        {"codec_type": "audio", "codec_name": "aac", "channels": 2, "channel_layout": "stereo", "sample_rate": "48000", "bit_rate": "192000"},
                        {"codec_type": "audio", "codec_name": "ac3", "channels": 6},
                        {"codec_type": "subtitle", "codec_name": "subrip"}],
            "format": {"duration": "61.5", "format_long_name": "QuickTime / MOV", "bit_rate": "8300000"}}
    i = preview.media_info(data)
    assert (i["vcodec"], i["vprofile"], i["width"], i["height"], i["fps"], i["aspect"]) == ("h264", "High", 1920, 1080, 29.97, "16:9")
    assert (i["acodec"], i["channels"], i["sample_rate"], i["abitrate"], i["audio_tracks"], i["subtitle_tracks"]) == ("aac", 2, 48000, 192000, 2, 1)
    assert i["duration"] == 61.5 and i["container"] == "QuickTime / MOV" and i["bitrate"] == 8300000
    assert preview.media_info({})["duration"] is None
