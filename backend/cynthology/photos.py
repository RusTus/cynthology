"""Photos: a timeline of the photos and videos on the NAS, albums, favorites, folders.

What's in it:
  - personal space: every user's own <home>/Photos folder (only they see it - administrators too)
  - shared space: shared folders the administrator chooses (default: one named "photo"/"photos"); a user
    sees what's in the shared folders they may open - the same permissions as File Station
The photos stay where they are; an index (SQLite, <state>/photos.db) keeps date taken, size, camera and
position. It's brought up to date hourly (cynthology-photos.timer), after settings change and on request.
Every folder is walked relative to its opened parent without following links (os.fwalk), and each file is
opened with O_NOFOLLOW; reading the details (Pillow/ffprobe) happens in photoworker.py as cyn-thumb, never
as root. Thumbnails come from File Station's previews (preview.py: same unprivileged worker, same cache).
"""
import json
import os
import pwd
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import files, preview, safepath
from . import shares as shares_mod
from .auth import require_admin
from .privileges import require_app
from .util import DEV, run, STATE_DIR, write_json

router = APIRouter(prefix="/api/photos", tags=["photos"])
APP_USER = require_app("photos")
DB = os.path.join(STATE_DIR, "photos.db")
CFG = os.path.join(STATE_DIR, "photos.json")
UNIT = "cynthology-photos"
PERSONAL = "Photos"
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif", ".tif", ".tiff", ".bmp"}
VIDEO = {".mp4", ".m4v", ".mov", ".3gp", ".mkv", ".webm", ".avi", ".mts", ".m2ts"}
_lock = threading.Lock()


def config() -> dict:
    try:
        c = json.load(open(CFG))
    except (OSError, ValueError):
        c = {}
    return {"shares": c.get("shares"), "personal": c.get("personal", True)}


def _db() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    new = not os.path.exists(DB)
    c = sqlite3.connect(DB, timeout=30)
    if new:
        os.chmod(DB, 0o600)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA secure_delete=ON")       # (deleted names/text are overwritten, not left in free pages)
    c.executescript("""
      CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, space TEXT, rel TEXT, size INTEGER, mtime INTEGER, kind TEXT,
        taken TEXT, w INTEGER, h INTEGER, camera TEXT, lat REAL, lon REAL, duration REAL, UNIQUE(space, rel));
      CREATE INDEX IF NOT EXISTS items_taken ON items(taken DESC);
      CREATE TABLE IF NOT EXISTS favs (user TEXT, item INTEGER, PRIMARY KEY(user, item));
      CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY, owner TEXT, name TEXT, created INTEGER);
      CREATE TABLE IF NOT EXISTS album_items (album INTEGER, item INTEGER, added INTEGER, PRIMARY KEY(album, item));
      CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
    """)
    return c


# ---------- what is indexed ----------

def shared_spaces() -> list[dict]:
    want = config()["shares"]
    out = []
    for s in shares_mod.load():
        if s.get("homes") or s.get("usb") or s.get("encrypted"):
            continue     # (encrypted folders never: their pictures' details would sit unencrypted on the system disk)
        if (s["name"] in want) if want is not None else s["name"].lower() in ("photo", "photos"):
            out.append({"space": "s:" + s["name"], "root": os.path.realpath(s["path"]), "share": s})
    return out


def personal_spaces() -> list[dict]:
    """Each user's <home>/Photos (only real accounts; the folder itself must not be a link)."""
    h = shares_mod.homes_share()
    if not h or not config()["personal"]:
        return []
    base = os.path.realpath(h["path"])
    out = []
    try:
        names = os.listdir(base)
    except OSError:
        return []
    for n in names:
        if n.startswith((".", "#", "@")):
            continue
        try:
            if not DEV:
                pwd.getpwnam(n)
            if not stat.S_ISDIR(os.lstat(os.path.join(base, n)).st_mode):
                continue
        except (KeyError, OSError):
            continue
        out.append({"space": "h:" + n.lower(), "root": os.path.join(base, n), "sub": PERSONAL, "user": n})
    return out


def _space_root(space: str) -> tuple[str, str]:
    """(root to check against, folder the space's relative paths start from)."""
    if space.startswith("h:"):
        home = shares_mod.home_path(next((p["user"] for p in personal_spaces() if p["space"] == space), space[2:]))
        if not home:
            raise HTTPException(404, "the user home service is off")
        return home, os.path.join(home, PERSONAL)
    s = next((x for x in shared_spaces() if x["space"] == space), None)
    if not s:
        raise HTTPException(404, "that shared folder isn't in Photos")
    return s["root"], s["root"]


def visible_spaces(user: dict) -> dict[str, str]:
    """space -> label, for what this user may see."""
    out = {f"h:{user['user'].lower()}": "personal"}
    for s in shared_spaces():
        if files.access(user, s["share"]):
            out[s["space"]] = "shared"
    return out


# ---------- the metadata worker ----------

class _Worker:
    def __init__(self):
        self.proc = None
        self.sock = None

    def start(self):
        a, b = socket.socketpair()
        backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [sys.executable, "-m", "cynthology.photoworker", str(b.fileno())]
        if not DEV:
            cmd = ["setpriv", "--reuid=cyn-thumb", "--regid=cyn-thumb", "--clear-groups", "--no-new-privs",
                   "--inh-caps=-all", "--bounding-set=-all", "--", "prlimit", "--as=2147483648", "--"] + cmd
        self.proc = subprocess.Popen(cmd, pass_fds=(b.fileno(),), cwd=backend, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     env={"PATH": "/usr/bin:/bin", "PYTHONPATH": backend, "HOME": "/nonexistent"})
        b.close()
        self.sock = a
        self.sock.settimeout(60)
        self.buf = b""

    def stop(self):
        if self.sock:
            self.sock.close()
        if self.proc:
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = self.sock = None

    def ask(self, kind: str, fd: int) -> dict:
        if not self.proc or self.proc.poll() is not None:
            self.stop()
            self.start()
        try:
            socket.send_fds(self.sock, [kind.encode()], [fd])
            while b"\n" not in self.buf:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise OSError("worker ended")
                self.buf += chunk
            line, self.buf = self.buf.split(b"\n", 1)
            return json.loads(line)
        except (OSError, ValueError):            # (stuck on a file or crashed: restart for the next one)
            if self.proc:
                self.proc.kill()
            self.stop()
            return {}


def _kind(name: str) -> str | None:
    ext = os.path.splitext(name)[1].lower()
    return "image" if ext in IMAGE else "video" if ext in VIDEO else None


def update_index(progress=None) -> dict:
    c = _db()
    w = _Worker()
    seen, added = set(), 0
    try:
        with c:
            for sp in shared_spaces() + personal_spaces():
                try:
                    top = os.open(sp["root"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                except OSError:
                    continue
                try:
                    if sp.get("sub"):                    # <home>/Photos itself: not through a link either
                        try:
                            sub = os.open(sp["sub"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=top)
                        except OSError:
                            continue
                        os.close(top)
                        top = sub
                    known = {rel: (i, size, mtime) for i, rel, size, mtime in
                             c.execute("SELECT id, rel, size, mtime FROM items WHERE space=?", (sp["space"],))}
                    for dirpath, dirs, fnames, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
                        dirs[:] = [d for d in dirs if not files._hidden(d) and not d.startswith("@") and d != ".snapshots"]
                        for name in fnames:
                            kind = _kind(name)
                            if not kind or files._hidden(name):
                                continue
                            rel = os.path.normpath(os.path.join(dirpath, name))
                            try:
                                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
                            except OSError:
                                continue
                            try:
                                st = os.fstat(fd)
                                if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
                                    continue
                                seen.add((sp["space"], rel))
                                old = known.get(rel)
                                if old and old[1] == st.st_size and old[2] == int(st.st_mtime):
                                    continue
                                m = w.ask(kind, fd)
                            finally:
                                os.close(fd)
                            taken = m.get("taken") or time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))
                            row = (st.st_size, int(st.st_mtime), kind, taken, int(m.get("w") or 0), int(m.get("h") or 0),
                                   m.get("camera") or "", m.get("lat"), m.get("lon"), m.get("duration"))
                            if old:
                                c.execute("UPDATE items SET size=?, mtime=?, kind=?, taken=?, w=?, h=?, camera=?, lat=?, lon=?, duration=? "
                                          "WHERE id=?", (*row, old[0]))
                            else:
                                c.execute("INSERT INTO items (space, rel, size, mtime, kind, taken, w, h, camera, lat, lon, duration) "
                                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (sp["space"], rel, *row))
                            added += 1
                            if progress and added % 200 == 0:
                                progress(added)
                finally:
                    os.close(top)
            _make_thumbs(c, w, seen, progress)
            gone = [i for i, sp_, rel in c.execute("SELECT id, space, rel FROM items") if (sp_, rel) not in seen]
            for i in gone:
                c.execute("DELETE FROM items WHERE id=?", (i,))
                c.execute("DELETE FROM favs WHERE item=?", (i,))
                c.execute("DELETE FROM album_items WHERE item=?", (i,))
            total = c.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            c.execute("INSERT OR REPLACE INTO meta VALUES ('updated', ?), ('total', ?)", (str(int(time.time())), str(total)))
    finally:
        w.stop()
        c.close()
    return {"updated": added, "removed": len(gone), "total": total}


def _make_thumbs(c: sqlite3.Connection, w: "_Worker", seen: set, progress=None) -> int:
    """Small thumbnails made ahead of time (same cache as File Station), newest photos first - the timeline
    then shows at once instead of starting one worker per picture."""
    import base64
    made = 0
    roots: dict[str, tuple[str, str]] = {}
    for space, rel, kind in c.execute("SELECT space, rel, kind FROM items ORDER BY taken DESC").fetchall():
        if (space, rel) not in seen:
            continue
        try:
            if space not in roots:
                roots[space] = _space_root(space)
            root, base = roots[space]
            full = os.path.join(base, rel)
            st = os.stat(full, follow_symlinks=False)
            path = preview.cache_path(full, st, 256)
            if os.path.exists(path):
                continue
            fd = safepath.open_file(os.path.realpath(root), full, os.O_RDONLY | os.O_NONBLOCK)
        except (HTTPException, OSError):
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                continue
            r = w.ask("thumb-video" if kind == "video" else "thumb", fd)
        finally:
            os.close(fd)
        if r.get("webp"):
            try:
                preview.store_thumb(path, base64.b64decode(r["webp"]))
                made += 1
            except OSError:
                pass
        if progress and made and made % 200 == 0:
            progress(made)
    return made


# ---------- browsing ----------

def _item_out(r) -> dict:
    return {"id": r[0], "taken": r[1], "kind": r[2], "w": r[3], "h": r[4], "duration": r[5], "fav": bool(r[6])}


class _Q:
    """WHERE clause for the items a user may see (optionally narrowed)."""
    def __init__(self, user: dict, space: str = "all"):
        vis = visible_spaces(user)
        if space == "personal":
            vis = {k: v for k, v in vis.items() if v == "personal"}
        elif space == "shared":
            vis = {k: v for k, v in vis.items() if v == "shared"}
        elif space != "all":
            vis = {k: v for k, v in vis.items() if k == space}
        self.spaces = sorted(vis)
        self.where = f"i.space IN ({','.join('?' * len(self.spaces))})" if self.spaces else "0"
        self.args = list(self.spaces)


def _check_item(c: sqlite3.Connection, user: dict, iid: int) -> tuple:
    r = c.execute("SELECT id, space, rel, kind, size, taken, w, h, camera, lat, lon, duration, mtime FROM items WHERE id=?", (iid,)).fetchone()
    if not r or r[1] not in visible_spaces(user):
        raise HTTPException(404, "no such photo")
    return r


@router.get("/status")
def status(user=Depends(APP_USER)):
    st = {"indexing": not DEV and subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0}
    if os.path.exists(DB):
        c = _db()
        st.update({k: int(v) for k, v in c.execute("SELECT k, v FROM meta")})
        c.close()
    home = shares_mod.home_path(user["user"])
    return {**st, "admin": bool(user.get("admin")), "config": config(),
            "shared": [s["space"][2:] for s in shared_spaces()],
            "shares": [s["name"] for s in shares_mod.load() if not s.get("homes") and not s.get("usb") and not s.get("encrypted")],
            "personal_folder": f"home/{PERSONAL}" if home and config()["personal"] else None}


@router.get("/items")
def items(space: str = "all", fav: bool = False, album: int = 0, folder: str = "", offset: int = 0, limit: int = 300,
          user=Depends(APP_USER)):
    if not os.path.exists(DB):
        return {"items": [], "total": 0}
    me = user["user"].lower()
    q = _Q(user, space)
    where, wargs = q.where, list(q.args)
    if fav:
        where += " AND f.user IS NOT NULL"
    if folder:
        sp, _, rel = folder.partition("|")
        esc = rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        prefix = esc + "/" if rel and rel != "." else ""
        where += " AND i.space = ? AND i.rel LIKE ? ESCAPE '\\' AND i.rel NOT LIKE ? ESCAPE '\\'"
        wargs += [sp, prefix + "%", prefix + "%/%"]
    c = _db()
    try:
        join, jargs = "", []
        if album:
            _own_album(c, user, album)
            join, jargs = " JOIN album_items a ON a.item = i.id AND a.album = ?", [album]
        base = f"FROM items i{join} LEFT JOIN favs f ON f.item = i.id AND f.user = ? WHERE {where}"
        params = jargs + [me] + wargs
        total = c.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        rows = c.execute(f"SELECT i.id, i.taken, i.kind, i.w, i.h, i.duration, f.user {base} ORDER BY i.taken DESC, i.id DESC "
                         "LIMIT ? OFFSET ?", (*params, max(1, min(limit, 1000)), max(0, offset))).fetchall()
    finally:
        c.close()
    return {"items": [_item_out(r) for r in rows], "total": total}


@router.get("/folders")
def folders(space: str = "all", user=Depends(APP_USER)):
    if not os.path.exists(DB):
        return []
    q = _Q(user, space)
    c = _db()
    try:
        rows = c.execute(f"SELECT i.space, i.rel, i.id, i.taken FROM items i WHERE {q.where} ORDER BY i.taken DESC", q.args).fetchall()
    finally:
        c.close()
    out: dict[tuple, dict] = {}
    for sp, rel, iid, taken in rows:
        d = os.path.dirname(rel) or "."
        k = (sp, d)
        if k not in out:
            label = ("Photos" if sp.startswith("h:") else sp[2:]) + ("" if d == "." else "/" + d)
            out[k] = {"key": f"{sp}|{d}", "name": label, "count": 0, "cover": iid, "latest": taken}
        out[k]["count"] += 1
    return sorted(out.values(), key=lambda x: x["name"].lower())


def _file_of(r: tuple) -> tuple[str, str]:
    root, base = _space_root(r[1])
    return root, os.path.join(base, r[2])


@router.get("/item/{iid}")
def item(iid: int, user=Depends(APP_USER)):
    c = _db()
    try:
        r = _check_item(c, user, iid)
        fav = bool(c.execute("SELECT 1 FROM favs WHERE user=? AND item=?", (user["user"].lower(), iid)).fetchone())
        albums = [a for (a,) in c.execute("SELECT a.album FROM album_items a JOIN albums b ON b.id=a.album WHERE a.item=? AND b.owner=?",
                                          (iid, user["user"].lower()))]
    finally:
        c.close()
    path = (f"home/{PERSONAL}/" if r[1].startswith("h:") else r[1][2:] + "/") + r[2]
    return {"id": r[0], "name": os.path.basename(r[2]), "path": path, "folder": os.path.dirname(path), "kind": r[3], "size": r[4],
            "taken": r[5], "w": r[6], "h": r[7], "camera": r[8], "lat": r[9], "lon": r[10], "duration": r[11], "fav": fav,
            "albums": albums, "personal": r[1].startswith("h:")}


@router.get("/thumb/{iid}")
def thumb(iid: int, size: int = 256, user=Depends(APP_USER)):
    c = _db()
    try:
        r = _check_item(c, user, iid)
    finally:
        c.close()
    root, full = _file_of(r)
    data = preview.make_thumb(full, 1600 if size > 256 else 256, root=os.path.realpath(root))
    return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=604800", **preview.SANDBOX})


@router.get("/original/{iid}")
def original(iid: int, download: bool = False, user=Depends(APP_USER)):
    c = _db()
    try:
        r = _check_item(c, user, iid)
    finally:
        c.close()
    root, full = _file_of(r)
    import mimetypes
    from urllib.parse import quote
    name = os.path.basename(full)
    disp = f"attachment; filename*=UTF-8''{quote(name)}" if download else "inline"
    return files.file_response(os.path.realpath(root), full, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                               headers={**preview.SANDBOX, "Content-Disposition": disp})


@router.post("/stream/{iid}")
def stream(iid: int, user=Depends(APP_USER)):
    """A link the browser's video player can use (it can't send our Authorization header)."""
    c = _db()
    try:
        r = _check_item(c, user, iid)
    finally:
        c.close()
    root, full = _file_of(r)
    return {"url": preview.new_stream(os.path.realpath(root), full)}


@router.post("/fav/{iid}")
def add_fav(iid: int, user=Depends(APP_USER)):
    c = _db()
    try:
        _check_item(c, user, iid)
        with c:
            c.execute("INSERT OR IGNORE INTO favs VALUES (?, ?)", (user["user"].lower(), iid))
    finally:
        c.close()
    return {"ok": True}


@router.delete("/fav/{iid}")
def del_fav(iid: int, user=Depends(APP_USER)):
    c = _db()
    try:
        with c:
            c.execute("DELETE FROM favs WHERE user=? AND item=?", (user["user"].lower(), iid))
    finally:
        c.close()
    return {"ok": True}


# ---------- albums (each user's own) ----------

class AlbumName(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class Ids(BaseModel):
    ids: list[int] = Field(..., max_length=5000)


def _own_album(c: sqlite3.Connection, user: dict, aid: int) -> None:
    if not c.execute("SELECT 1 FROM albums WHERE id=? AND owner=?", (aid, user["user"].lower())).fetchone():
        raise HTTPException(404, "no such album")


@router.get("/albums")
def albums(user=Depends(APP_USER)):
    if not os.path.exists(DB):
        return []
    vis = list(visible_spaces(user))
    c = _db()
    try:
        out = []
        for aid, name, created in c.execute("SELECT id, name, created FROM albums WHERE owner=? ORDER BY name COLLATE NOCASE",
                                            (user["user"].lower(),)).fetchall():
            rows = c.execute(f"SELECT i.id FROM album_items a JOIN items i ON i.id=a.item WHERE a.album=? AND i.space IN ({','.join('?' * len(vis))}) "
                             "ORDER BY i.taken DESC", (aid, *vis)).fetchall()
            out.append({"id": aid, "name": name, "count": len(rows), "cover": rows[0][0] if rows else None})
        return out
    finally:
        c.close()


@router.post("/albums")
def new_album(body: AlbumName, user=Depends(APP_USER)):
    c = _db()
    try:
        with c:
            aid = c.execute("INSERT INTO albums (owner, name, created) VALUES (?,?,?)",
                            (user["user"].lower(), body.name.strip(), int(time.time()))).lastrowid
    finally:
        c.close()
    return {"id": aid}


@router.put("/albums/{aid}")
def rename_album(aid: int, body: AlbumName, user=Depends(APP_USER)):
    c = _db()
    try:
        _own_album(c, user, aid)
        with c:
            c.execute("UPDATE albums SET name=? WHERE id=?", (body.name.strip(), aid))
    finally:
        c.close()
    return {"ok": True}


@router.delete("/albums/{aid}")
def delete_album(aid: int, user=Depends(APP_USER)):
    """The album only - the photos stay."""
    c = _db()
    try:
        _own_album(c, user, aid)
        with c:
            c.execute("DELETE FROM album_items WHERE album=?", (aid,))
            c.execute("DELETE FROM albums WHERE id=?", (aid,))
    finally:
        c.close()
    return {"ok": True}


@router.post("/albums/{aid}/items")
def add_to_album(aid: int, body: Ids, user=Depends(APP_USER)):
    c = _db()
    try:
        _own_album(c, user, aid)
        vis = visible_spaces(user)
        n = 0
        with c:
            for iid in body.ids:
                r = c.execute("SELECT space FROM items WHERE id=?", (iid,)).fetchone()
                if r and r[0] in vis:
                    n += c.execute("INSERT OR IGNORE INTO album_items VALUES (?,?,?)", (aid, iid, int(time.time()))).rowcount
    finally:
        c.close()
    return {"added": n}


@router.post("/albums/{aid}/remove")
def remove_from_album(aid: int, body: Ids, user=Depends(APP_USER)):
    c = _db()
    try:
        _own_album(c, user, aid)
        with c:
            for iid in body.ids:
                c.execute("DELETE FROM album_items WHERE album=? AND item=?", (aid, iid))
    finally:
        c.close()
    return {"ok": True}


def remove_user(name: str) -> None:
    """A deleted account's albums and favorites (its own photos leave the index with its home folder)."""
    if not os.path.exists(DB):
        return
    c = _db()
    try:
        with c:
            for (aid,) in c.execute("SELECT id FROM albums WHERE owner=?", (name.lower(),)).fetchall():
                c.execute("DELETE FROM album_items WHERE album=?", (aid,))
            c.execute("DELETE FROM albums WHERE owner=?", (name.lower(),))
            c.execute("DELETE FROM favs WHERE user=?", (name.lower(),))
            c.execute("DELETE FROM items WHERE space=?", ("h:" + name.lower(),))
    finally:
        c.close()


# ---------- settings / indexing ----------

class Settings(BaseModel):
    shares: list[str] | None = None      # None: a shared folder named "photo" or "photos"
    personal: bool = True


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    write_json(CFG, body.model_dump())
    _start_index()
    return {"ok": True}


_last_request = 0.0


@router.post("/refresh")
def refresh(user=Depends(APP_USER)):
    """Look for new photos now (anyone; at most once a minute)."""
    global _last_request
    with _lock:
        if time.time() - _last_request < 60:
            return {"ok": True, "started": False}
        _last_request = time.time()
    _start_index()
    return {"ok": True, "started": True}


def _start_index() -> None:
    if DEV:
        update_index()
        return
    # (the installed service - also what the hourly timer starts, so two runs never overlap)
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemctl", "start", "--no-block", UNIT + ".service"])



def forget_share(name: str) -> None:
    """A folder became encrypted: its pictures' details go from the index now, the freed pages are overwritten
    (secure_delete) and the database rewritten, so nothing stays readable on disk."""
    if not os.path.exists(DB):
        return
    c = _db()
    try:
        ids = [r[0] for r in c.execute("SELECT id FROM items WHERE space=?", ("s:" + name,))]
        for i in ids:
            c.execute("DELETE FROM favs WHERE item=?", (i,))
            c.execute("DELETE FROM album_items WHERE item=?", (i,))
        c.execute("DELETE FROM items WHERE space=?", ("s:" + name,))
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("VACUUM")
    finally:
        c.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["index"]:
        print(update_index())
