"""Photo metadata worker: reads date taken, size, camera and GPS position of photos and videos.

Runs as the unprivileged account cyn-thumb (like thumbworker.py), started once per index run by photos.py.
It can't open any file itself: photos.py opens each file (after its own checks, without following links)
and passes the descriptor over a Unix socket. One request per message ("image" or "video" + one fd), one
JSON line back. Image headers are read with Pillow (no pixels decoded), videos with ffprobe.

    python3 -m cynthology.photoworker <socket fd>
"""
import json
import os
import socket
import subprocess
import sys
from datetime import datetime, timezone


def _ratio(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        try:
            return float(v[0]) / float(v[1])
        except (TypeError, ValueError, ZeroDivisionError, IndexError):
            return 0.0


def _gps(g) -> tuple[float | None, float | None]:
    try:
        lat = sum(_ratio(x) / 60 ** i for i, x in enumerate(g[2])) * (-1 if str(g.get(1, "N")).upper().startswith("S") else 1)
        lon = sum(_ratio(x) / 60 ** i for i, x in enumerate(g[4])) * (-1 if str(g.get(3, "E")).upper().startswith("W") else 1)
    except (KeyError, TypeError, IndexError):
        return None, None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None, None
    return round(lat, 6), round(lon, 6)


def _exif_date(s) -> str | None:
    """'2024:05:06 07:08:09' -> '2024-05-06 07:08:09' (camera local time, as shown)."""
    try:
        d = datetime.strptime(str(s).strip().replace("\x00", "")[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return d.strftime("%Y-%m-%d %H:%M:%S") if 1900 < d.year < 2200 else None


def image(fd: int) -> dict:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 400_000_000
    with os.fdopen(os.dup(fd), "rb") as f:
        try:
            img = Image.open(f)
        except Exception:
            return video(fd)                         # (HEIC/AVIF without a Pillow plugin: ffprobe knows the size)
        w, h = img.size
        out = {"w": w, "h": h}
        try:
            ex = img.getexif()
        except Exception:
            return out
        if ex.get(274) in (5, 6, 7, 8):              # (rotated 90°: shown the other way round)
            out["w"], out["h"] = h, w
        sub = {}
        try:
            sub = ex.get_ifd(0x8769)
        except Exception:
            pass
        out["taken"] = _exif_date(sub.get(36867) or sub.get(36868) or ex.get(306) or "")
        make, model = str(ex.get(271) or "").strip("\x00 "), str(ex.get(272) or "").strip("\x00 ")
        out["camera"] = (model if model.lower().startswith(make.lower().split(" ")[0]) else f"{make} {model}").strip()[:80] if (make or model) else ""
        try:
            out["lat"], out["lon"] = _gps(ex.get_ifd(0x8825))
        except Exception:
            pass
        return out


def video(fd: int) -> dict:
    os.lseek(fd, 0, os.SEEK_SET)
    r = subprocess.run(["ffprobe", "-v", "error", "-fd", str(fd), "-show_entries",
                        "format=duration:format_tags=creation_time,location,com.apple.quicktime.location.ISO6709,"
                        "com.apple.quicktime.model,com.android.model:stream=width,height,codec_type:stream_tags=rotate",
                        "-of", "json", "fd:"], capture_output=True, text=True, pass_fds=(fd,), timeout=30)
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        return {}
    out = {}
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    if v:
        out["w"], out["h"] = int(v.get("width") or 0), int(v.get("height") or 0)
        if str((v.get("tags") or {}).get("rotate", "0")) in ("90", "270", "-90"):
            out["w"], out["h"] = out["h"], out["w"]
    fmt = d.get("format") or {}
    try:
        out["duration"] = round(float(fmt.get("duration") or 0), 1)
    except ValueError:
        pass
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    ct = tags.get("creation_time")
    if ct:
        try:
            t = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            if t.year > 1971:                          # (1970/1904: no date set)
                out["taken"] = t.astimezone().strftime("%Y-%m-%d %H:%M:%S") if t.tzinfo else t.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    loc = tags.get("com.apple.quicktime.location.iso6709") or tags.get("location") or ""
    import re
    m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", loc)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0):
            out["lat"], out["lon"] = round(lat, 6), round(lon, 6)
    out["camera"] = (tags.get("com.apple.quicktime.model") or tags.get("com.android.model") or "")[:80]
    return out


def thumb(kind: str, fd: int) -> dict:
    """A 256 px WebP thumbnail (the same as File Station's), base64 in the reply."""
    import base64
    import io
    from . import thumbworker as tw
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 200_000_000
    tw.FD = fd
    os.lseek(fd, 0, os.SEEK_SET)
    if kind == "thumb-video":
        data = tw._webp(Image.open(io.BytesIO(tw._ffmpeg_frame(256, "00:00:02"))), 256)
    else:
        with os.fdopen(os.dup(fd), "rb") as f:
            try:
                img = Image.open(f)
                img.draft("RGB", (256, 256))
                data = tw._webp(img, 256)
            except Exception:
                os.lseek(fd, 0, os.SEEK_SET)
                data = tw._webp(Image.open(io.BytesIO(tw._ffmpeg_frame(256, None))), 256)
    return {"webp": base64.b64encode(data).decode()}


def main() -> None:
    sock = socket.socket(fileno=int(sys.argv[1]))
    while True:
        try:
            msg, fds, _, _ = socket.recv_fds(sock, 16, 1)
        except OSError:
            return
        if not msg:
            return
        out = {}
        for fd in fds:
            try:
                k = msg.decode()
                if k == "faces":
                    from .facework import faces
                    out = faces(fd)
                else:
                    out = thumb(k, fd) if k.startswith("thumb") else (video if k == "video" else image)(fd)
            except Exception as e:                    # (a broken file: no details, the next one goes on)
                out = {"error": str(e)[:200]}
            finally:
                os.close(fd)
        sock.sendall(json.dumps(out).encode() + b"\n")


if __name__ == "__main__":
    main()
