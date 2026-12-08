"""Tape Capture's recorder: runs ffmpeg on a USB video capture stick (VHS, camcorder, anything with yellow/red/white
plugs) and turns the recording into ready-to-play MP4 files. Runs as its own systemd unit (cyn-capture, account
cyn-capture), so it carries on when the web interface restarts. No imports from the rest of Cynthology: the account
can only read its job file and write to its folder.

    capworker.py record <job.json>    record until stopped (SIGINT), the end of the tape, or the time limit
    capworker.py preview <job.json>   just the live picture and "is there sound" (about 40 seconds)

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
    graph = (f"[0:v]{video_chain(job)},split=2[v0][p0];[v0]freezedetect=n=0.003:d={BLANK_DETECT}[v];"
             f"[p0]fps=1,scale=480:-2[p]")
    if has_audio:
        graph += f";[1:a]aresample=async=1000,silencedetect=n=-45dB:d={BLANK_DETECT}[a]"
    a = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-stats_period", "1", *input_args(job),
         "-filter_complex", graph, "-map", "[v]", *(["-map", "[a]"] if has_audio else []),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(int(job.get("crf", 20))), "-g", "60",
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
    st.update(state="done", files=[os.path.basename(p) for p in done], finished=time.time(),
              size=sum(os.path.getsize(p) for p in done))
    _write(status_path, st)
    try:
        with open(os.path.join(os.path.dirname(status_path), "history.jsonl"), "a") as f:
            f.write(json.dumps({k: st[k] for k in ("title", "started", "finished", "seconds", "files", "size", "why", "error")}
                               | {"folder": job.get("folder_label", "")}) + "\n")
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
    else:
        sys.exit("record or preview")
