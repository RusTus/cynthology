"""Universal Search: find files by name - and, where turned on, by what's inside them - across all
the shared folders you can open.

An index (SQLite FTS5, root-only, <state>/search.db) of every shared folder that's turned on for it
(Universal Search > Settings; the 'homes' folders are left out). It is brought up to date every hour
(cairnstone-search.timer) and when asked: new and changed files are read again, gone ones removed.
Contents: text files, PDF (pdftotext) and Office documents (.docx/.xlsx/.pptx/.odt/.ods/.odp) up to a
size limit. Files belong to their users and can be anything: PDF text is extracted as 'nobody',
with the file handed over already open, and only a bounded amount of text is kept.
Results are filtered by the searcher's own permissions (the same check as File Station).
"""
import json
import os
import re
import sqlite3
import stat
import subprocess
import threading
import time
import zipfile

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import files, shares as shares_mod
from .auth import require_admin
from .util import DEV, run, STATE_DIR, write_json

router = APIRouter(prefix="/api/search", tags=["search"])
DB = os.path.join(STATE_DIR, "search.db")
CFG = os.path.join(STATE_DIR, "search.json")
UNIT = "cairnstone-search-index"
TEXT_EXT = {".txt", ".md", ".csv", ".log", ".json", ".xml", ".html", ".htm", ".ini", ".conf", ".yml", ".yaml", ".py", ".js",
            ".ts", ".sh", ".c", ".h", ".cpp", ".java", ".go", ".rs", ".php", ".sql", ".css", ".tex", ".srt", ".rtf"}
OFFICE_EXT = {".docx": "word/document.xml", ".xlsx": "xl/sharedStrings.xml", ".pptx": "ppt/slides/",
              ".odt": "content.xml", ".ods": "content.xml", ".odp": "content.xml"}
MAX_TEXT = 200_000                 # characters kept per file
_lock = threading.Lock()


def config() -> dict:
    try:
        c = json.load(open(CFG))
    except (OSError, ValueError):
        c = {}
    return {"shares": c.get("shares"), "contents": c.get("contents", True), "max_mb": int(c.get("max_mb", 50))}


def _db() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    new = not os.path.exists(DB)
    c = sqlite3.connect(DB, timeout=30)
    if new:
        os.chmod(DB, 0o600)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA secure_delete=ON")       # (deleted names/text are overwritten, not left in free pages)
    c.execute("CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, share TEXT, rel TEXT, size INTEGER, mtime INTEGER, "
              "is_dir INTEGER, UNIQUE(share, rel))")
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(name, body, tokenize='unicode61 remove_diacritics 2')")
    c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return c


DEFAULT_SKIP = {"docker", "surveillance"}    # (container internals and camera recordings: noise - unless chosen)


def indexed_shares() -> list[dict]:
    want = config()["shares"]
    # (encrypted folders never: their names and contents would sit unencrypted in the index on the system disk)
    return [s for s in shares_mod.load() if not s.get("homes") and not s.get("usb") and not s.get("encrypted")
            and (s["name"] in want if want is not None else s["name"] not in DEFAULT_SKIP)]


# ---------- reading what's in a file ----------

def _strip_xml(x: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip()


MAX_MEMBERS = 2000                 # Office files: zip entries looked at
MAX_INFLATE = 40 << 20             # ... and bytes unpacked, in total


def extract(dfd: int, name: str, ext: str, size: int, max_mb: int) -> str:
    """Text of a file for the index ('' if not a kind we read or too big). The file is opened relative to its
    folder (dir_fd), without following a link, and must be a regular file."""
    if size > max_mb << 20 or (ext not in TEXT_EXT and ext not in OFFICE_EXT and ext != ".pdf"):
        return ""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
    except OSError:
        return ""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ""
        if ext in TEXT_EXT:
            raw = os.read(fd, MAX_TEXT * 2)
            if b"\0" in raw[:4096]:
                return ""
            text = raw.decode("utf-8", "replace")
            return _strip_xml(text) if ext in (".html", ".htm", ".xml") else text[:MAX_TEXT]
        if ext in OFFICE_EXT:
            out, budget, inflated = [], MAX_TEXT, 0
            with os.fdopen(os.dup(fd), "rb") as f, zipfile.ZipFile(f) as z:
                infos = z.infolist()
                if len(infos) > MAX_MEMBERS * 5:
                    return ""
                for info in infos[:MAX_MEMBERS]:
                    want = OFFICE_EXT[ext]
                    if info.filename == want or (want.endswith("/") and info.filename.startswith(want) and info.filename.endswith(".xml")):
                        with z.open(info) as m:                    # (bounded reads: a "zip bomb" can't blow up)
                            chunk = m.read(min(4 << 20, MAX_INFLATE - inflated))
                        inflated += len(chunk)
                        out.append(_strip_xml(chunk.decode("utf-8", "replace")))
                        budget -= len(out[-1])
                        if budget <= 0 or inflated >= MAX_INFLATE:
                            break
            return " ".join(out)[:MAX_TEXT]
        if ext == ".pdf":
            os.lseek(fd, 0, os.SEEK_SET)
            cmd = ["pdftotext", "-q", "-l", "50", "-enc", "UTF-8", "-", "-"]
            if not DEV:   # (untrusted file: read by 'nobody', handed over already open, time- and memory-limited)
                cmd = ["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", "--no-new-privs", "--",
                       "prlimit", "--as=1073741824", "--cpu=60", "--", *cmd]
            r = subprocess.run(cmd, stdin=fd, capture_output=True, timeout=90)
            return r.stdout[:MAX_TEXT * 2].decode("utf-8", "replace")[:MAX_TEXT]
    except (OSError, zipfile.BadZipFile, subprocess.SubprocessError, KeyError, ValueError, RuntimeError, EOFError):
        return ""
    finally:
        os.close(fd)
    return ""


def _tokens(name: str) -> str:
    """File names for the index: also split at _ - . and camelCase ("Tax_Return2024.pdf" -> "Tax Return 2024 pdf")."""
    base = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return name + " " + re.sub(r"[_\-.]+", " ", re.sub(r"(\d+)", r" \1 ", base))


# ---------- indexing ----------

def update_index(progress=None) -> dict:
    """Bring the index up to date: new/changed files read, gone ones removed. Every folder is opened relative to
    its parent without following links (os.fwalk), so a folder swapped for a link during the walk - to /etc,
    or someone's home - is never entered."""
    cfg = config()
    c = _db()
    seen, added, removed = set(), 0, 0
    with c:
        for sh in indexed_shares():
            root = os.path.realpath(sh["path"])
            if not os.path.isdir(root):
                continue
            known = {rel: (i, size, mtime) for i, rel, size, mtime in
                     c.execute("SELECT id, rel, size, mtime FROM files WHERE share=?", (sh["name"],))}
            for dirpath, dirs, fnames, dfd in os.fwalk(root, follow_symlinks=False):
                dirs[:] = [d for d in dirs if not files._hidden(d) and d != "@cyn-uploads"]
                for name in dirs + fnames:
                    if files._hidden(name):
                        continue
                    try:
                        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(st.st_mode) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                        continue
                    rel = os.path.relpath(os.path.join(dirpath, name), root)
                    seen.add((sh["name"], rel))
                    is_dir = stat.S_ISDIR(st.st_mode)
                    old = known.get(rel)
                    if old and old[1] == st.st_size and old[2] == int(st.st_mtime):
                        continue
                    body = "" if is_dir or not cfg["contents"] else extract(dfd, name, os.path.splitext(name)[1].lower(), st.st_size, cfg["max_mb"])
                    if old:
                        c.execute("DELETE FROM fts WHERE rowid=?", (old[0],))
                        c.execute("UPDATE files SET size=?, mtime=?, is_dir=? WHERE id=?", (st.st_size, int(st.st_mtime), is_dir, old[0]))
                        rid = old[0]
                    else:
                        rid = c.execute("INSERT INTO files (share, rel, size, mtime, is_dir) VALUES (?,?,?,?,?)",
                                        (sh["name"], rel, st.st_size, int(st.st_mtime), is_dir)).lastrowid
                    c.execute("INSERT INTO fts (rowid, name, body) VALUES (?,?,?)", (rid, _tokens(name), body))
                    added += 1
                    if progress and added % 500 == 0:
                        progress(added)
        names = {s["name"] for s in indexed_shares()}
        for rid, share, rel in c.execute("SELECT id, share, rel FROM files").fetchall():
            if share not in names or (share, rel) not in seen:
                c.execute("DELETE FROM fts WHERE rowid=?", (rid,))
                c.execute("DELETE FROM files WHERE id=?", (rid,))
                removed += 1
        total = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        c.execute("INSERT OR REPLACE INTO meta VALUES ('updated', ?), ('total', ?)", (str(int(time.time())), str(total)))
    c.close()
    return {"updated": added, "removed": removed, "total": total}


# ---------- searching ----------

def fts_query(q: str) -> str:
    """User words -> a safe FTS5 query: every word must match (as a prefix); quotes keep phrases (pure)."""
    parts = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', q[:200]):
        words = re.findall(r"\w+", phrase or word)
        if not words:
            continue
        if phrase:
            parts.append('"' + " ".join(words) + '"')
        else:
            parts += [f'"{w}"*' for w in words]
    return " AND ".join(parts[:12])


TYPE_EXT = {"document": (".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".pages"),
            "spreadsheet": (".xls", ".xlsx", ".ods", ".csv", ".numbers"),
            "presentation": (".ppt", ".pptx", ".odp", ".key"),
            "image": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff", ".svg", ".raw", ".dng"),
            "video": (".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".ts"),
            "audio": (".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac", ".opus")}


@router.get("")
def search(q: str, type: str = "", share: str = "", limit: int = 100, user=Depends(files.FILES_USER)):
    fq = fts_query(q)
    if not fq:
        raise HTTPException(400, "type something to search for")
    allowed = {s["name"] for s in shares_mod.load() if files.access(user, s) and not s.get("encrypted")}
    if share:
        allowed &= {share}
    if not allowed or not os.path.exists(DB):
        return {"results": [], "indexed": os.path.exists(DB)}
    c = _db()
    try:
        rows = c.execute(
            "SELECT f.share, f.rel, f.size, f.mtime, f.is_dir, snippet(fts, 1, '[[', ']]', '…', 12), bm25(fts, 4.0, 1.0) AS rank "
            f"FROM fts JOIN files f ON f.id = fts.rowid WHERE fts MATCH ? AND f.share IN ({','.join('?' * len(allowed))}) "
            "ORDER BY rank LIMIT ?", (fq, *sorted(allowed), max(1, min(limit, 500)) * 3)).fetchall()
    except sqlite3.OperationalError as e:
        raise HTTPException(400, f"can't search for that: {e}")
    finally:
        c.close()
    exts = TYPE_EXT.get(type)
    out = []
    for sh, rel, size, mtime, is_dir, snip, rank in rows:
        if type == "folder" and not is_dir or exts and (is_dir or not rel.lower().endswith(exts)):
            continue
        out.append({"share": sh, "path": f"{sh}/{rel}", "name": os.path.basename(rel), "folder": f"{sh}/{os.path.dirname(rel)}".rstrip("/"),
                    "size": size, "mtime": mtime, "dir": bool(is_dir), "snippet": snip if "[[" in (snip or "") else ""})
        if len(out) >= limit:
            break
    return {"results": out, "indexed": True}


# ---------- status / settings ----------

@router.get("/status")
def status(user=Depends(files.FILES_USER)):
    st = {"indexing": not DEV and subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0}
    if os.path.exists(DB):
        c = _db()
        st.update({k: int(v) for k, v in c.execute("SELECT k, v FROM meta")})
        c.close()
    return {**st, "admin": bool(user.get("admin")), "config": config(), "indexed": [s["name"] for s in indexed_shares()],
            "shares": [s["name"] for s in shares_mod.load() if not s.get("homes") and not s.get("usb")]}


class Settings(BaseModel):
    shares: list[str] | None = None        # None = all
    contents: bool = True
    max_mb: int = 50


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    if not 1 <= body.max_mb <= 2000:
        raise HTTPException(400, "size limit: 1-2000 MB")
    write_json(CFG, body.model_dump())
    reindex(None)
    return {"ok": True}


@router.post("/reindex")
def reindex(_=Depends(require_admin)):
    from . import indexing
    indexing.request_now()
    if DEV:
        update_index()
        return {"ok": True}
    if subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode != 0:
        run(["systemctl", "reset-failed", UNIT], check=False)
        run(["systemd-run", f"--unit={UNIT}", "--collect", "--property=Nice=15", "--property=IOSchedulingClass=idle",
             "--property=MemoryMax=1G", "--property=RuntimeMaxSec=6h",
             "--setenv=CYN_STATE=" + STATE_DIR, "--working-directory=/opt/cairnstone/backend",
             "/usr/bin/python3", "-m", "cairnstone.search", "index"])
    return {"ok": True}



def forget_share(name: str) -> None:
    """A folder became encrypted: its names and text go from the index now - not at the next run - and the
    freed pages are overwritten (secure_delete) and the database rewritten, so nothing stays readable on disk."""
    if not os.path.exists(DB):
        return
    c = _db()
    try:
        c.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM files WHERE share=?)", (name,))
        c.execute("DELETE FROM files WHERE share=?", (name,))
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("VACUUM")
    finally:
        c.close()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["index"]:
        from . import indexing
        if indexing.may_run():
            print(update_index())
        else:
            print("outside the indexing window (Control Panel > Indexing Service) - skipped")
