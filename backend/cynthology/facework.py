"""Faces in one photo: where they are, and a fingerprint of each (to find the same person again).

Runs inside photoworker.py as the unprivileged account cyn-thumb (decoding pictures from users is never
done as root). OpenCV's YuNet finds the faces, SFace makes a 128-number fingerprint of each; both models
are open (Apache-2.0, opencv_zoo) and stay on the NAS - nothing is sent anywhere.
"""
import base64
import io
import os

MAX_SIDE = int(os.environ.get("CYN_FACE_SIDE") or 640)   # pictures are shrunk to this first (YuNet's sweet spot; fast)
MIN_FACE = max(16, MAX_SIDE * 28 // 640)                 # px at that size: smaller faces are too blurry to tell apart
MIN_SCORE = 0.82

_models = None


def _load():
    global _models
    if _models is None:
        import cv2
        cv2.setNumThreads(1)
        d = os.environ.get("CYN_FACE_MODELS", "/var/lib/cynthology/photo-models")
        det = cv2.FaceDetectorYN.create(os.path.join(d, "face_detection_yunet_2023mar.onnx"), "", (320, 320), MIN_SCORE, 0.3, 50)
        rec = cv2.FaceRecognizerSF.create(os.path.join(d, "face_recognition_sface_2021dec.onnx"), "")
        _models = (cv2, det, rec)
    return _models


def _picture(fd: int):
    """The photo as an RGB Pillow image, turned upright, at most MAX_SIDE px."""
    from PIL import Image, ImageOps
    from . import thumbworker as tw
    Image.MAX_IMAGE_PIXELS = 200_000_000
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(os.dup(fd), "rb") as f:
        try:
            img = Image.open(f)
            img.draft("RGB", (MAX_SIDE, MAX_SIDE))
            img = ImageOps.exif_transpose(img).convert("RGB")
        except Exception:                  # (HEIC and others Pillow can't read: one frame through ffmpeg)
            tw.FD = fd
            os.lseek(fd, 0, os.SEEK_SET)
            img = Image.open(io.BytesIO(tw._ffmpeg_frame(MAX_SIDE, None))).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    return img


def faces(fd: int) -> dict:
    import numpy as np
    cv2, det, rec = _load()
    img = _picture(fd)
    W, H = img.size
    bgr = np.ascontiguousarray(np.asarray(img)[:, :, ::-1])
    det.setInputSize((W, H))
    _, found = det.detect(bgr)
    out = []
    for f in (found if found is not None else [])[:40]:
        x, y, w, h, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[14])
        if min(w, h) < MIN_FACE or score < MIN_SCORE:
            continue
        emb = rec.feature(rec.alignCrop(bgr, f)).astype(np.float32).ravel()
        n = float(np.linalg.norm(emb))
        if not n:
            continue
        emb /= n
        # a square picture of the face (a bit of room around it) for the People list
        cx, cy, side = x + w / 2, y + h / 2, max(w, h) * 1.5
        box = (int(max(0, cx - side / 2)), int(max(0, cy - side / 2)), int(min(W, cx + side / 2)), int(min(H, cy + side / 2)))
        crop = img.crop(box).resize((160, 160))
        b = io.BytesIO()
        crop.save(b, "WEBP", quality=80)
        out.append({"box": [round(x / W, 4), round(y / H, 4), round(w / W, 4), round(h / H, 4)], "score": round(score, 3),
                    "emb": base64.b64encode(emb.tobytes()).decode(), "thumb": base64.b64encode(b.getvalue()).decode()})
    return {"faces": out}
