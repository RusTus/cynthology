"""Microsoft 365 Backup: users' Exchange mail and OneDrive, backed up to a shared folder on the NAS.

Our own implementation on Microsoft Graph (Microsoft's public API) - nothing of Synology's.

Connecting: the administrator registers an app in Microsoft Entra ID (the setup page walks through it) with the
application permissions User.Read.All, Mail.Read and Files.Read.All, grants admin consent, and gives us the
tenant ID, the app's client ID and a client secret. The secret is kept root-only and never shown again.

What is kept, in <share>/<folder>/<user>/:
  Mail/<mail folder path>/<date> <subject> [<id>].eml   - each message as it is (MIME), readable by any mail app
  OneDrive/<path>                                        - the files, same folders
Both are incremental (Graph "delta" queries: only what changed since the last run). Things deleted in
Microsoft 365 are kept here unless "keep deleted items" is off; earlier versions come from the shared folder's
snapshots. Runs happen in a transient unit (`python3 -m cynthology.m365 run`); the cynthology-m365 timer starts
them on schedule (`... due`, every 5 minutes). Everything is written through folders opened without following
links (safepath), so nothing in the shared folder can redirect a write elsewhere.
"""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import safepath
from . import shares as shares_mod
from .auth import require_admin
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/m365", tags=["m365"])
DIR = os.path.join(STATE_DIR, "m365")
CFG = os.path.join(DIR, "tenant.json")
DB = os.path.join(DIR, "index.db")
STATUS = os.path.join(DIR, "status.json")
LOG = os.path.join(DIR, "run.log")
UNIT = "cyn-m365"
GRAPH = "https://graph.microsoft.com/v1.0"
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
TENANT_RE = re.compile(r"^([0-9a-fA-F-]{36}|[A-Za-z0-9][A-Za-z0-9.-]{0,252}\.[A-Za-z]{2,63})$")
INTERVALS = (15, 30, 60, 120, 360, 720, 1440)       # minutes
PERMISSIONS = ["User.Read.All", "Mail.Read", "Files.Read.All"]
_lock = threading.Lock()


class _NoAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """File downloads redirect from Graph to a storage host with a pre-signed address: the access token
    isn't sent along (urllib would otherwise copy the Authorization header to the new host)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
            if not newurl.startswith("https://"):
                raise urllib.error.URLError("redirected to a non-https address")
        return new


_OPENER = urllib.request.build_opener(_NoAuthOnRedirect)


class GraphError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{code or status}: {message}")
        self.status, self.code, self.message = status, code, message


# ---------- settings ----------

def config() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"tenant": c.get("tenant", ""), "client_id": c.get("client_id", ""), "secret": c.get("secret", ""),
            "share": c.get("share", ""), "folder": c.get("folder", "Microsoft 365"),
            "interval": int(c.get("interval", 60)), "enabled": bool(c.get("enabled", False)),
            "mail": bool(c.get("mail", True)), "onedrive": bool(c.get("onedrive", True)),
            "keep_deleted": bool(c.get("keep_deleted", True)), "exclude": list(c.get("exclude", [])),
            "only": list(c.get("only", []))}


def _save_config(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = CFG + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(c, f)
    os.replace(tmp, CFG)


def _public(c: dict) -> dict:
    return {**{k: v for k, v in c.items() if k != "secret"}, "has_secret": bool(c["secret"])}


# ---------- Microsoft Graph ----------

class Graph:
    """A small Graph client: app-only token (client credentials), paging, and Microsoft's throttling rules
    (429/503/504: wait as long as Retry-After says, then try again)."""

    def __init__(self, tenant: str, client_id: str, secret: str, opener=None, sleep=time.sleep):
        self.tenant, self.client_id, self.secret = tenant, client_id, secret
        self._open = opener or (lambda req, timeout: _OPENER.open(req, timeout=timeout))
        self._sleep = sleep
        self._token, self._exp = "", 0.0

    def token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._exp - 120:
            return self._token
        body = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.secret, "grant_type": "client_credentials",
                                       "scope": "https://graph.microsoft.com/.default"}).encode()
        url = f"https://login.microsoftonline.com/{urllib.parse.quote(self.tenant)}/oauth2/v2.0/token"
        req = urllib.request.Request(url, data=body, method="POST", headers={"User-Agent": "Cynthology-M365-Backup"})
        try:
            with self._open(req, 30) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read() or b"{}")
            except ValueError:
                d = {}
            msg = (d.get("error_description") or str(e)).split("\r\n")[0].split(" Trace ID")[0]
            raise GraphError(e.code, d.get("error", ""), msg)
        self._token, self._exp = d["access_token"], time.time() + int(d.get("expires_in", 3600))
        return self._token

    def _request(self, url: str, auth: bool = True, timeout: int = 120):
        if url.startswith("/"):
            url = GRAPH + url
        if not url.startswith("https://graph.microsoft.com/"):
            # (paging/delta links always point back to Graph; the token never goes anywhere else)
            raise GraphError(0, "BadUrl", "not a Microsoft Graph address")
        refreshed = False
        for attempt in range(8):
            # (delta queries return only 10 messages a page unless asked for more)
            headers = {"User-Agent": "Cynthology-M365-Backup", "Prefer": "odata.maxpagesize=200"}
            if auth:
                headers["Authorization"] = "Bearer " + self.token()
            try:
                return self._open(urllib.request.Request(url, headers=headers), timeout)
            except urllib.error.HTTPError as e:
                if e.code == 401 and auth and not refreshed:
                    self.token(force=True)
                    refreshed = True
                    continue
                if e.code in (429, 500, 502, 503, 504) and attempt < 7:
                    wait = e.headers.get("Retry-After") if e.headers else None
                    try:
                        delay = min(float(wait), 300) if wait else min(2 ** attempt * 2, 120)
                    except ValueError:
                        delay = 30
                    self._sleep(delay)
                    continue
                try:
                    err = json.loads(e.read() or b"{}").get("error", {})
                except ValueError:
                    err = {}
                raise GraphError(e.code, err.get("code", ""), err.get("message", str(e)))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < 7:
                    self._sleep(min(2 ** attempt * 2, 120))
                    continue
                raise GraphError(0, "Network", str(e))
        raise GraphError(0, "Retries", "gave up after repeated throttling")

    def get(self, url: str) -> dict:
        with self._request(url) as r:
            return json.loads(r.read())

    def pages(self, url: str):
        """Every item of a (paged) list; the last page's deltaLink is kept in .delta_link."""
        self.delta_link = None
        while url:
            d = self.get(url)
            yield from d.get("value", [])
            url = d.get("@odata.nextLink")
            self.delta_link = d.get("@odata.deltaLink") or self.delta_link

    def download(self, url: str, write, auth: bool = True) -> int:
        n = 0
        with self._request(url, auth=auth, timeout=600) as r:
            while True:
                b = r.read(1 << 20)
                if not b:
                    return n
                write(b)
                n += len(b)


def graph() -> Graph:
    c = config()
    if not (c["tenant"] and c["client_id"] and c["secret"]):
        raise HTTPException(400, "connect your Microsoft 365 tenant first")
    return Graph(c["tenant"], c["client_id"], c["secret"])


# ---------- the index (what is on the NAS, and where Graph's delta queries left off) ----------

def _db(path: str | None = None) -> sqlite3.Connection:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    c = sqlite3.connect(path or DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
      CREATE TABLE IF NOT EXISTS items (user TEXT, kind TEXT, id TEXT, parent TEXT, name TEXT, path TEXT, etag TEXT,
        size INTEGER, folder INTEGER, deleted INTEGER DEFAULT 0, PRIMARY KEY (user, kind, id));
      CREATE TABLE IF NOT EXISTS deltas (user TEXT, key TEXT, link TEXT, PRIMARY KEY (user, key));
      CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, upn TEXT, name TEXT, mail INTEGER DEFAULT 0, files INTEGER DEFAULT 0,
        bytes INTEGER DEFAULT 0, last_ok INTEGER, error TEXT DEFAULT '', mail_on INTEGER DEFAULT 1, drive_on INTEGER DEFAULT 1);
    """)
    return c


# ---------- names on the NAS ----------

def safe_name(name: str, limit: int = 120) -> str:
    """A file/folder name that is safe and portable (Windows clients too): no separators, control or
    reserved characters, not '.'/'..', not too long (in bytes)."""
    n = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', "_", name or "").strip().rstrip(".")
    if n in ("", ".", ".."):
        n = "_"
    if n.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        n = "_" + n
    while len(n.encode()) > limit:
        n = n[:-1]
    return n


def _epoch(iso: str | None) -> float | None:
    """'2026-10-12T13:48:00Z' -> Unix time (None if missing or unreadable)."""
    import datetime
    try:
        return datetime.datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp() if iso else None
    except ValueError:
        return None


def mail_file_name(msg: dict) -> str:
    when = (msg.get("receivedDateTime") or "")[:16].replace("T", " ").replace(":", "")
    tag = hashlib.sha1(msg["id"].encode()).hexdigest()[:10]
    return f"{safe_name(when + ' ' + (msg.get('subject') or '(no subject)'), 100)} [{tag}].eml"


class Store:
    """Writes into <share>/<folder> through open folders only (never following links)."""

    def __init__(self, root: str, base: str):
        self.root = os.path.realpath(root)
        top = safepath.open_dir(self.root, self.root)
        try:
            self.fd = safepath.makedirs_at(top, base, 0o2770)
        finally:
            os.close(top)

    def close(self):
        os.close(self.fd)

    def _parent(self, rel: str) -> tuple[int, str]:
        parts = [p for p in rel.split("/") if p]
        return safepath.makedirs_at(self.fd, "/".join(parts[:-1]), 0o2770), parts[-1]

    def write(self, rel: str, fill, when: str | None = None) -> int:
        """when: the item's own time (ISO 8601) - the file gets it as its date, so sorting by date works."""
        pfd, name = self._parent(rel)
        tmp = f".{name[:60]}.{os.urandom(4).hex()}.part"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o660, dir_fd=pfd)
            try:
                with os.fdopen(fd, "wb") as f:
                    n = fill(f.write)
                    f.flush()
                    t = _epoch(when)
                    if t:
                        os.utime(f.fileno(), (t, t))
            except BaseException:
                os.unlink(tmp, dir_fd=pfd)
                raise
            if safepath.lstat_at(pfd, name) is not None and os.path.isdir(f"/proc/self/fd/{pfd}/{name}"):
                safepath.remove_at(pfd, name)
            os.rename(tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            return n
        finally:
            os.close(pfd)

    def move(self, old: str, new: str) -> None:
        if old == new:
            return
        try:
            ofd, oname = self._parent(old)
        except Exception:
            return
        try:
            if safepath.lstat_at(ofd, oname) is None:
                return
            nfd, nname = self._parent(new)
            try:
                if safepath.lstat_at(nfd, nname) is not None:
                    safepath.remove_at(nfd, nname)
                os.rename(oname, nname, src_dir_fd=ofd, dst_dir_fd=nfd)
            finally:
                os.close(nfd)
        finally:
            os.close(ofd)

    def remove(self, rel: str) -> None:
        try:
            pfd, name = self._parent(rel)
        except Exception:
            return
        try:
            if safepath.lstat_at(pfd, name) is not None:
                safepath.remove_at(pfd, name)
        finally:
            os.close(pfd)

    def mkdir(self, rel: str) -> None:
        os.close(safepath.makedirs_at(self.fd, rel, 0o2770))


# ---------- backing up ----------

class Run:
    def __init__(self, g: Graph, store: Store, db: sqlite3.Connection, cfg: dict, log=print):
        self.g, self.store, self.db, self.cfg, self.log = g, store, db, cfg, log
        self.stats = {"mail_new": 0, "files_new": 0, "bytes": 0, "removed": 0, "errors": []}
        self.now = {}
        self._shown = 0.0

    def progress(self, force: bool = False, **now) -> None:
        """What's happening right now, for the Overview (written at most every 3 seconds)."""
        self.now.update(now)
        if force or time.monotonic() - self._shown > 3:
            self._shown = time.monotonic()
            _write_status(progress={**self.now, **{k: self.stats[k] for k in ("mail_new", "files_new", "bytes")}})

    def users(self) -> list[dict]:
        if self.cfg.get("only"):       # (just these: each looked up directly - no listing the whole organisation)
            out = []
            for addr in self.cfg["only"]:
                try:
                    out.append(self.g.get(f"/users/{urllib.parse.quote(addr, safe='@')}"
                                          "?$select=id,displayName,userPrincipalName,mail,accountEnabled"))
                except GraphError as e:
                    if e.status != 404:
                        raise
                    self.log(f"{addr}: no such user in this tenant")
                    self.stats["errors"].append(f"{addr}: no such user in this tenant")
            return out
        out = []
        for u in self.g.pages("/users?$select=id,displayName,userPrincipalName,mail,accountEnabled&$top=999"):
            if u.get("userPrincipalName", "").lower() in {x.lower() for x in self.cfg["exclude"]}:
                continue
            if "#EXT#" in u.get("userPrincipalName", ""):           # (guests: their data lives in their own tenant)
                continue
            out.append(u)
        return out

    def _delta(self, user: str, key: str) -> str | None:
        r = self.db.execute("SELECT link FROM deltas WHERE user=? AND key=?", (user, key)).fetchone()
        return r[0] if r else None

    def _set_delta(self, user: str, key: str, link: str | None) -> None:
        if link:
            self.db.execute("INSERT OR REPLACE INTO deltas VALUES (?,?,?)", (user, key, link))

    def _item(self, user, kind, iid):
        return self.db.execute("SELECT parent, name, path, etag, size, folder FROM items WHERE user=? AND kind=? AND id=?",
                               (user, kind, iid)).fetchone()

    def _gone(self, user: str, kind: str, iid: str, parent: str | None = None) -> None:
        row = self._item(user, kind, iid)
        if not row or (parent is not None and row[0] != parent):
            return
        if self.cfg["keep_deleted"]:
            self.db.execute("UPDATE items SET deleted=1 WHERE user=? AND kind=? AND id=?", (user, kind, iid))
        else:
            self.store.remove(row[2])
            self.db.execute("DELETE FROM items WHERE user=? AND kind=? AND id=?", (user, kind, iid))
            self.stats["removed"] += 1

    # ----- mail -----

    def mail_folders(self, uid: str) -> list[tuple[str, str]]:
        """(folder id, path) of every mail folder, depth first."""
        out = []

        def walk(url, prefix):
            for f in self.g.pages(url):
                path = f"{prefix}/{safe_name(f.get('displayName') or f['id'][:12])}".lstrip("/")
                out.append((f["id"], path))
                if f.get("childFolderCount"):
                    walk(f"/users/{uid}/mailFolders/{f['id']}/childFolders?$top=100", path)
        walk(f"/users/{uid}/mailFolders?$top=100", "")
        return out

    def mail(self, u: dict, udir: str) -> int:
        uid, done = u["id"], 0
        self.progress(True, part="Mail", folder="")
        for fid, fpath in self.mail_folders(uid):
            self.progress(True, folder=fpath)
            old = self._item(uid, "mailfolder", fid)
            target = f"{udir}/Mail/{fpath}"
            if old and old[2] != target:                            # (renamed or moved: the folder follows)
                self.store.move(old[2], target)
                self.db.execute("UPDATE items SET path = ? || substr(path, ?) WHERE user=? AND kind='mail' AND path LIKE ? ESCAPE '\\'",
                                (target, len(old[2]) + 1, uid, old[2].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"))
            self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, path, folder) VALUES (?,?,?,?,1)", (uid, "mailfolder", fid, target))
            self.store.mkdir(target)
            url = self._delta(uid, "mail:" + fid) or \
                f"/users/{uid}/mailFolders/{fid}/messages/delta?$select=id,subject,receivedDateTime,parentFolderId"
            for m in self.g.pages(url):
                if "@removed" in m:
                    # (only if it's still in this folder - a moved message may already be in its new one)
                    self._gone(uid, "mail", m["id"], parent=fid)
                    continue
                row = self._item(uid, "mail", m["id"])
                if row:
                    rel = f"{target}/{os.path.basename(row[2])}"
                    if row[2] != rel:                                 # (moved to another folder)
                        self.store.move(row[2], rel)
                        self.db.execute("UPDATE items SET path=?, parent=?, deleted=0 WHERE user=? AND kind='mail' AND id=?",
                                        (rel, fid, uid, m["id"]))
                    continue                                          # (a flag/read change: the message itself is the same)
                rel = f"{target}/{mail_file_name(m)}"
                try:
                    n = self.store.write(rel, lambda w, mid=m["id"]: self.g.download(f"/users/{uid}/messages/{mid}/$value", w),
                                         m.get("receivedDateTime"))
                except GraphError as e:
                    if e.status == 404:                                # (gone meanwhile)
                        continue
                    raise
                self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, parent, name, path, size, folder) VALUES (?,?,?,?,?,?,?,0)",
                                (uid, "mail", m["id"], fid, os.path.basename(rel), rel, n))
                self.stats["mail_new"] += 1
                self.progress()
                self.stats["bytes"] += n
                done += 1
                if done % 200 == 0:
                    self.db.commit()
            self._set_delta(uid, "mail:" + fid, self.g.delta_link)
            self.db.commit()
        return done

    # ----- OneDrive -----

    def _drive_path(self, uid: str, iid: str, items: dict, root: str, depth: int = 0) -> str | None:
        """Path of an item below the drive's root, from parent links (delta answers don't carry paths)."""
        if iid == root:
            return ""
        it = items.get(iid)
        if it is None:
            row = self._item(uid, "drive", iid)
            it = {"parent": row[0], "name": row[1]} if row else None
        if it is None or depth > 64:
            return None
        parent = self._drive_path(uid, it["parent"], items, root, depth + 1)
        return None if parent is None else f"{parent}/{safe_name(it['name'])}".lstrip("/")

    def onedrive(self, u: dict, udir: str) -> int:
        uid = u["id"]
        try:
            drive = self.g.get(f"/users/{uid}/drive?$select=id")
        except GraphError as e:
            if e.status in (404, 400) or e.code in ("ResourceNotFound", "itemNotFound"):
                return 0                                              # (no OneDrive for this user)
            raise
        did = drive["id"]
        self.progress(True, part="OneDrive", folder="")
        root = self.g.get(f"/drives/{did}/root?$select=id")["id"]
        url = self._delta(uid, "drive") or f"/drives/{did}/root/delta?$select=id,name,parentReference,file,folder,deleted,eTag,cTag,size,root,lastModifiedDateTime,fileSystemInfo"
        changes = list(self.g.pages(url))
        link = self.g.delta_link
        items = {}
        for it in changes:
            if it.get("root") or it["id"] == root or "deleted" in it:
                continue
            items[it["id"]] = {"parent": (it.get("parentReference") or {}).get("id"), "name": it.get("name") or it["id"]}
        done = 0
        # folders first (outermost first), then files
        def depth(it):
            d, cur = 0, it["id"]
            while cur in items and d < 64:
                cur, d = items[cur]["parent"], d + 1
            return d
        for it in sorted(changes, key=lambda x: (0 if "folder" in x else 1, depth(x))):
            iid = it["id"]
            if it.get("root") or iid == root:
                continue
            if "deleted" in it:
                self._gone(uid, "drive", iid)
                continue
            p = self._drive_path(uid, iid, items, root)
            if p is None:
                continue
            rel = f"{udir}/OneDrive/{p}"
            row = self._item(uid, "drive", iid)
            if row and row[2] != rel:                                 # (renamed or moved)
                self.store.move(row[2], rel)
                if row[5]:
                    self.db.execute("UPDATE items SET path = ? || substr(path, ?) WHERE user=? AND kind='drive' AND path LIKE ? ESCAPE '\\'",
                                    (rel, len(row[2]) + 1, uid, row[2].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"))
            parent = items[iid]["parent"]
            if "folder" in it:
                self.store.mkdir(rel)
                self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, parent, name, path, folder) VALUES (?,?,?,?,?,?,1)",
                                (uid, "drive", iid, parent, it.get("name"), rel))
                continue
            if "file" not in it:
                continue
            tag = it.get("cTag") or it.get("eTag") or ""
            if row and row[3] == tag and row[4] == it.get("size"):
                self.db.execute("UPDATE items SET path=?, parent=?, name=?, deleted=0 WHERE user=? AND kind='drive' AND id=?",
                                (rel, parent, it.get("name"), uid, iid))
                continue
            try:
                n = self.store.write(rel, lambda w, i=iid: self.g.download(f"/drives/{did}/items/{i}/content", w),
                                     (it.get("fileSystemInfo") or {}).get("lastModifiedDateTime") or it.get("lastModifiedDateTime"))
            except GraphError as e:
                if e.status == 404:
                    continue
                raise
            self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, parent, name, path, etag, size, folder) VALUES (?,?,?,?,?,?,?,?,0)",
                            (uid, "drive", iid, parent, it.get("name"), rel, tag, n))
            self.stats["files_new"] += 1
            self.progress(folder=os.path.dirname(p))
            self.stats["bytes"] += n
            done += 1
            if done % 100 == 0:
                self.db.commit()
        self._set_delta(uid, "drive", link)
        self.db.commit()
        return done

    # ----- everything -----

    def all(self) -> dict:
        users = self.users()
        self.log(f"{len(users)} user(s)")
        for n, u in enumerate(users, 1):
            uid = u["id"]
            upn = u.get("userPrincipalName") or u.get("mail") or uid
            self.progress(True, user=u.get("displayName") or upn, index=n, of=len(users), part="", folder="")
            self.db.execute("INSERT INTO users (id, upn, name) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET upn=excluded.upn, name=excluded.name",
                            (uid, upn, u.get("displayName") or upn))
            udir = safe_name(upn.lower())
            err = []
            for what, on, fn in (("mail", self.cfg["mail"], self.mail), ("OneDrive", self.cfg["onedrive"], self.onedrive)):
                if not on:
                    continue
                try:
                    n = fn(u, udir)
                    self.log(f"{upn}: {what}: {n} new")
                except GraphError as e:
                    if what == "mail" and e.code in ("MailboxNotEnabledForRESTAPI", "MailboxNotHostedInExchangeOnline", "ResourceNotFound"):
                        continue                                      # (no mailbox: not an error)
                    err.append(f"{what}: {e}")
                    self.log(f"{upn}: {what}: {e}")
            counts = {k: self.db.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM items WHERE user=? AND kind=? AND folder=0",
                                         (uid, k)).fetchone() for k in ("mail", "drive")}
            self.db.execute("UPDATE users SET mail=?, files=?, bytes=?, error=?, last_ok=CASE WHEN ?='' THEN ? ELSE last_ok END WHERE id=?",
                            (counts["mail"][0], counts["drive"][0], counts["mail"][1] + counts["drive"][1], "; ".join(err)[:500],
                             "; ".join(err), int(time.time()), uid))
            self.db.commit()
            self.stats["errors"] += [f"{upn}: {e}" for e in err]
        self.stats["users"] = len(users)
        return self.stats


def _write_status(**v) -> dict:
    try:
        with open(STATUS) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.update(v)
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(STATUS + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(STATUS + ".tmp", STATUS)
    return st


def read_status() -> dict:
    try:
        with open(STATUS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def backup_root(cfg: dict) -> str:
    s = next((x for x in shares_mod.load() if x["name"] == cfg["share"]), None)
    if not s:
        raise RuntimeError(f"the shared folder '{cfg['share']}' doesn't exist")
    if s.get("encrypted") and not shares_mod.unlocked(s):
        raise RuntimeError(f"the shared folder '{cfg['share']}' is locked")
    return s["path"]


def run_backup(g: Graph | None = None, log=None) -> dict:
    cfg = config()
    with open(LOG, "w") as lf:
        def say(msg):
            line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
            print(line, file=lf, flush=True)
            if log:
                log(line)
        started = int(time.time())
        _write_status(state="running", started=started, finished=None, error="", progress={"user": "", "part": "starting"})
        db = _db()
        store = None
        try:
            store = Store(backup_root(cfg), "/".join(safe_name(p) for p in cfg["folder"].split("/") if p) or "Microsoft 365")
            r = Run(g or graph(), store, db, cfg, say)
            st = r.all()
            state = "partial" if st["errors"] else "ok"
            say(f"done: {st['mail_new']} new message(s), {st['files_new']} new/changed file(s), {st['bytes']} bytes")
            return _write_status(state=state, finished=int(time.time()), progress=None, last_ok=int(time.time()) if state == "ok" else read_status().get("last_ok"),
                                 summary={k: st[k] for k in ("users", "mail_new", "files_new", "bytes", "removed")},
                                 error="; ".join(st["errors"])[:2000])
        except (GraphError, RuntimeError, OSError, HTTPException) as e:
            msg = getattr(e, "detail", None) or str(e)
            say(f"failed: {msg}")
            return _write_status(state="failed", finished=int(time.time()), error=str(msg)[:2000], progress=None)
        finally:
            if store:
                store.close()
            db.close()


# ---------- API ----------

class Settings(BaseModel):
    tenant: str = Field(max_length=255)
    client_id: str = Field(max_length=64)
    secret: str | None = Field(None, max_length=1024)      # None = keep the stored one
    share: str = Field("", max_length=100)
    folder: str = Field("Microsoft 365", max_length=200)
    interval: int = 60
    enabled: bool = False
    mail: bool = True
    onedrive: bool = True
    keep_deleted: bool = True
    exclude: list[str] = Field([], max_length=5000)
    only: list[str] = Field([], max_length=5000)       # (just these users - e.g. to try it on one mailbox first)


def _addresses(items: list[str]) -> list[str]:
    out = sorted({e.strip().lower() for e in items if e.strip()})
    for a in out:
        if not re.fullmatch(r"[a-z0-9._%+'#-]{1,64}@[a-z0-9.-]{1,253}\.[a-z]{2,63}", a):
            raise HTTPException(400, f"'{a}' isn't an email address / user name (e.g. alice@contoso.com)")
    return out


def _validate(b: Settings, old: dict) -> dict:
    tenant, cid = b.tenant.strip(), b.client_id.strip()
    if not TENANT_RE.match(tenant):
        raise HTTPException(400, "tenant: the Directory (tenant) ID, e.g. 0b1c… (or your domain, e.g. contoso.onmicrosoft.com)")
    if not GUID_RE.match(cid):
        raise HTTPException(400, "client ID: the app's Application (client) ID - a GUID like 1a2b3c4d-…")
    secret = old["secret"] if b.secret is None else b.secret.strip()
    if b.interval not in INTERVALS:
        raise HTTPException(400, "unknown schedule")
    if b.share:
        s = next((x for x in shares_mod.load() if x["name"] == b.share), None)
        if not s or s.get("usb"):
            raise HTTPException(400, "choose a shared folder for the backups")
    folder = "/".join(safe_name(p) for p in b.folder.split("/") if p.strip() and p.strip() not in (".", ".."))
    if b.enabled and not (secret and b.share):
        raise HTTPException(400, "a client secret and a shared folder are needed to turn backups on")
    return {"tenant": tenant, "client_id": cid, "secret": secret, "share": b.share, "folder": folder or "Microsoft 365",
            "interval": b.interval, "enabled": b.enabled, "mail": b.mail, "onedrive": b.onedrive,
            "keep_deleted": b.keep_deleted, "exclude": sorted({e.strip().lower() for e in b.exclude if e.strip()}),
            "only": _addresses(b.only)}


def _running() -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


@router.get("")
def overview(_=Depends(require_admin)):
    c = config()
    users = []
    if os.path.exists(DB):
        db = _db()
        try:
            users = [{"id": r[0], "upn": r[1], "name": r[2], "mail": r[3], "files": r[4], "bytes": r[5], "last_ok": r[6], "error": r[7]}
                     for r in db.execute("SELECT id, upn, name, mail, files, bytes, last_ok, error FROM users ORDER BY upn")]
        finally:
            db.close()
    s = next((x for x in shares_mod.load() if x["name"] == c["share"]), None)
    st, running = read_status(), _running()
    if st.get("state") == "running" and not running and not DEV:      # (the run ended without saying so: e.g. a restart)
        st = {**st, "state": "stopped", "progress": None}
    return {"config": _public(c), "status": {**st, "running": running}, "users": users,
            "permissions": PERMISSIONS, "intervals": INTERVALS,
            "shares": [x["name"] for x in shares_mod.load() if not x.get("usb") and not x.get("homes")],
            "share_open_to_users": bool(s and ("@users" in s.get("read_users", []) + s.get("write_users", []))),
            "path": f"{c['share']}/{c['folder']}" if c["share"] else ""}


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    with _lock:
        _save_config(_validate(body, config()))
    return overview(None)


@router.post("/test")
def test_connection(body: Settings, _=Depends(require_admin)):
    """Sign in with these details and check each permission."""
    c = _validate(Settings(**{**body.model_dump(), "enabled": False}), config())
    if not c["secret"]:
        raise HTTPException(400, "enter the client secret")
    g = Graph(c["tenant"], c["client_id"], c["secret"])
    checks = []
    try:
        g.token()
    except GraphError as e:
        raise HTTPException(400, f"Microsoft refused the sign-in: {e.message}")
    try:
        first = g.get("/users?$select=id,userPrincipalName&$top=5").get("value", [])
        checks.append({"permission": "User.Read.All", "ok": True, "detail": f"{len(first)}+ user(s) found"})
    except GraphError as e:
        return {"ok": False, "checks": [{"permission": "User.Read.All", "ok": False, "detail": e.message}]}
    for perm, path in (("Mail.Read", "/users/{id}/mailFolders?$top=1"), ("Files.Read.All", "/users/{id}/drive?$select=id")):
        res = None
        for u in first:
            try:
                g.get(path.format(id=u["id"]))
                res = {"permission": perm, "ok": True, "detail": "allowed"}
                break
            except GraphError as e:
                if e.status == 403 or e.code in ("ErrorAccessDenied", "Authorization_RequestDenied", "accessDenied"):
                    res = {"permission": perm, "ok": False, "detail": e.message}
                    break
                res = {"permission": perm, "ok": None, "detail": f"couldn't check with {u['userPrincipalName']}: {e.message}"}
        checks.append(res or {"permission": perm, "ok": None, "detail": "no users to check with"})
    return {"ok": all(x["ok"] is not False for x in checks), "checks": checks}


def start() -> None:
    if DEV:
        run_backup()
        return
    if _running():
        raise HTTPException(409, "a backup is already running")
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemd-run", f"--unit={UNIT}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cynthology/backend",
         "/usr/bin/python3", "-m", "cynthology.m365", "run"])


@router.post("/run")
def run_now(_=Depends(require_admin)):
    c = config()
    if not (c["secret"] and c["share"]):
        raise HTTPException(400, "connect your tenant and choose a shared folder first")
    start()
    return {"ok": True}


@router.post("/stop")
def stop(_=Depends(require_admin)):
    if not DEV and _running():
        run(["systemctl", "stop", UNIT], check=False)
        _write_status(state="stopped", finished=int(time.time()), progress=None)
    return {"ok": True}


@router.get("/log")
def get_log(_=Depends(require_admin)):
    try:
        with open(LOG, errors="replace") as f:
            return {"log": f.read()[-60000:], "running": _running()}
    except FileNotFoundError:
        return {"log": "", "running": _running()}


@router.post("/forget")
def forget(_=Depends(require_admin)):
    """Disconnect: the tenant details and the index go (the backed-up files stay in the shared folder)."""
    if _running():
        raise HTTPException(409, "stop the running backup first")
    with _lock:
        for p in (CFG, DB, DB + "-wal", DB + "-shm", STATUS):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
    return {"ok": True}


# ---------- schedule ----------

def due(now: float | None = None) -> bool:
    c = config()
    if not (c["enabled"] and c["secret"] and c["share"]) or _running():
        return False
    st = read_status()
    last = st.get("started") or 0
    return (now or time.time()) - last >= c["interval"] * 60 - 30


def after_run(st: dict) -> None:
    from .notify import notify
    if st.get("state") == "failed":
        notify("warning", "Microsoft 365 backup failed", st.get("error", ""), event="backup")
    elif st.get("state") == "partial":
        notify("warning", "Microsoft 365 backup finished with problems", st.get("error", "")[:500], event="backup")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "run":
        after_run(run_backup())
    elif cmd == "due":
        if due():
            start()
            print("started")
    else:
        print("usage: python3 -m cynthology.m365 run|due")
