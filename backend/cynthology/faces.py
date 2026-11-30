"""People in Photos: faces found in the photos, grouped by person.

Off until an administrator turns it on (Photos > Settings). Then, once: OpenCV (Debian's python3-opencv) is
installed and two open models (opencv_zoo, Apache-2.0) are downloaded and checked against fixed SHA-256
sums. From then on each index run looks at new photos in the unprivileged worker (facework.py) and keeps,
per face: where it is, a fingerprint (128 numbers), and a small picture - in photos.db (root only).
Nothing leaves the NAS.

Each person belongs to one "scope": a user's own Photos folder (only that user sees and names them) or the
shared folders (everyone sees them in the photos they may open; administrators name them).
"""
import hashlib
import os
import shutil
import sqlite3
import subprocess
import urllib.request

from .util import DEV, STATE_DIR

MODEL_DIR = os.path.join(STATE_DIR, "photo-models")
_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"
MODELS = [  # (file, where from, size, sha256)
    ("face_detection_yunet_2023mar.onnx", _ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx", 232589,
     "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    ("face_recognition_sface_2021dec.onnx", _ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx", 38696353,
     "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
]
SAME = 0.42          # how alike two fingerprints must be (cosine) to be the same person; SFace's own guide says 0.363
NOBODY = 0           # person of a face someone took out of a person ("not this person"): never grouped again
SHOW_FROM = 3        # a person shows up in People with this many photos (or a name)
SETUP_UNIT = "cynthology-photos-faces"
SETUP_LOG = os.path.join(STATE_DIR, "photos-faces.log")


def scope_of(space: str) -> str:
    return space if space.startswith("h:") else "shared"


# ---------- setting up ----------

def installed() -> bool:
    """Debian's python3-opencv is there (checked by its files: importing it in the web service would be slow)."""
    import glob
    return DEV or bool(glob.glob("/usr/lib/python3/dist-packages/cv2*"))


def models_ok() -> bool:
    return all(os.path.isfile(os.path.join(MODEL_DIR, f)) and os.path.getsize(os.path.join(MODEL_DIR, f)) == size
               for f, _, size, _ in MODELS)


def ready(cfg: dict) -> bool:
    return bool(cfg.get("faces")) and installed() and models_ok()


def setting_up() -> bool:
    return not DEV and subprocess.run(["systemctl", "is-active", "--quiet", SETUP_UNIT]).returncode == 0


def setup_state() -> dict:
    try:
        tail = open(SETUP_LOG).read().strip().splitlines()[-1:]
    except OSError:
        tail = []
    return {"installed": installed(), "models": models_ok(), "busy": setting_up(), "last": tail[0] if tail else ""}


def setup() -> None:
    """Install OpenCV and fetch the models (run as its own unit: takes a few minutes)."""
    def log(msg):
        print(msg, flush=True)
    if not installed():
        log("Installing OpenCV…")
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        r = subprocess.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "python3-opencv"], env=env)
        if r.returncode != 0:
            subprocess.run(["apt-get", "update", "-q"], env=env)
            r = subprocess.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "python3-opencv"], env=env)
        if r.returncode != 0:
            raise SystemExit("Couldn't install OpenCV (python3-opencv) - is the NAS online?")
    os.makedirs(MODEL_DIR, mode=0o755, exist_ok=True)
    os.chmod(MODEL_DIR, 0o755)               # (the worker account reads them)
    for name, url, size, sha in MODELS:
        dst = os.path.join(MODEL_DIR, name)
        if os.path.isfile(dst) and os.path.getsize(dst) == size and _sha(dst) == sha:
            continue
        log(f"Downloading {name}…")
        tmp = dst + ".part"
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        if os.path.getsize(tmp) != size or _sha(tmp) != sha:
            os.remove(tmp)
            raise SystemExit(f"{name}: the download isn't the expected file - not used")
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    log("Ready")


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def start_setup() -> None:
    from .util import run
    run(["systemctl", "reset-failed", SETUP_UNIT], check=False)
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    run(["systemd-run", "--unit", SETUP_UNIT, "--collect", "-p", f"WorkingDirectory={backend}",
         "-p", f"StandardOutput=file:{SETUP_LOG}", "-p", f"StandardError=append:{SETUP_LOG}",
         "/usr/bin/python3", "-m", "cynthology.photos", "setup-faces"])


# ---------- finding faces ----------

def scan(c: sqlite3.Connection, w, seen: set, space_root, progress=None) -> int:
    """Faces in the photos not looked at yet (newest first). Saved as it goes: a big library takes a while."""
    import base64
    from fastapi import HTTPException
    from . import safepath
    done = 0
    roots: dict[str, tuple[str, str]] = {}
    rows = c.execute("SELECT id, space, rel FROM items WHERE kind='image' AND faces_done BETWEEN -2 AND 0 "
                     "ORDER BY faces_done DESC, taken DESC").fetchall()
    for iid, space, rel in rows:
        if (space, rel) not in seen:
            continue
        try:
            if space not in roots:
                roots[space] = space_root(space)
            root, base = roots[space]
            fd = safepath.open_file(os.path.realpath(root), os.path.join(base, rel), os.O_RDONLY | os.O_NONBLOCK)
        except (HTTPException, OSError):
            continue
        try:
            r = w.ask("faces", fd, timeout=300)    # (a slow NAS CPU, a huge picture: give it time)
        finally:
            os.close(fd)
        if "faces" not in r:
            # the worker failed or gave up on this one: tried again next time, at most 3 times
            c.execute("UPDATE items SET faces_done=faces_done-1 WHERE id=?", (iid,))
            continue
        c.execute("DELETE FROM faces WHERE item=?", (iid,))
        for f in r.get("faces") or []:
            try:
                emb, thumb = base64.b64decode(f["emb"]), base64.b64decode(f["thumb"])
                x, y, fw, fh = (float(v) for v in f["box"])
            except (KeyError, ValueError, TypeError):
                continue
            if len(emb) != 128 * 4:
                continue
            c.execute("INSERT INTO faces (item, scope, x, y, w, h, score, emb, thumb) VALUES (?,?,?,?,?,?,?,?,?)",
                      (iid, scope_of(space), x, y, fw, fh, float(f.get("score") or 0), emb, thumb))
        c.execute("UPDATE items SET faces_done=1 WHERE id=?", (iid,))
        done += 1
        if done % 50 == 0:
            c.commit()
            if progress:
                progress(done)
    return done


# ---------- grouping ----------

def cluster(c: sqlite3.Connection) -> int:
    """Each face not in a person yet joins the most alike person of its scope, or starts a new one."""
    import numpy as np
    assigned = 0
    for (scope,) in c.execute("SELECT DISTINCT scope FROM faces WHERE person IS NULL").fetchall():
        pids, sums = [], []
        for pid in [r[0] for r in c.execute("SELECT id FROM persons WHERE scope=?", (scope,))]:
            embs = [np.frombuffer(e, np.float32) for (e,) in c.execute("SELECT emb FROM faces WHERE person=?", (pid,))]
            if embs:
                pids.append(pid)
                sums.append(np.sum(embs, axis=0))
        cent = np.array([s / (np.linalg.norm(s) or 1) for s in sums], np.float32).reshape(-1, 128)
        sums = list(sums)
        for fid, emb in c.execute("SELECT id, emb FROM faces WHERE scope=? AND person IS NULL ORDER BY score DESC, id", (scope,)).fetchall():
            e = np.frombuffer(emb, np.float32)
            k = -1
            if len(pids):
                sims = cent @ e
                k = int(np.argmax(sims))
                if sims[k] < SAME:
                    k = -1
            if k < 0:
                pid = c.execute("INSERT INTO persons (scope, cover) VALUES (?, ?)", (scope, fid)).lastrowid
                pids.append(pid)
                sums.append(e.copy())
                cent = np.vstack([cent, e[None, :]])
                k = len(pids) - 1
            else:
                sums[k] = sums[k] + e
                cent[k] = sums[k] / (np.linalg.norm(sums[k]) or 1)
            c.execute("UPDATE faces SET person=? WHERE id=?", (pids[k], fid))
            assigned += 1
    return assigned


def tidy(c: sqlite3.Connection) -> None:
    """People without faces go (unless named); a person's picture is its clearest face."""
    c.execute("DELETE FROM persons WHERE name='' AND id NOT IN (SELECT DISTINCT person FROM faces WHERE person IS NOT NULL)")
    c.execute("UPDATE persons SET cover=(SELECT f.id FROM faces f WHERE f.person=persons.id ORDER BY f.score DESC, f.w DESC LIMIT 1) "
              "WHERE cover IS NULL OR cover NOT IN (SELECT id FROM faces WHERE person=persons.id)")


def purge(c: sqlite3.Connection) -> None:
    """Face recognition turned off: every face and person goes, and the freed space is overwritten."""
    c.execute("DELETE FROM faces")
    c.execute("DELETE FROM persons")
    c.execute("UPDATE items SET faces_done=0")
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.execute("VACUUM")
