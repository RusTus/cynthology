"""Surveillance: the recorder's command, hidden passwords, retention."""
import os
import time

from cairnstone import surveillance
from cairnstone.camargs import ffmpeg_args


def test_ffmpeg_args_copy_and_segments():
    a = ffmpeg_args("rtsp://u:p@cam/s", "/v/surveillance/Door", "/run/cyn-surveillance/x")
    assert a[a.index("-rtsp_transport") + 1] == "tcp" and a[a.index("-c:v") + 1] == "copy"
    assert "/v/surveillance/Door/%Y-%m-%d/%H-%M-%S.mp4" in a and a[-1] == "/run/cyn-surveillance/x/live.jpg"
    assert "-rtsp_transport" not in ffmpeg_args("http://cam/x.ts", "/o", "/l")


def test_masked():
    assert surveillance.masked("rtsp://admin:SeCrEt@192.168.1.5:554/s") == "rtsp://admin:•••@192.168.1.5:554/s"
    assert surveillance.masked("rtsp://192.168.1.5/s") == "rtsp://192.168.1.5/s"


def test_retention(tmp_path, monkeypatch):
    folder = tmp_path / "Door"
    old, new = folder / "2020-01-01", folder / "2026-01-01"
    old.mkdir(parents=True)
    new.mkdir()
    (old / "00-00-00.mp4").write_bytes(b"x")
    os.utime(old / "00-00-00.mp4", (time.time() - 30 * 86400,) * 2)
    for i in range(3):
        (new / f"0{i}-00-00.mp4").write_bytes(b"x" * 1000)
        os.utime(new / f"0{i}-00-00.mp4", (time.time() - 3600 + i,) * 2)
    monkeypatch.setattr(surveillance, "_load", lambda: {"cameras": {"a1b2c3d4": {"folder": str(folder), "keep_days": 7, "max_gb": 0}}})
    surveillance.enforce()
    assert not old.exists() and len(list(new.iterdir())) == 3
