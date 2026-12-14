"""Tape Capture's recorder: runs ffmpeg on a USB video capture stick (VHS, camcorder, anything with yellow/red/white
plugs) and turns the recording into ready-to-play MP4 files. Runs as its own systemd unit (cyn-capture, account
cyn-capture), so it carries on when the web interface restarts. No imports from the rest of Cairnstone: the account
can only read its job file and write to its folder.

    capworker.py record <job.json>    record until stopped (SIGINT), the end of the tape, or the time limit
    capworker.py preview <job.json>   just the live picture and "is there sound" (about 40 seconds)
    capworker.py enhance <item.json>  clean up one finished video (smooth 60 frames a second, less noise, steadier,
                                      less hiss); the original is kept in an Originals folder next to it

While recording: the picture is de-interlaced (VHS is interlaced; without it every movement shows combing on a
modern TV), the noisy edges are trimmed (the head-switching band at the bottom of a VHS picture), sound is kept in
step with the picture (cheap sticks drift on long tapes), and one small picture a second goes to preview.jpg.

The end of the tape: the VCR shows a still blue (or black) screen with no sound. Picture frozen and sound silent
together for long enough means the tape has run out - the recording stops and the blank end is cut off. Snow and
hiss (some VCRs) don't look blank, so there's also a time limit. Blank gaps in the middle (several recordings on one
tape) can split the result into parts.

Nothing is lost if anything goes wrong: the recording is written as an MKV (readable even if cut off), and only
replaced by the MP4 files once those are complete. If making them fails, the MKV is kept under the tape's name.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

BLANK_DETECT = 3            # seconds of frozen picture / silence before it counts (and the shortest gap)


# ---------- the ffmpeg commands (pure; unit tested) ----------

def input_args(job: dict) -> list[str]:
    if job.get("test_input"):                 # (tests: a made-up picture and sound instead of a capture stick)
        return list(job["test_input"])
    a = ["-thread_queue_size", "512", "-f", "v4l2"]
    if job.get("standard"):
        a += ["-standard", job["standard"]]
    if job.get("channel") is not None:
        a += ["-channel", str(int(job["channel"]))]
    a += ["-i", job["device"]]
    if job.get("audio"):
        a += ["-thread_queue_size", "2048", "-f", "alsa", "-ac", "2", "-ar", "48000", "-i", job["audio"]]
    return a


def video_chain(job: dict) -> str:
    h = 576 if (job.get("standard") or "").upper().startswith(("PAL", "SECAM")) else 480
    f = ["bwdif=mode=send_frame:deint=interlaced" if job.get("deinterlace", True) else None,
         "crop=iw-16:ih-12:8:0" if job.get("trim_edges", True) else None,
         f"scale=720:{h}", "setdar=4/3", "format=yuv420p"]
    return ",".join(x for x in f if x)


def record_args(job: dict, tmp: str, preview: str) -> list[str]:
    has_audio = bool(job.get("audio") or job.get("test_input"))
    if job.get("enhance"):
        # cleaned up afterwards: keep the picture exactly as it came in (both fields of every frame - that's what
        # makes smooth 60 frames a second possible later); only the preview is de-interlaced
        graph = (f"[0:v]setdar=4/3,format=yuv420p,split=2[v0][p0];[v0]freezedetect=n=0.003:d={BLANK_DETECT}[v];"
                 f"[p0]{video_chain(job)},fps=1,scale=480:-2[p]")
    else:
        graph = (f"[0:v]{video_chain(job)},split=2[v0][p0];[v0]freezedetect=n=0.003:d={BLANK_DETECT}[v];"
                 f"[p0]fps=1,scale=480:-2[p]")
    if has_audio:
        graph += f";[1:a]aresample=async=1000,silencedetect=n=-45dB:d={BLANK_DETECT}[a]"
    a = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-stats_period", "1", *input_args(job),
         "-filter_complex", graph, "-map", "[v]", *(["-map", "[a]"] if has_audio else []),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(int(job.get("crf", 20)) - (2 if job.get("enhance") else 0)),
         "-g", "60", *(["-flags", "+ildct+ilme"] if job.get("enhance") else []),
         *(["-c:a", "aac", "-b:a", "192k"] if has_audio else []),
         *(["-t", str(int(job["max_seconds"]))] if job.get("max_seconds") else []),
         "-f", "matroska", tmp,
         "-map", "[p]", "-q:v", "5", "-update", "1", "-y", preview]
    return a


def preview_args(job: dict, preview: str, seconds: int = 40) -> list[str]:
    has_audio = bool(job.get("audio") or job.get("test_input"))
    graph = f"[0:v]{video_chain(job)},fps=1,scale=480:-2[p]"
    if has_audio:
        graph += ";[1:a]silencedetect=n=-45dB:d=2[a]"
    return ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", *input_args(job), "-t", str(seconds),
            "-filter_complex", graph, "-map", "[p]", "-q:v", "5", "-update", "1", "-y", preview,
            *(["-map", "[a]", "-f", "null", "-"] if has_audio else [])]


# ---------- reading ffmpeg's log (pure; unit tested) ----------

_NUM = r"(-?\d+(?:\.\d+)?)"


class Watch:
    """Follows ffmpeg's log: how far the recording is, and when the picture was frozen / the sound silent."""

    def __init__(self, audio: bool):
        self.audio = audio
        self.t = 0.0
        self.freeze: list[list] = []        # [start, end or None]
        self.silence: list[list] = []

    def line(self, s: str) -> None:
        if m := re.search(r"time=(\d+):(\d\d):(\d\d(?:\.\d+)?)", s):
            self.t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        if m := re.search(r"freeze_start: " + _NUM, s):
            self.freeze.append([float(m.group(1)), None])
        elif m := re.search(r"freeze_end: " + _NUM, s):
            if self.freeze and self.freeze[-1][1] is None:
                self.freeze[-1][1] = float(m.group(1))
        if m := re.search(r"silence_start: " + _NUM, s):
            self.silence.append([max(0.0, float(m.group(1))), None])
        elif m := re.search(r"silence_end: " + _NUM, s):
            if self.silence and self.silence[-1][1] is None:
                self.silence[-1][1] = float(m.group(1))

    def blanks(self, end: float | None = None) -> list[tuple[float, float]]:
        """When picture and sound were both blank (or just the picture, without sound)."""
        end = self.t if end is None else end
        fr = [(a, b if b is not None else end) for a, b in self.freeze]
        if not self.audio:
            return [(a, b) for a, b in fr if b > a]
        si = [(a, b if b is not None else end) for a, b in self.silence]
        out = []
        for a1, b1 in fr:
            for a2, b2 in si:
                a, b = max(a1, a2), min(b1, b2)
                if b > a:
                    out.append((a, b))
        return sorted(out)

    def blank_now(self) -> float | None:
        """Since when everything has been blank, if it still is."""
        open_f = next((a for a, b in reversed(self.freeze) if b is None), None)
        if open_f is None:
            return None
        if not self.audio:
            return open_f
        open_s = next((a for a, b in reversed(self.silence) if b is None), None)
        return None if open_s is None else max(open_f, open_s)


def plan_parts(blanks: list[tuple[float, float]], end: float, split: bool, min_gap: float = 4.0,
               min_part: float = 30.0) -> list[tuple[float, float]]:
    """The pieces to keep: without the blank start and end of the tape; with split, cut at every blank gap of at
    least min_gap seconds (pieces shorter than min_part are dropped - a few seconds between two blanks)."""
    start, stop = 0.0, end
    for a, b in blanks:
        if a <= 1.0 and b > start:
            start = b                             # (blank at the very start)
    for a, b in blanks:
        if b >= end - 1.0 and a < stop:
            stop = a                              # (blank at the end: the tape ran out)
    if stop - start < 1.0:
        return [(0.0, end)] if end > 0 else []
    if not split:
        return [(start, stop)]
    cuts = [(a, b) for a, b in blanks if b - a >= min_gap and a > start and b < stop]
    parts, cur = [], start
    for a, b in cuts:
        if a - cur >= min_part:
            parts.append((cur, a))
        cur = max(cur, b)
    if stop - cur >= min_part:
        parts.append((cur, stop))
    return parts or [(start, stop)]


def part_names(base: str, n: int) -> list[str]:
    return [base + ".mp4"] if n == 1 else [f"{base} - part {i + 1}.mp4" for i in range(n)]


# ---------- running it ----------

def _write(path: str, obj: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _rm(*paths: str) -> None:
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass


def _unique(path: str) -> str:
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    for i in range(2, 1000):
        p = f"{base} ({i}){ext}"
        if not os.path.exists(p):
            return p
    raise RuntimeError("too many files with this name")


def record(job: dict, status_path: str) -> dict:
    folder, title = job["folder"], job["title"]
    tmp = os.path.join(folder, f".capturing - {title}.mkv")
    preview = job["preview"]
    st = {"state": "recording", "title": title, "started": time.time(), "seconds": 0, "size": 0, "blank": False,
          "sound": None, "files": [], "error": "", "why": ""}
    _write(status_path, st)
    has_audio = bool(job.get("audio") or job.get("test_input"))
    w = Watch(has_audio)
    stopping = {"why": ""}
    proc = subprocess.Popen(record_args(job, tmp, preview), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, start_new_session=True)

    def stop(why: str) -> None:
        if not stopping["why"]:
            stopping["why"] = why
            try:
                proc.send_signal(signal.SIGINT)           # (ffmpeg finishes the file properly)
            except ProcessLookupError:
                pass
    signal.signal(signal.SIGINT, lambda *_: stop("stopped"))
    signal.signal(signal.SIGTERM, lambda *_: stop("stopped"))
    tail: list[str] = []
    last = [0.0]

    def follow():
        buf = b""
        while True:
            ch = proc.stderr.read(4096)
            if not ch:
                break
            buf += ch
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for raw in parts:
                s = raw.decode("utf-8", "replace")
                w.line(s)
                if s.strip() and "time=" not in s:
                    tail.append(s.strip())
                    del tail[:-20]
            since = w.blank_now()
            if job.get("auto_stop", True) and since is not None and w.t - since >= job.get("end_blank", 30):
                stop("end of tape")
            if time.time() - last[0] >= 1:
                last[0] = time.time()
                st.update(seconds=int(w.t), blank=since is not None,
                          sound=None if not has_audio else not any(b is None for _, b in w.silence))
                try:
                    st["size"] = os.path.getsize(tmp)
                except OSError:
                    pass
                _write(status_path, st)
    t = threading.Thread(target=follow, daemon=True)
    t.start()
    rc = proc.wait()
    t.join(5)
    _rm(preview)
    end = w.t
    st.update(seconds=int(end), why=stopping["why"] or ("time limit" if job.get("max_seconds") and end >= job["max_seconds"] - 2 else ""))
    if not os.path.exists(tmp) or os.path.getsize(tmp) < 1024:
        st.update(state="failed", error="\n".join(tail[-6:]) or f"ffmpeg ended ({rc})")
        try:
            os.unlink(tmp)
        except OSError:
            pass
        _write(status_path, st)
        return st
    # the MP4 file(s), without the blank start and end (and split at gaps, if asked)
    st["state"] = "finishing"
    _write(status_path, st)
    parts = plan_parts(w.blanks(end), end, bool(job.get("split")))
    base = os.path.join(folder, title)
    names = part_names(base, len(parts))
    done = []
    try:
        for (a, b), name in zip(parts, names):
            out = _unique(name)
            part = out + ".part"
            r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{a:.2f}", "-to", f"{b:.2f}",
                                "-i", tmp, "-map", "0", "-c", "copy", "-movflags", "+faststart", "-f", "mp4", part],
                               capture_output=True, text=True)
            if r.returncode != 0 or not os.path.exists(part) or os.path.getsize(part) < 1024:
                raise RuntimeError((r.stderr or "").strip()[-300:] or "making the MP4 failed")
            os.replace(part, out)
            done.append(out)
        os.unlink(tmp)
    except Exception as e:  # noqa: BLE001 - keep the recording no matter what
        for p in done:
            try:
                os.unlink(p)
            except OSError:
                pass
        try:
            os.unlink(part)
        except (OSError, UnboundLocalError):
            pass
        keep = _unique(base + ".mkv")
        os.replace(tmp, keep)
        done = [keep]
        st["error"] = f"kept the recording as MKV: {e}"[:400]
    if job.get("enhance") and not st["error"]:
        st["queued"] = queue_cleanup(os.path.join(os.path.dirname(status_path), "queue"), done, job)
    st.update(state="done", files=[os.path.basename(p) for p in done], finished=time.time(),
              size=sum(os.path.getsize(p) for p in done))
    _write(status_path, st)
    try:
        with open(os.path.join(os.path.dirname(status_path), "history.jsonl"), "a") as f:
            f.write(json.dumps({k: st[k] for k in ("title", "started", "finished", "seconds", "files", "size", "why", "error")}
                               | {"folder": job.get("folder_label", ""), "share_dir": job.get("share_dir", "")}) + "\n")
    except OSError:
        pass
    return st


def queue_cleanup(qdir: str, files: list[str], job: dict) -> int:
    """Hand the finished tape to the clean-up queue (run one at a time by the cyn-enhance unit)."""
    h = 576 if (job.get("standard") or "").upper().startswith(("PAL", "SECAM")) else 480
    n = 0
    try:
        os.makedirs(qdir, exist_ok=True)
        for i, p in enumerate(files):
            _write(os.path.join(qdir, f"{time.time_ns()}-{i}.json"),
                   {"src": p, "title": os.path.splitext(os.path.basename(p))[0], "source": "tape", "height": h,
                    "trim_edges": job.get("trim_edges", True), "crf": int(job.get("crf", 20)),
                    "folder_label": job.get("folder_label", ""), "share_dir": job.get("share_dir", ""), "added": time.time(),
                    "language": job.get("language", ""), "english": bool(job.get("english"))})
            n += 1
    except OSError:
        pass
    return n


# ---------- cleaning up a video: smooth 60 frames a second, less noise, steadier, less hiss ----------

DENOISE = "hqdn3d=2:1.5:3:2.25"                   # light: takes the fizz off, keeps the detail
SHARPEN = "unsharp=5:5:0.5:3:3:0"                 # (a touch, after steadying - which softens a little)
HISS = "afftdn=nf=-30:tn=1"                       # follows the tape's hiss and takes it out
VIDEO_EXT = (".mp4", ".m4v", ".mkv", ".avi", ".mov", ".mpg", ".mpeg", ".vob", ".ts", ".m2ts", ".mts", ".wmv",
             ".flv", ".webm", ".3gp", ".dv")
_vidstab: list = []


def has_vidstab() -> bool:
    if not _vidstab:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True)
        _vidstab.append(" vidstabtransform " in r.stdout)
    return _vidstab[0]


def parse_idet(text: str) -> str | None:
    """ffmpeg's idet report -> 'tff' / 'bff' (interlaced, which field first) or None (progressive)."""
    m = None
    for m in re.finditer(r"Multi frame detection: TFF:\s*(\d+) BFF:\s*(\d+) Progressive:\s*(\d+)", text):
        pass
    if not m:
        return None
    tff, bff, prog = (int(x) for x in m.groups())
    top, other = max(tff, bff), min(tff, bff) + prog
    if top < 10 or top < 2 * other:               # (real interlaced video: one field order, clearly; a mix is
        return None                               #  fast progressive movement fooling the detector)
    return "tff" if tff >= bff else "bff"


def enhance_chain(item: dict, parity: str | None, stab: str = "") -> str:
    f = [f"bwdif=mode=send_field:parity={parity}:deint=all" if parity else None,
         "crop=iw-16:ih-12:8:0" if item.get("trim_edges") else None,
         DENOISE,
         *([f"scale=720:{int(item['height'])}", "setdar=4/3"] if item.get("height") else []),
         stab or None]
    return ",".join(x for x in f if x)


def enhance_args(item: dict, src: str, out: str, parity: str | None, audio: bool, trf: str | None, step: str,
                 chapters: str | None = None) -> list[str]:
    """step: 'detect' (pass 1: where the scenes change, and how the picture shakes) or 'encode'."""
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-stats_period", "1", "-y", "-i", src]
    if step == "detect":
        vf = enhance_chain(item, parity, "scdet=threshold=8" + (f",vidstabdetect=shakiness=5:accuracy=15:result={trf}" if trf else ""))
        return [*head, "-map", "0:v:0", "-vf", vf, "-f", "null", "-"]
    stab = f"vidstabtransform=input={trf}:smoothing=20:optzoom=1:interpol=bicubic,{SHARPEN}" if trf else ""
    if chapters:
        head += ["-f", "ffmetadata", "-i", chapters, "-map_chapters", "1"]
    return [*head, "-map", "0:v:0", *(["-map", "0:a:0"] if audio else []),
            "-vf", enhance_chain(item, parity, stab) + ",format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(int(item.get("crf", 20))),
            *(["-af", HISS, "-c:a", "aac", "-b:a", "192k"] if audio else []),
            "-movflags", "+faststart", "-f", "mp4", out]


def _probe(src: str) -> tuple[float, bool]:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", src],
                       capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    return float(j.get("format", {}).get("duration") or 0), any(x.get("codec_type") == "audio" for x in j.get("streams", []))


# ---------- chapters (where the camcorder was stopped and started) and subtitles ----------

SCENE_MIN = 12.0                                  # scdet score that counts as a new scene (a cut, not a pan)


def parse_scenes(lines: list[str]) -> list[tuple[float, float]]:
    out = []
    for s in lines:
        if m := re.search(r"lavfi\.scd\.score: " + _NUM + r", lavfi\.scd\.time: " + _NUM, s):
            out.append((float(m.group(2)), float(m.group(1))))
    return out


def plan_chapters(scenes: list[tuple[float, float]], dur: float, min_len: float = 60.0, max_n: int = 60) -> list[float]:
    """Chapter starts: the strongest cuts first, none closer than min_len to another (or to the start/end)."""
    starts = [0.0]
    for t, score in sorted(scenes, key=lambda x: -x[1]):
        if score < SCENE_MIN or len(starts) >= max_n:
            continue
        if t < min_len or dur - t < min_len / 2 or any(abs(t - x) < min_len for x in starts):
            continue
        starts.append(t)
    starts.sort()
    return starts if len(starts) > 1 else []


def chapters_meta(starts: list[float], dur: float) -> str:
    out = [";FFMETADATA1"]
    for i, a in enumerate(starts):
        b = starts[i + 1] if i + 1 < len(starts) else dur
        out += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(a * 1000)}", f"END={int(b * 1000)}", f"title=Scene {i + 1}"]
    return "\n".join(out) + "\n"


def _ts(t: str) -> float:
    h, m, rest = t.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = block.strip().split("\n")
        for i, ln in enumerate(lines):
            if m := re.match(r"\s*(\d+:\d\d:\d\d[,.]\d+)\s*-->\s*(\d+:\d\d:\d\d[,.]\d+)", ln):
                txt = " ".join(x.strip() for x in lines[i + 1:] if x.strip())
                if txt:
                    out.append((_ts(m.group(1)), _ts(m.group(2)), txt))
                break
    return out


def _fmt(t: float, sep: str = ",") -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def write_srt(cues: list[tuple[float, float, str]]) -> str:
    return "".join(f"{i + 1}\n{_fmt(a)} --> {_fmt(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(cues))


def to_vtt(cues: list[tuple[float, float, str]]) -> str:
    return "WEBVTT\n\n" + "".join(f"{_fmt(a, '.')} --> {_fmt(b, '.')}\n{t}\n\n" for a, b, t in cues)


# what speech recognition is known to "hear" in silence and music (from training on online videos)
_JUNK = re.compile(r"^(you|thank you\.?|thanks for watching.*|thank you for watching.*|please subscribe.*|"
                   r"(like and )?subscribe.*|subtitles by.*|transcribed by.*|.*amara\.org.*|\[?music\]?|\(?music\)?|♪+)$", re.I)


def clean_cues(cues: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    out = []
    for a, b, t in cues:
        tt = t.strip().strip(".!? ").strip()
        if not tt or _JUNK.match(tt) or _JUNK.match(t.strip()):
            continue
        if out and out[-1][2] == t and a - out[-1][1] < 2:      # (the same line over and over: a loop, keep one)
            continue
        out.append((a, b, t))
    return out


LANG = re.compile(r"^[a-z]{2,3}$")                # (Whisper's language codes: de, ru, no, haw ...)


def _asr_post(asr: str, query: str, audio: str, timeout: float) -> str:
    import urllib.request
    import uuid
    boundary = uuid.uuid4().hex
    with open(audio, "rb") as f:
        data = f.read()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"audio.mp3\"\r\n"
            f"Content-Type: audio/mpeg\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(asr.rstrip("/") + query, data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # (it's on this NAS: never via a proxy)
    with opener.open(req, timeout=timeout) as r:
        return r.read(50_000_000).decode("utf-8", "replace")


def transcribe(asr: str, audio: str, timeout: float = 6 * 3600, task: str = "transcribe", language: str = "") -> str:
    """Ask the speech-to-text app (Whisper, on this NAS) for subtitles. Returns SRT text. task "translate": in English,
    whatever was spoken. language "": Whisper works it out from the first 30 seconds."""
    if task not in ("transcribe", "translate"):
        raise ValueError(task)
    q = f"/asr?encode=true&task={task}&output=srt&vad_filter=true"
    if language and LANG.match(language):
        q += f"&language={language}"
    return _asr_post(asr, q, audio, timeout)


def detect_language(asr: str, audio: str, timeout: float = 1800) -> str:
    """The language spoken at the start ("" if it can't tell)."""
    try:
        code = (json.loads(_asr_post(asr, "/detect-language?encode=true", audio, timeout)).get("language_code") or "").lower()
    except ValueError:
        return ""
    return code if LANG.match(code) else ""


def replaces(item: dict) -> bool:
    """Does the cleaned-up video take the original's place (the original going to Originals/)? A recorded tape:
    yes. A video picked in File Station: only if asked - otherwise it's a copy next to it."""
    return bool(item.get("replace", item.get("source") != "file"))


def enhance(item: dict, status_path: str, cancel: threading.Event | None = None) -> dict:
    """Clean up one video. The result takes the video's place (as .mp4); the video itself moves, untouched, to an
    'Originals' folder next to it (which Jellyfin is told to skip). Fails or is cancelled: nothing changes."""
    cancel = cancel or threading.Event()
    src = item["src"]
    folder, name = os.path.split(src)
    tmp = os.path.join(folder, f".enhancing - {os.path.splitext(name)[0]}.mp4")
    trf = os.path.join(os.path.dirname(status_path), "steady.trf")
    st = {"state": "enhancing", "title": item.get("title") or name, "src": src, "started": time.time(), "progress": 0,
          "step": "", "error": "", "folder_label": item.get("folder_label", ""), "nosearch": bool(item.get("nosearch"))}
    _write(status_path, st)
    cur: dict = {"proc": None}

    scd: list[str] = []

    def run_step(cmd: list[str], done: float, span: float, total: float) -> None:
        if cancel.is_set():
            raise InterruptedError
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        cur["proc"] = p
        w, tail, buf, last = Watch(False), [], b"", 0.0
        while True:
            ch = p.stderr.read(4096)
            if not ch:
                break
            buf += ch
            lines = re.split(rb"[\r\n]", buf)
            buf = lines.pop()
            for raw in lines:
                s = raw.decode("utf-8", "replace")
                w.line(s)
                if "lavfi.scd.score" in s:
                    scd.append(s)
                elif s.strip() and "time=" not in s:
                    tail.append(s.strip())
                    del tail[:-8]
            if time.time() - last >= 2:
                last = time.time()
                st["progress"] = min(99, int(100 * (done + min(w.t, span)) / total))
                _write(status_path, st)
        rc = p.wait()
        cur["proc"] = None
        if cancel.is_set():
            raise InterruptedError
        if rc != 0:
            raise RuntimeError("\n".join(tail[-4:]) or f"ffmpeg ended ({rc})")

    def on_signal(*_):
        cancel.set()
        if cur["proc"]:
            try:
                cur["proc"].terminate()
            except ProcessLookupError:
                pass
    try:
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
    except ValueError:
        pass                                              # (not the main thread: tests)
    try:
        try:
            os.stat(src)
        except PermissionError:
            raise RuntimeError("the clean-up isn't allowed into the video's folder - start it again from File Station")
        except OSError:
            pass
        if os.path.islink(src) or not os.path.isfile(src):
            raise RuntimeError("the video isn't there any more")
        dur, audio = _probe(src)
        if dur <= 0:
            raise RuntimeError("couldn't read the video")
        subs_only = bool(item.get("subs_only"))       # (just subtitles: the video isn't touched)
        parity, stab, starts = None, False, []
        if subs_only:
            if not item.get("asr_url"):
                raise RuntimeError("Speech to text (Whisper) isn't installed - Package Center > Containers")
            if not audio:
                raise RuntimeError("the video has no sound")
        else:
            st["step"] = "looking"
            _write(status_path, st)
            r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{min(dur * 0.1, 300):.1f}", "-t", "30",
                                "-i", src, "-an", "-vf", "idet", "-f", "null", "-"], capture_output=True, text=True)
            parity = parse_idet(r.stderr)
            stab = has_vidstab() and re.fullmatch(r"[\w./ -]+", trf) is not None
            total = dur * 2
            st["step"] = "steadying" if stab else "scenes"
            run_step(enhance_args(item, src, tmp, parity, audio, trf if stab else None, "detect"), 0, dur, total)
            starts = plan_chapters(parse_scenes(scd), dur, min_len=float(item.get("chapter_min", 60)))
            meta = None
            if starts:
                meta = os.path.join(os.path.dirname(status_path), "chapters.txt")
                with open(meta, "w") as f:
                    f.write(chapters_meta(starts, dur))
            st["step"] = "cleaning"
            run_step(enhance_args(item, src, tmp, parity, audio, trf if stab else None, "encode", meta), dur, dur, total)
            got, _a = _probe(tmp)
            if abs(got - dur) > max(2.0, dur * 0.02):
                raise RuntimeError(f"the cleaned-up video came out {got:.0f}s long instead of {dur:.0f}s")
        srt = srt_en = None
        if not audio and item.get("asr_url"):
            st["subs_error"] = "the video has no sound"
        if audio and item.get("asr_url") and not cancel.is_set():
            st.update(step="subtitles", progress=50 if subs_only else 99)
            _write(status_path, st)
            try:
                speech = os.path.join(os.path.dirname(status_path), "speech.mp3")
                r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", src, "-vn",
                                    "-af", HISS, "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k", speech],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError(r.stderr.strip()[-200:] or "couldn't take the sound out")
                lang = item.get("language") or ""
                lang = lang if LANG.match(lang) else ""

                def ask(fn, *a, **kw):
                    res: dict = {}

                    def go():
                        try:
                            res["out"] = fn(*a, **kw)
                        except Exception as e:  # noqa: BLE001
                            res["err"] = e
                    th = threading.Thread(target=go, daemon=True)
                    th.start()
                    while th.is_alive():
                        th.join(1)
                        if cancel.is_set():
                            raise InterruptedError      # (stopped: don't wait for the answer)
                    if "err" in res:
                        raise res["err"]
                    return res.get("out")
                cues = clean_cues(parse_srt(ask(transcribe, item["asr_url"], speech, language=lang) or ""))
                srt = write_srt(cues) if cues else None
                st["said"] = len(cues)
                if not cues:
                    st["subs_error"] = "no talking found - nothing to make subtitles from"
                if item.get("english") and cues:
                    try:
                        spoken = lang or ask(detect_language, item["asr_url"], speech)
                        st["language"] = spoken
                        if spoken != "en":              # (already English: nothing to add)
                            st["step"] = "english"
                            _write(status_path, st)
                            en = clean_cues(parse_srt(ask(transcribe, item["asr_url"], speech, task="translate", language=lang) or ""))
                            srt_en = write_srt(en) if en else None
                    except InterruptedError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        st["subs_error"] = f"English subtitles: {e}"[:200]
            except InterruptedError:
                raise
            except Exception as e:  # noqa: BLE001 - subtitles are a bonus: the clean-up still counts
                st["subs_error"] = str(e)[:200]
            finally:
                try:
                    os.unlink(os.path.join(os.path.dirname(status_path), "speech.mp3"))
                except OSError:
                    pass
        if cancel.is_set():
            raise InterruptedError
        if subs_only:
            if not srt:
                raise RuntimeError(st.get("subs_error") or "no subtitles came out")
            odir, keep, target = folder, src, src
        elif not replaces(item):
            # (a video from File Station: it stays as it is; the cleaned-up one goes next to it, "<name> (enhanced).mp4")
            odir, keep = folder, src
            target = _unique(os.path.splitext(src)[0] + " (enhanced).mp4")
            os.rename(tmp, target)
        else:
            # the original into Originals/, the cleaned-up video in its place
            odir = os.path.join(folder, "Originals")
            if os.path.lexists(odir) and (os.path.islink(odir) or not os.path.isdir(odir)):
                raise RuntimeError("there's something called Originals here that isn't a folder")
            os.makedirs(odir, exist_ok=True)
            for marker in (".ignore", ".nomedia"):            # (Jellyfin and other players: don't list these twice)
                if not os.path.lexists(os.path.join(odir, marker)):
                    open(os.path.join(odir, marker), "a").close()
            keep = _unique(os.path.join(odir, name))
            os.rename(src, keep)
            target = _unique(os.path.splitext(src)[0] + ".mp4")
            try:
                os.rename(tmp, target)
            except OSError:
                os.rename(keep, src)
                raise
        for text, ext, key in ((srt, ".srt", "subs"), (srt_en, ".en.srt", "subs_en")):
            if not text:
                continue
            sub = os.path.splitext(target)[0] + ext
            if os.path.lexists(sub) and not os.path.islink(sub):
                try:
                    os.rename(sub, _unique(os.path.join(odir, os.path.basename(sub))))      # (an older one: kept)
                except OSError:
                    pass
            if not os.path.lexists(sub):
                with open(sub, "w", encoding="utf-8") as f:
                    f.write(text)
                st[key] = sub
        if item.get("share_dir"):
            st["path"] = item["share_dir"].rstrip("/") + "/" + os.path.basename(target)
        st.update(state="done", progress=100, file=target, original=keep, smooth=bool(parity), steady=stab,
                  chapters=len(starts), subs_only=subs_only)
    except InterruptedError:
        st.update(state="cancelled")
    except Exception as e:  # noqa: BLE001 - the original is untouched; say what happened
        st.update(state="failed", error=str(e)[:400])
    finally:
        for p in (tmp, trf, os.path.join(os.path.dirname(status_path), "chapters.txt")):
            if st["state"] != "done" or p != tmp:
                try:
                    os.unlink(p)
                except OSError:
                    pass
    st["finished"] = time.time()
    _write(status_path, st)
    try:
        with open(os.path.join(os.path.dirname(status_path), "enhance-history.jsonl"), "a") as f:
            f.write(json.dumps({k: st.get(k) for k in ("title", "state", "error", "started", "finished", "folder_label",
                                                         "smooth", "steady", "chapters", "said", "subs", "subs_en", "language", "subs_error", "subs_only", "nosearch",
                                                         "file", "path")}) + "\n")
    except OSError:
        pass
    return st


def preview(job: dict, status_path: str) -> None:
    has_audio = bool(job.get("audio") or job.get("test_input"))
    st = {"state": "preview", "started": time.time(), "sound": None, "error": ""}
    _write(status_path, st)
    w = Watch(has_audio)
    proc = subprocess.Popen(preview_args(job, job["preview"]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, errors="replace")
    signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
    tail = []
    for s in proc.stderr:
        w.line(s)
        tail.append(s.strip())
        del tail[:-10]
        if has_audio and w.t >= BLANK_DETECT:
            silent = any(b is None for _, b in w.silence)
            if st["sound"] != (not silent):
                st["sound"] = not silent
                _write(status_path, st)
    rc = proc.wait()
    _rm(job["preview"])                         # (the last picture of the tape isn't kept)
    st.update(state="idle", error="" if rc in (0, 255, -15) else "\n".join(tail[-4:]))
    _write(status_path, st)


if __name__ == "__main__":
    mode, path = sys.argv[1], sys.argv[2]
    job = json.load(open(path))
    status = os.path.join(os.path.dirname(path), "status.json")
    if mode == "record":
        record(job, status)
    elif mode == "preview":
        preview(job, status)
    elif mode == "enhance":                     # <HOME>/queue/<item>.json
        home = os.path.dirname(os.path.dirname(path))
        enhance(job, os.path.join(home, "enhance.json"))
        try:
            os.unlink(path)
        except OSError:
            pass
    else:
        sys.exit("record, preview or enhance")
