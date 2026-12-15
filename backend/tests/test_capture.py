import json
import os
import shutil
import struct
import subprocess

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import capture, capworker  # noqa: E402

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
    assert 'ReadWritePaths="/var/lib/cyn-capture" "/volume1/video/Home Videos"' in props and "CapabilityBoundingSet=" in props


def test_dev_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    from cairnstone import shares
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
    assert not (tmp_path / "p.jpg").exists()                 # (the last picture of the tape isn't kept)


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


# ---------- the clean-up (enhance) ----------

def test_idet_report_read():
    assert capworker.parse_idet("[Parsed_idet_0] Multi frame detection: TFF:   812 BFF:     0 Progressive:    20 Undetermined: 8") == "tff"
    assert capworker.parse_idet("Multi frame detection: TFF: 3 BFF: 400 Progressive: 2 Undetermined: 1") == "bff"
    assert capworker.parse_idet("Multi frame detection: TFF: 2 BFF: 1 Progressive: 800 Undetermined: 1") is None
    assert capworker.parse_idet("Multi frame detection: TFF: 68 BFF: 48 Progressive: 19 Undetermined: 0") is None
    assert capworker.parse_idet("nothing") is None


def test_cleanup_runs_in_the_background_without_devices():
    p = capture.unit_props(["/var/lib/cyn-capture", "/volume1/video/Home Videos"], devices=False)
    assert "DevicePolicy=closed" in p and not [x for x in p if x.startswith("DeviceAllow")]
    assert "Nice=15" in p and "CPUWeight=20" in p and "SupplementaryGroups=video audio" not in p


def _interlaced_tape(path, seconds=8):
    # shaky, noisy, interlaced (both fields of every frame, like a capture stick's), with hiss
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s=720x480:r=60000/1001:d={seconds},crop=704:470:'8+4*sin(t*9)':'5+3*cos(t*7)',scale=720:480,"
                    "noise=alls=12:allf=t,tinterlace=mode=interleave_top,setfield=tff",
                    "-f", "lavfi", "-i", f"sine=f=440:r=48000:d={seconds}",
                    "-c:v", "libx264", "-flags", "+ildct+ilme", "-crf", "24", "-c:a", "aac", "-shortest", str(path)], check=True)


def _rate(p) -> str:
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", str(p)],
                          capture_output=True, text=True).stdout.strip()


@needs_ffmpeg
def test_cleanup_makes_smooth_video_and_keeps_the_original(tmp_path):
    folder = tmp_path / "Home Videos"
    folder.mkdir()
    src = folder / "Tape 4.mp4"
    _interlaced_tape(src)
    before = src.read_bytes()
    st = capworker.enhance({"src": str(src), "title": "Tape 4", "height": 480, "trim_edges": True, "crf": 26}, str(tmp_path / "enhance.json"))
    assert st["state"] == "done" and st["smooth"], st
    assert _rate(src) == "60000/1001"                                         # (both fields: twice the frames)
    assert abs(_duration(str(src)) - 8) < 1
    assert (folder / "Originals" / "Tape 4.mp4").read_bytes() == before          # untouched
    assert (folder / "Originals" / ".ignore").exists()                          # (Jellyfin doesn't list it twice)
    assert not [f for f in os.listdir(folder) if f.startswith(".enhancing")]
    assert not (tmp_path / "steady.trf").exists()
    assert json.loads(open(tmp_path / "enhance-history.jsonl").read().splitlines()[-1])["state"] == "done"


@needs_ffmpeg
def test_cleanup_of_a_progressive_video_keeps_its_frame_rate(tmp_path):
    src = tmp_path / "Old clip.avi"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x480:r=30:d=5", "-c:v", "mpeg4", "-q:v", "5", str(src)], check=True)
    st = capworker.enhance({"src": str(src), "crf": 28}, str(tmp_path / "enhance.json"))
    assert st["state"] == "done" and not st["smooth"], st
    assert (tmp_path / "Old clip.mp4").exists() and (tmp_path / "Originals" / "Old clip.avi").exists() and not src.exists()
    assert _rate(tmp_path / "Old clip.mp4") == "30/1"


@needs_ffmpeg
def test_a_failed_cleanup_changes_nothing(tmp_path, monkeypatch):
    src = tmp_path / "Tape 5.mp4"
    _interlaced_tape(src, 3)
    before = src.read_bytes()
    monkeypatch.setattr(capworker, "DENOISE", "nosuchfilter")
    st = capworker.enhance({"src": str(src)}, str(tmp_path / "enhance.json"))
    assert st["state"] == "failed" and st["error"]
    assert src.read_bytes() == before and sorted(os.listdir(tmp_path)) == ["Tape 5.mp4", "enhance-history.jsonl", "enhance.json"]


@needs_ffmpeg
def test_a_stopped_cleanup_changes_nothing(tmp_path):
    import threading
    src = tmp_path / "Tape 6.mp4"
    _interlaced_tape(src, 3)
    before = src.read_bytes()
    ev = threading.Event()
    ev.set()
    st = capworker.enhance({"src": str(src)}, str(tmp_path / "enhance.json"), cancel=ev)
    assert st["state"] == "cancelled" and src.read_bytes() == before and not (tmp_path / "Originals").exists()


@needs_ffmpeg
def test_recording_with_cleanup_queues_the_tape(tmp_path):
    job = {"test_input": _tape("testsrc2=s=720x480:r=30:d=4", "sine=f=440:r=48000:d=4"), "folder": str(tmp_path),
           "title": "Tape 7", "preview": str(tmp_path / "p.jpg"), "crf": 30, "enhance": True, "folder_label": "video / Home Videos"}
    assert "+ildct+ilme" in capworker.record_args(job, "x.mkv", "p.jpg")
    st = capworker.record(job, str(tmp_path / "status.json"))
    assert st["state"] == "done" and st["queued"] == 1, st
    (item,) = [json.load(open(tmp_path / "queue" / n)) for n in os.listdir(tmp_path / "queue")]
    assert item["src"] == str(tmp_path / "Tape 7.mp4") and item["height"] == 480 and item["source"] == "tape"


def test_queue_moves_one_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    monkeypatch.setattr(capture, "DEV", False)
    monkeypatch.setattr(capture, "_active", lambda unit: False)
    started = []
    monkeypatch.setattr(capture, "_start", lambda unit, mode, job, rw, path=None: started.append((unit, mode, job, rw, path)))
    q = tmp_path / "queue"
    q.mkdir()
    vid = tmp_path / "v" / "a.mp4"
    vid.parent.mkdir()
    vid.write_bytes(b"x")
    (q / "1.json").write_text(json.dumps({"src": str(tmp_path / "gone.mp4"), "title": "gone"}))
    (q / "2.json").write_text(json.dumps({"src": str(vid), "title": "a"}))
    (q / "3.json").write_text(json.dumps({"src": str(vid), "title": "b"}))
    capture.pump()
    assert not (q / "1.json").exists()                                    # (the video went away: off the list)
    assert len(started) == 1 and started[0][1] == "enhance" and started[0][3] == [str(tmp_path), str(vid.parent)]
    assert started[0][2]["tries"] == 1
    assert json.loads(open(tmp_path / "enhance-history.jsonl").read())["state"] == "failed"
    started.clear()
    monkeypatch.setattr(capture, "_active", lambda unit: unit == capture.UNIT)    # a tape is being recorded
    capture.pump()
    assert not started
    monkeypatch.setattr(capture, "_active", lambda unit: False)
    (q / "2.json").write_text(json.dumps({"src": str(vid), "title": "a", "tries": capture.MAX_TRIES}))
    capture.pump()                                                         # (kept failing: dropped, next one)
    assert not (q / "2.json").exists() and started[0][2]["title"] == "b"


def test_enhance_from_file_station(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    from cairnstone import files
    vid = tmp_path / "share" / "Tapes" / "Wedding.mp4"
    vid.parent.mkdir(parents=True)
    vid.write_bytes(b"x")
    (tmp_path / "share" / "notes.txt").write_text("x")
    monkeypatch.setattr(files, "resolve", lambda user, path, write=False, entry=False: ({}, str(tmp_path / "share" / path.split("/", 1)[1])))
    monkeypatch.setattr(capture, "pump", lambda: None)
    admin = {"user": "admin", "admin": True}
    with pytest.raises(HTTPException):
        capture.post_enhance(capture.EnhanceBody(path="video/notes.txt"), admin)
    assert capture.post_enhance(capture.EnhanceBody(path="video/Tapes/Wedding.mp4"), admin)["ok"]
    assert capture.post_enhance(capture.EnhanceBody(path="video/Tapes/Wedding.mp4"), admin).get("already")
    en = capture.enhance_state()
    assert en["current"]["title"] == "Wedding" and en["current"]["folder_label"] == "video/Tapes"
    capture.delete_enhance("current", None)
    with pytest.raises(HTTPException):
        capture.delete_enhance("../x", None)


# ---------- chapters, subtitles, "what was said" ----------

def test_chapters_from_the_strongest_cuts():
    lines = ["[scdet @ 0x1] lavfi.scd.score: 21.4, lavfi.scd.time: 130.2", "lavfi.scd.score: 9.0, lavfi.scd.time: 300",
             "lavfi.scd.score: 30.0, lavfi.scd.time: 160", "lavfi.scd.score: 15.5, lavfi.scd.time: 400.5",
             "lavfi.scd.score: 40.0, lavfi.scd.time: 20"]
    sc = capworker.parse_scenes(lines)
    assert sc[0] == (130.2, 21.4)
    # 160 (strongest) wins over 130.2 (too close); 300 is too weak; 20 is too close to the start
    assert capworker.plan_chapters(sc, 600) == [0.0, 160.0, 400.5]
    assert capworker.plan_chapters([], 600) == []
    meta = capworker.chapters_meta([0.0, 160.0], 300)
    assert "START=160000\nEND=300000\ntitle=Scene 2" in meta and meta.startswith(";FFMETADATA1")


def test_subtitles_read_written_and_tidied():
    srt = ("1\r\n00:00:01,000 --> 00:00:02,500\r\nOkay everybody,\r\nsay cheese!\r\n\r\n2\n00:01:00,000 --> 00:01:03,000\nThanks for watching!\n\n"
           "3\n00:01:05,000 --> 00:01:06,000\nyou\n\n4\n01:02:03,250 --> 01:02:04,000\nThe fishing trip.\n\n"
           "5\n01:02:04,500 --> 01:02:05,000\nThe fishing trip.\n")
    cues = capworker.parse_srt(srt)
    assert cues[0] == (1.0, 2.5, "Okay everybody, say cheese!") and len(cues) == 5
    clean = capworker.clean_cues(cues)
    assert [c[2] for c in clean] == ["Okay everybody, say cheese!", "The fishing trip."]
    out = capworker.write_srt(clean)
    assert "2\n01:02:03,250 --> 01:02:04,000\nThe fishing trip.\n" in out and capworker.parse_srt(out) == clean
    assert capworker.to_vtt(clean).startswith("WEBVTT\n\n00:00:01.000 --> 00:00:02.500\n")


def _fake_speech_app():
    """A stand-in for the Speech to text app: answers /asr with subtitles (and one made-up line it 'hears' in silence)."""
    import http.server
    import threading
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got["path"] = self.path
            got.setdefault("paths", []).append(self.path)
            got["size"] = len(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/detect-language"):
                body = json.dumps({"detected_language": "russian", "language_code": got.get("lang", "ru")}).encode()
            elif "task=translate" in self.path:
                body = b"1\n00:00:00,500 --> 00:00:02,000\nHappy birthday to you!\n\n"
            else:
                body = ("1\n00:00:00,500 --> 00:00:02,000\nHappy birthday to you!\n\n"
                        "2\n00:00:05,000 --> 00:00:06,000\nThanks for watching!\n\n").encode()
            if self.path.startswith("/asr") and "language=ru" in self.path and "task=transcribe" in self.path:
                body = "1\n00:00:00,500 --> 00:00:02,000\nС днём рождения!\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, got


@needs_ffmpeg
def test_cleanup_adds_chapters_and_subtitles(tmp_path):
    src = tmp_path / "Party.mp4"
    seg = "s=320x240:r=30:d=4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2={seg}[a];color=c=red:{seg}[b];smptebars={seg}[c];[a][b][c]concat=n=3[out0]",
                    "-f", "lavfi", "-i", "sine=f=440:r=48000:d=12", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)], check=True)
    old = tmp_path / "Party.srt"
    old.write_text("1\n00:00:00,000 --> 00:00:01,000\nan older one\n")
    srv, got = _fake_speech_app()
    try:
        item = {"src": str(src), "crf": 30, "chapter_min": 3, "asr_url": f"http://127.0.0.1:{srv.server_port}", "share_dir": "video/Tapes"}
        st = capworker.enhance(item, str(tmp_path / "enhance.json"))
    finally:
        srv.shutdown()
    assert st["state"] == "done" and st["chapters"] == 3 and st["said"] == 1 and not st.get("subs_error"), st
    assert "output=srt" in got["path"] and "vad_filter=true" in got["path"] and got["size"] > 1000
    ch = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(src)], capture_output=True, text=True).stdout)["chapters"]
    assert [c["tags"]["title"] for c in ch] == ["Scene 1", "Scene 2", "Scene 3"] and abs(float(ch[1]["start_time"]) - 4) < 0.6
    assert capworker.parse_srt(old.read_text()) == [(0.5, 2.0, "Happy birthday to you!")]          # (the made-up line is gone)
    assert (tmp_path / "Originals" / "Party.srt").read_text().endswith("an older one\n")            # (the older one: kept)
    assert st["path"] == "video/Tapes/Party.mp4"
    assert not (tmp_path / "chapters.txt").exists() and not (tmp_path / "speech.mp3").exists()


@needs_ffmpeg
def test_no_speech_app_still_cleans_up(tmp_path):
    src = tmp_path / "Quiet.mp4"
    _interlaced_tape(src, 3)
    st = capworker.enhance({"src": str(src), "crf": 30, "asr_url": "http://127.0.0.1:9"}, str(tmp_path / "enhance.json"))
    assert st["state"] == "done" and st.get("subs_error") and not (tmp_path / "Quiet.srt").exists()


def test_search_what_was_said(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    monkeypatch.setattr(capture, "DEV", False)
    a = tmp_path / "a.srt"
    a.write_text(capworker.write_srt([(10, 12, "Grandpa, tell them about the fishing trip."), (1312.5, 1315, "Happy birthday!")]))
    with open(tmp_path / "enhance-history.jsonl", "w") as f:
        for x in ({"title": "Birthday 1991", "state": "done", "subs": str(a), "path": "video/Birthday 1991.mp4"},
                  {"title": "Gone", "state": "done", "subs": str(tmp_path / "gone.srt")},
                  {"title": "Sneaky", "state": "done", "subs": "/etc/passwd"},
                  {"title": "Birthday 1991", "state": "done", "subs": str(a), "path": "video/Birthday 1991.mp4"}):
            f.write(json.dumps(x) + "\n")
    r = capture.search_said("FISHING grandpa")
    assert r == [{"title": "Birthday 1991", "path": "video/Birthday 1991.mp4", "t": 10.0,
                  "text": "Grandpa, tell them about the fishing trip.", "folder_label": ""}]
    assert capture.search_said("root") == [] and capture.search_said("  ") == []
    assert capture.search_said("birthday")[0]["t"] == 1312.5


# ---------- nothing left lying about ----------

def test_a_recorder_that_died_leaves_the_tape_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path / "home"))
    monkeypatch.setattr(capture, "DEV", False)
    monkeypatch.setattr(capture, "_active", lambda unit: False)
    home, share = tmp_path / "home", tmp_path / "share"
    home.mkdir()
    share.mkdir()
    (home / "job.json").write_text(json.dumps({"folder": str(share), "title": "Tape 9"}))
    (home / "status.json").write_text(json.dumps({"state": "recording", "title": "Tape 9"}))
    (share / ".capturing - Tape 9.mkv").write_bytes(b"x" * (2 << 20))
    (share / "Tape 9.mp4.part").write_bytes(b"x")
    (share / "Tape 9 (unfinished).mkv").write_bytes(b"older")                 # (never overwritten)
    st = capture.status()
    assert st["state"] == "failed" and "kept as Tape 9 (unfinished) (2).mkv" in st["error"]
    assert sorted(os.listdir(share)) == ["Tape 9 (unfinished) (2).mkv", "Tape 9 (unfinished).mkv"]
    assert capture.status()["state"] == "failed" and len(os.listdir(share)) == 2     # (once)
    # nothing worth keeping: gone
    (home / "status.json").write_text(json.dumps({"state": "finishing", "title": "Tape 9"}))
    (share / ".capturing - Tape 9.mkv").write_bytes(b"x" * 100)
    assert "kept as" not in capture.status()["error"]
    assert not (share / ".capturing - Tape 9.mkv").exists()
    # (a link in its place is left alone)
    (home / "status.json").write_text(json.dumps({"state": "recording", "title": "Tape 9"}))
    os.symlink("/etc/passwd", share / ".capturing - Tape 9.mkv")
    capture.status()
    assert os.path.islink(share / ".capturing - Tape 9.mkv")


def test_working_files_are_tidied(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    monkeypatch.setattr(capture, "DEV", False)
    monkeypatch.setattr(capture, "_active", lambda unit: False)
    monkeypatch.setattr(capture, "_start", lambda *a, **k: None)
    for n in capture.SCRATCH:
        (tmp_path / n).write_bytes(b"x")
    vid = tmp_path / "v" / "Tape 4.mp4"
    vid.parent.mkdir()
    vid.write_bytes(b"x")
    half = vid.parent / ".enhancing - Tape 4.mp4"
    half.write_bytes(b"half a copy")
    (tmp_path / "queue").mkdir()
    (tmp_path / "queue" / "1.json").write_text(json.dumps({"src": str(vid), "title": "Tape 4"}))
    capture.pump()                     # (the clean-up of it had stopped halfway: starts again from scratch)
    assert not [n for n in capture.SCRATCH if (tmp_path / n).exists()]
    assert not half.exists() and vid.exists()
    # the picture stays while a preview is on
    (tmp_path / "preview.jpg").write_bytes(b"x")
    monkeypatch.setattr(capture, "_active", lambda unit: unit == capture.PREVIEW_UNIT)
    capture.tidy_home()
    assert (tmp_path / "preview.jpg").exists()


@needs_ffmpeg
def test_preview_picture_goes_when_the_preview_ends(tmp_path):
    job = {"test_input": _tape("testsrc2=s=320x240:r=30:d=3", "sine=f=440:r=48000:d=3"), "preview": str(tmp_path / "p.jpg")}
    capworker.preview(job, str(tmp_path / "status.json"))
    assert not (tmp_path / "p.jpg").exists()


def test_speech_app_pinned_to_its_stored_model():
    text = ("services:\n  whisper:\n    environment:\n      - ASR_ENGINE=faster_whisper\n      - ASR_MODEL=small\n"
            "      - HF_HUB_DISABLE_TELEMETRY=1\n    volumes:\n      - ./cache:/root/.cache\n")
    new = capture.pin_offline(text)
    assert "      - ASR_MODEL=small\n      - HF_HUB_OFFLINE=1\n      - HF_HUB_DISABLE_TELEMETRY=1\n" in new
    assert new.count("HF_HUB_DISABLE_TELEMETRY") == 1
    assert capture.pin_offline(new) is None and capture.pin_offline("services: {}\n") is None
    cat = json.load(open(os.path.join(os.path.dirname(__file__), "../../catalog/whisper.json")))
    assert capture.pin_offline(cat["compose"]) and "- /tmp" in cat["compose"]        # (its scratch space: memory only)


@needs_ffmpeg
def test_speech_app_goes_offline_once_it_has_its_model(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path / "home"))
    monkeypatch.setattr(capture, "DEV", False)
    app = tmp_path / "app"
    app.mkdir()
    compose = app / "compose.yaml"
    compose.write_text("services:\n  whisper:\n    environment:\n      - ASR_MODEL=small\n")
    monkeypatch.setattr(capture, "_speech_dir", lambda: str(app))
    monkeypatch.setattr(capture, "speech_installed", lambda: True)
    from cairnstone import apps
    monkeypatch.setattr(apps, "_app_dir", lambda *a, **k: str(app))
    calls = []
    real_run = subprocess.run

    def fake_run(args, **kw):
        if args[0] == "docker":
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")
        return real_run(args, **kw)
    monkeypatch.setattr(capture.subprocess, "run", fake_run)
    capture._speech.update(state="", error="", next=0.0, busy=False)
    # not there yet: tries again later, changes nothing
    monkeypatch.setattr(capture, "ASR_URL", "http://127.0.0.1:9")
    capture.prepare_speech()
    st = capture.speech_status()
    assert st["state"] == "waiting" and st["error"] and not st["offline"] and not calls
    assert "OFFLINE" not in compose.read_text() and not (tmp_path / "home" / "speech-check.mp3").exists()
    capture.prepare_speech()
    assert not calls                                                         # (not again straight away)
    srv, got = _fake_speech_app()
    try:
        monkeypatch.setattr(capture, "ASR_URL", f"http://127.0.0.1:{srv.server_port}")
        capture._speech["next"] = 0.0
        capture.prepare_speech()
    finally:
        srv.shutdown()
    assert got["size"] > 1000 and "HF_HUB_OFFLINE=1" in compose.read_text()
    assert calls and calls[0][:3] == ["docker", "compose", "-p"] and calls[0][-2:] == ["up", "-d"]
    assert {k: v for k, v in capture.speech_status().items() if k in ("installed", "offline", "state", "error")} == {"installed": True, "offline": True, "state": "ready", "error": ""}
    assert not (tmp_path / "home" / "speech-check.mp3").exists()


@needs_ffmpeg
def test_english_subtitles_are_the_only_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    monkeypatch.setattr(capture, "DEV", False)
    src = tmp_path / "Babushka.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4", "-f", "lavfi", "-i",
                    "sine=f=440:r=48000:d=4", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)], check=True)
    srv, got = _fake_speech_app()
    try:
        asr = f"http://127.0.0.1:{srv.server_port}"
        st = capworker.enhance({"src": str(src), "crf": 30, "asr_url": asr, "english": True, "share_dir": "video"},
                               str(tmp_path / "enhance.json"))
        assert st["state"] == "done" and st["language"] == "ru" and st["english"] and not st.get("subs_error"), st
        assert got["paths"][0].startswith("/detect-language") and "task=translate" in got["paths"][1] and len(got["paths"]) == 2
        assert capworker.parse_srt((tmp_path / "Babushka.srt").read_text()) == [(0.5, 2.0, "Happy birthday to you!")]
        assert not (tmp_path / "Babushka.en.srt").exists()
        # told the language: no guessing, straight to English
        got.clear()
        st = capworker.enhance({"src": str(src), "crf": 30, "asr_url": asr, "english": True, "language": "ru"},
                               str(tmp_path / "enhance.json"))
        assert [p.split("?")[0] for p in got["paths"]] == ["/asr"] and "task=translate" in got["paths"][0] and "language=ru" in got["paths"][0]
        assert "Happy birthday" in (tmp_path / "Babushka.srt").read_text()
        # not ticked: the language spoken
        got.clear()
        st = capworker.enhance({"src": str(src), "crf": 30, "asr_url": asr, "language": "ru"}, str(tmp_path / "enhance.json"))
        assert "С днём рождения!" in (tmp_path / "Babushka.srt").read_text() and not st.get("english")
        # spoken in English: nothing to translate
        got.clear()
        got["lang"] = "en"
        st = capworker.enhance({"src": str(src), "crf": 30, "asr_url": asr, "english": True}, str(tmp_path / "enhance.json"))
        assert st["state"] == "done" and not st.get("english") and not any("translate" in p for p in got["paths"])
    finally:
        srv.shutdown()
    # found by the English words too, once per moment
    ru = tmp_path / "ru.srt"
    ru.write_text("1\n00:00:00,500 --> 00:00:02,000\nС днём рождения!\n")
    (tmp_path / "Originals").mkdir(exist_ok=True)       # (an older clean-up, from when the English ones came as well)
    (tmp_path / "Originals" / "Babushka.en.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nHappy birthday to you!\n")
    with open(tmp_path / "enhance-history.jsonl", "w") as f:
        f.write(json.dumps({"state": "done", "title": "Babushka", "path": "video/Babushka.mp4", "subs": str(ru),
                            "subs_en": str(tmp_path / "Originals" / "Babushka.en.srt")}) + "\n")
    assert [r["text"] for r in capture.search_said("birthday")] == ["Happy birthday to you!"]
    assert [r["text"] for r in capture.search_said("рождения")] == ["С днём рождения!"]
    with pytest.raises(ValueError):
        capworker.transcribe("http://127.0.0.1:9", str(src), task="rm -rf")


def test_clean_up_account_gets_through_the_folders_above_the_video(tmp_path):
    from cairnstone.capture import traverse_dirs
    top = tmp_path / "VIDEO"
    (top / "Family" / "1990s").mkdir(parents=True)
    os.chmod(top, 0o770)
    os.chmod(top / "Family", 0o751)                 # (already lets everyone through)
    os.chmod(top / "Family" / "1990s", 0o770)
    folder = str(top / "Family" / "1990s")
    assert traverse_dirs(str(top), folder) == [str(top)]
    os.chmod(top / "Family", 0o770)
    assert traverse_dirs(str(top), folder) == [str(top), str(top / "Family")]
    assert traverse_dirs(str(top), str(top)) == []
    assert traverse_dirs(str(top), "/etc") == []


@needs_ffmpeg
def test_a_video_from_file_station_stays_and_the_cleaned_up_one_goes_next_to_it(tmp_path):
    src = tmp_path / "Commercial.avi"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3", "-c:v", "mpeg4", "-q:v", "5", str(src)], check=True)
    before = src.read_bytes()
    st = capworker.enhance({"src": str(src), "source": "file", "crf": 30}, str(tmp_path / "enhance.json"))
    assert st["state"] == "done", st
    assert src.read_bytes() == before and (tmp_path / "Commercial (enhanced).mp4").exists()
    assert not (tmp_path / "Originals").exists() and st["original"] == str(src)
    assert capworker.replaces({"source": "file", "replace": True}) and capworker.replaces({"source": "tape"})


def test_speech_status_names_the_model_and_checks_it_is_stored(tmp_path):
    compose = "services:\n  whisper:\n    deploy:\n      resources:\n        reservations:\n          devices:\n            - driver: nvidia\n    environment:\n      - ASR_ENGINE=faster_whisper\n      - ASR_MODEL=large-v3\n"
    assert capture.speech_model(compose, str(tmp_path)) == ("large-v3", False, True)
    (tmp_path / "cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-large-v3").mkdir(parents=True)
    assert capture.speech_model(compose, str(tmp_path)) == ("large-v3", True, True)
    assert capture.speech_model(compose.replace("large-v3", "small"), str(tmp_path))[1] is False
    other = tmp_path / "other"
    (other / "cache" / "whisper" / "models--Systran--faster-whisper-large-v3").mkdir(parents=True)     # (the app's own folder)
    assert capture.speech_model(compose, str(other))[1] is True


@needs_ffmpeg
def test_subtitles_only_leaves_the_video_alone(tmp_path):
    src = tmp_path / "Party.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4",
                    "-f", "lavfi", "-i", "sine=f=440:r=48000:d=4", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)], check=True)
    before = src.read_bytes()
    (tmp_path / "Party.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nan older one\n")
    srv, _got = _fake_speech_app()
    try:
        st = capworker.enhance({"src": str(src), "source": "file", "subs_only": True, "asr_url": f"http://127.0.0.1:{srv.server_port}",
                                "share_dir": "video"}, str(tmp_path / "enhance.json"))
    finally:
        srv.shutdown()
    assert st["state"] == "done" and st["subs_only"] and st["said"] == 1, st
    assert src.read_bytes() == before and sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".mp4") == ["Party.mp4"]
    assert capworker.parse_srt((tmp_path / "Party.srt").read_text()) == [(0.5, 2.0, "Happy birthday to you!")]
    assert (tmp_path / "Party (2).srt").read_text().endswith("an older one\n")          # (the older one: kept)
    assert not (tmp_path / "Originals").exists() and st["path"] == "video/Party.mp4"
    # no speech app: it says so, nothing changes
    st = capworker.enhance({"src": str(src), "source": "file", "subs_only": True}, str(tmp_path / "enhance.json"))
    assert st["state"] == "failed" and "Whisper" in st["error"] and src.read_bytes() == before


def test_forgetting_clean_ups_takes_them_out_of_the_list_and_the_search(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "HOME", str(tmp_path))
    monkeypatch.setattr(capture, "DEV", False)
    srt = tmp_path / "Party.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nHappy birthday to you!\n\n")
    hist = tmp_path / "enhance-history.jsonl"
    rows = [{"title": "Party", "state": "done", "subs": str(srt), "finished": 1000.25, "path": "v/Party.mp4"},
            {"title": "Quiet", "state": "done", "subs": str(srt), "finished": 2000.5, "nosearch": True},
            {"title": "Broken", "state": "failed", "finished": 3000.75}]
    hist.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert [x["title"] for x in capture.search_said("birthday")] == ["Party"]           # (Quiet: asked not to be found)
    assert capture.forget_history(1000.25) == 1
    assert capture.search_said("birthday") == [] and srt.exists()                         # (the subtitles stay)
    assert [x["title"] for x in capture._enhance_history()] == ["Broken", "Quiet"]
    assert capture.forget_history(1.0) == 0
    assert capture.forget_history() == 2 and capture._enhance_history() == [] and hist.exists()


def test_folders_with_spaces_stay_one_path_for_the_sandbox():
    p = capture.unit_props(["/var/lib/cyn-capture", '/volume1/video/Dash Cam "2026"'], devices=False)
    props = [p[i + 1] for i in range(0, len(p), 2)]
    assert 'ReadWritePaths="/var/lib/cyn-capture" "/volume1/video/Dash Cam \\"2026\\""' in props
    # a run that ended without a word: the reason is found in its journal
    assert capture.end_reason("Started x.\ncyn-enhance.service: Failed to set up mount namespacing: /volume1/video/Dash: No such file or directory\n"
                              "cyn-enhance.service: Failed at step NAMESPACE spawning /usr/bin/python3: No such file or directory\n"
                              "cyn-enhance.service: Main process exited, code=exited, status=226/NAMESPACE\n").startswith("its sandbox couldn't be set up")
    assert capture.end_reason("cyn-enhance.service: A process of this unit has been killed by the OOM killer.\n") == "the NAS ran out of memory"
    assert capture.end_reason("Traceback (most recent call last):\n  File \"x\", line 1\nValueError: bad value\n"
                              "cyn-enhance.service: Main process exited, code=exited, status=1/FAILURE\n") == "ValueError: bad value"
    assert capture.end_reason("") == ""
