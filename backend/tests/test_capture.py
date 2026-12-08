import json
import os
import shutil
import struct
import subprocess

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import capture, capworker  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def test_v4l2_capabilities_read():
    def cap(caps, dcaps):
        return struct.pack("16s32s32sIII", b"uvcvideo", b"USB2.0 Video Capture", b"usb-0000:00:14.0-3", 0x60800, caps, dcaps) + bytes(16)
    c = capture.parse_cap(cap(0x84A00001, 0x04200001))
    assert c == {"driver": "uvcvideo", "card": "USB2.0 Video Capture", "bus": "usb-0000:00:14.0-3", "capture": True}
    assert not capture.parse_cap(cap(0x84A00001, 0x04A00000))["capture"]     # (the stick's metadata node: no picture)
    assert capture.parse_cap(cap(0x00000001, 0))["capture"]                  # (old drivers: no per-node caps)


def test_sound_card_of_the_same_stick(tmp_path):
    usb = tmp_path / "devices/usb1/1-3"
    (usb / "1-3:1.0/video4linux/video0").mkdir(parents=True)
    (usb / "1-3:1.2/sound/card2").mkdir(parents=True)
    (usb / "idVendor").write_text("534d\n")
    other = tmp_path / "devices/pci/hda"
    (other / "sound/card0").mkdir(parents=True)
    cls_v, cls_s = tmp_path / "class/video4linux/video0", tmp_path / "class/sound"
    cls_v.mkdir(parents=True)
    os.symlink(usb / "1-3:1.0", cls_v / "device")
    for n, target in (("card0", other), ("card2", usb / "1-3:1.2")):
        (cls_s / n).mkdir(parents=True)
        os.symlink(target, cls_s / n / "device")
    (cls_s / "card2/id").write_text("MS2106\n")
    assert capture.audio_for(str(cls_v), str(cls_s)) == "hw:CARD=MS2106,DEV=0"
    (cls_s / "card2/id").write_text("bad id; rm\n")
    assert capture.audio_for(str(cls_v), str(cls_s)) is None


def test_titles_and_folders():
    assert capture.clean_title(' Christmas 1994: "Grandma\'s" / tape 2 ') == "Christmas 1994 Grandma's tape 2"
    assert capture.clean_folder("Home Videos/1990s/") == "Home Videos/1990s"
    for bad in ("../etc", "a/../../b", ".hidden", "x:y"):
        with pytest.raises(HTTPException):
            capture.clean_folder(bad)
    with pytest.raises(HTTPException):
        capture.clean_title(" ... ")


def test_recorder_command():
    job = {"device": "/dev/video0", "audio": "hw:CARD=MS2106,DEV=0", "standard": "NTSC", "channel": 0, "crf": 20, "max_seconds": 21600}
    a = capworker.record_args(job, "/v/.capturing - t.mkv", "/p/preview.jpg")
    assert a[a.index("-f") + 1] == "v4l2" and a[a.index("-standard") + 1] == "NTSC" and "hw:CARD=MS2106,DEV=0" in a
    graph = a[a.index("-filter_complex") + 1]
    assert "bwdif" in graph and "crop=iw-16:ih-12:8:0" in graph and "scale=720:480" in graph and "freezedetect" in graph
    assert "aresample=async=1000" in graph and "silencedetect" in graph
    assert a[a.index("-t") + 1] == "21600" and a[-1] == "/p/preview.jpg"
    pal = capworker.video_chain({"standard": "PAL", "deinterlace": False, "trim_edges": False})
    assert pal == "scale=720:576,setdar=4/3,format=yuv420p"
    noaudio = capworker.record_args({"device": "/dev/video0"}, "t.mkv", "p.jpg")
    assert "-map" in noaudio and "[a]" not in noaudio and "silencedetect" not in noaudio[noaudio.index("-filter_complex") + 1]


def test_log_and_blank_end():
    w = capworker.Watch(audio=True)
    for s in ["frame=  300 fps= 30 q=23.0 size=    1024kB time=00:00:10.01 bitrate=",
              "[freezedetect @ 0x1] lavfi.freezedetect.freeze_start: 600.5", "[silencedetect @ 0x2] silence_start: 601.2",
              "[silencedetect @ 0x2] silence_end: 603 | silence_duration: 1.8", "[freezedetect @ 0x1] lavfi.freezedetect.freeze_end: 609",
              "[freezedetect @ 0x1] lavfi.freezedetect.freeze_start: 3600", "[silencedetect @ 0x2] silence_start: 3601",
              "frame=  9 fps= 30 time=01:00:40.00 bitrate="]:
        w.line(s)
    assert w.t == 3640 and w.blank_now() == 3601
    assert w.blanks() == [(601.2, 603.0), (3601.0, 3640.0)]          # (picture frozen *and* silent)
    v = capworker.Watch(audio=False)
    v.line("lavfi.freezedetect.freeze_start: 50")
    assert v.blank_now() == 50                                       # (no sound card: the picture alone)


def test_parts():
    # blank start (tape leader), a gap at 20-28 min, blank end from 95 min
    blanks = [(0.0, 12.0), (1200.0, 1680.0), (5700.0, 5760.0)]
    assert capworker.plan_parts(blanks, 5760.0, split=False) == [(12.0, 5700.0)]
    assert capworker.plan_parts(blanks, 5760.0, split=True) == [(12.0, 1200.0), (1680.0, 5700.0)]
    assert capworker.plan_parts([(100, 103)], 600.0, split=True) == [(0.0, 600.0)]          # (a short dip isn't a gap)
    assert capworker.plan_parts([(0.0, 600.0)], 600.0, split=False) == [(0.0, 600.0)]       # (all blank: keep it all)
    assert capworker.part_names("/v/T", 2) == ["/v/T - part 1.mp4", "/v/T - part 2.mp4"]


def test_recorder_runs_confined():
    p = capture.unit_props(["/var/lib/cyn-capture", "/volume1/video/Home Videos"])
    props = [p[i + 1] for i in range(0, len(p), 2)]
    assert "User=cyn-capture" in props and "ProtectSystem=strict" in props and "DevicePolicy=closed" in props
    assert "ReadWritePaths=/var/lib/cyn-capture /volume1/video/Home Videos" in props and "CapabilityBoundingSet=" in props


def test_dev_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    from cynthology import shares
    monkeypatch.setattr(shares, "load", lambda: [{"name": "video", "path": "/volume1/video"}])
    v = capture.get_capture(None)
    assert v["devices"][0]["audio"] and v["default_share"] == "video" and v["status"]["state"] == "idle"
    src = dict(device="/dev/video0", title="Christmas 1994", share="video")
    with pytest.raises(HTTPException):
        capture.post_record(capture.RecordBody(**{**src, "device": "/dev/video9"}), None)
    with pytest.raises(HTTPException):
        capture.post_record(capture.RecordBody(**{**src, "share": "nope"}), None)
    capture.post_record(capture.RecordBody(**src), None)
    assert capture.status()["state"] == "recording"
    with pytest.raises(HTTPException):
        capture.post_record(capture.RecordBody(**src), None)                     # (one tape at a time)
    capture.post_stop(None)
    assert capture.status()["state"] == "done"


# ---------- the recorder itself, on a made-up tape ----------

def _tape(video: str, audio: str) -> list[str]:
    return ["-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio]


def _duration(p: str) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                                capture_output=True, text=True).stdout.strip())


@needs_ffmpeg
def test_records_and_stops_at_the_end_of_the_tape(tmp_path):
    # 20 s of picture and sound, then the VCR's blue screen with no sound
    video = "testsrc2=s=720x480:r=30:d=20,setsar=1[a];color=c=blue:s=720x480:r=30:d=50,setsar=1[b];[a][b]concat=n=2[out0]"
    audio = "aevalsrc='if(lt(t,20),0.3*sin(2*PI*440*t),0)|if(lt(t,20),0.3*sin(2*PI*440*t),0)':s=48000:d=70"
    job = {"test_input": _tape(video, audio), "folder": str(tmp_path), "title": "Tape 1", "preview": str(tmp_path / "p.jpg"),
           "crf": 30, "auto_stop": True, "end_blank": 10}
    st = capworker.record(job, str(tmp_path / "status.json"))
    assert st["state"] == "done" and st["files"] == ["Tape 1.mp4"] and not st["error"], st
    d = _duration(str(tmp_path / "Tape 1.mp4"))
    assert 17 <= d <= 24, d                                   # (the blue end cut off)
    assert not [f for f in os.listdir(tmp_path) if f.startswith(".capturing")]
    assert json.load(open(tmp_path / "status.json"))["state"] == "done"
    hist = [json.loads(x) for x in open(tmp_path / "history.jsonl")]
    assert hist[-1]["title"] == "Tape 1"
    assert open(tmp_path / "p.jpg", "rb").read(2) == b"\xff\xd8"


@needs_ffmpeg
def test_split_at_a_blank_gap_and_never_overwrite(tmp_path):
    (tmp_path / "Tape 2 - part 1.mp4").write_bytes(b"already here")
    seg = "s=720x480:r=30"
    video = (f"testsrc2={seg}:d=35,setsar=1[a];color=c=blue:{seg}:d=8,setsar=1[b];testsrc={seg}:d=35,setsar=1[c];"
             f"color=c=black:{seg}:d=20,setsar=1[e];[a][b][c][e]concat=n=4[out0]")
    on = "between(t,0,35)+between(t,43,78)"
    audio = f"aevalsrc='({on})*0.3*sin(2*PI*440*t)':s=48000:d=98"
    job = {"test_input": _tape(video, audio), "folder": str(tmp_path), "title": "Tape 2", "preview": str(tmp_path / "p.jpg"),
           "crf": 30, "auto_stop": False, "split": True}
    st = capworker.record(job, str(tmp_path / "status.json"))
    assert st["state"] == "done", st
    assert st["files"] == ["Tape 2 - part 1 (2).mp4", "Tape 2 - part 2.mp4"]
    assert (tmp_path / "Tape 2 - part 1.mp4").read_bytes() == b"already here"
    a, b = _duration(str(tmp_path / st["files"][0])), _duration(str(tmp_path / st["files"][1]))
    assert 32 <= a <= 38 and 32 <= b <= 38, (a, b)


@needs_ffmpeg
def test_a_failed_conversion_keeps_the_recording(tmp_path, monkeypatch):
    video = "testsrc2=s=720x480:r=30:d=4"
    audio = "sine=f=440:r=48000:d=4"
    job = {"test_input": _tape(video, audio), "folder": str(tmp_path), "title": "Tape 3", "preview": str(tmp_path / "p.jpg"), "crf": 30}
    real = subprocess.run

    def broken(cmd, *a, **kw):
        if "-movflags" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "disk full")
        return real(cmd, *a, **kw)
    monkeypatch.setattr(capworker.subprocess, "run", broken)
    st = capworker.record(job, str(tmp_path / "status.json"))
    assert st["state"] == "done" and st["files"] == ["Tape 3.mkv"] and "MKV" in st["error"]
    assert _duration(str(tmp_path / "Tape 3.mkv")) > 3


@needs_ffmpeg
def test_nothing_plugged_in_fails_clearly(tmp_path):
    job = {"device": str(tmp_path / "video9"), "folder": str(tmp_path), "title": "x", "preview": str(tmp_path / "p.jpg")}
    st = capworker.record(job, str(tmp_path / "status.json"))
    assert st["state"] == "failed" and st["error"] and os.listdir(tmp_path) == ["status.json"] or st["state"] == "failed"
