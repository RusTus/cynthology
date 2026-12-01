"""Microsoft 365 Backup: users' Exchange mail, OneDrive, calendars and contacts, and SharePoint document libraries,
backed up to a shared folder on the NAS - and each person can browse and download their own (the self-service part).

Our own implementation on Microsoft Graph (Microsoft's public API) - nothing of Synology's.

Connecting: the administrator registers an app in Microsoft Entra ID (the setup page walks through it) with the
application permissions User.Read.All, Mail.Read, Files.Read.All (+ Calendars.Read, Contacts.Read, Sites.Read.All
for those parts), grants admin consent, and gives us the
tenant ID, the app's client ID and a client secret. The secret is kept root-only and never shown again.

What is kept, in <share>/<folder>/<user>/:
  Mail/<mail folder path>/<date> <subject> [<id>].eml   - each message as it is (MIME), readable by any mail app
  OneDrive/<path>                                        - the files, same folders
  Calendar/<calendar>.ics (+ .json)                      - iCalendar, re-exported when anything in it changed
  Contacts/<folder>.vcf (+ .json)                        - vCard 3.0, likewise
and SharePoint/<site>/<library>/<path> for the document libraries.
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

from . import m365fmt, safepath
from . import shares as shares_mod
from .auth import current_user, require_admin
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
PERMISSIONS = ["User.Read.All", "Mail.Read", "Files.Read.All", "Calendars.Read", "Contacts.Read", "Sites.Read.All"]
_lock = threading.Lock()
EVENT_FIELDS = ("id,iCalUId,subject,body,bodyPreview,start,end,isAllDay,location,organizer,attendees,recurrence,type,categories,"
                "isCancelled,sensitivity,showAs,createdDateTime,lastModifiedDateTime,changeKey,seriesMasterId,importance,"
                "isReminderOn,reminderMinutesBeforeStart,onlineMeeting,webLink")
CONTACT_FIELDS = ("id,displayName,givenName,middleName,surname,nickName,companyName,department,jobTitle,emailAddresses,"
                  "businessPhones,homePhones,mobilePhone,businessAddress,homeAddress,otherAddress,birthday,personalNotes,"
                  "categories,changeKey,createdDateTime,lastModifiedDateTime")


def _json(items: list[dict]) -> bytes:
    """Everything Graph said, for completeness (the .ics/.vcf next to it is the readable copy)."""
    return json.dumps([{k: v for k, v in i.items() if not k.startswith("@odata")} for i in items], indent=1, ensure_ascii=False).encode()


def html_text(html: str) -> str:
    """An HTML body as plain text (event/contact notes: calendars want text)."""
    import html.parser as hp

    class P(hp.HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.out, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "head", "title"):
                self.skip += 1
            elif tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
                self.out.append("\n")

        def handle_endtag(self, tag):
            if tag in ("script", "style", "head", "title"):
                self.skip = max(0, self.skip - 1)

        def handle_data(self, data):
            if not self.skip:
                self.out.append(data)
    p = P()
    p.feed(html or "")
    p.close()
    text = re.sub(r"[ \t\xa0]+", " ", "".join(p.out))
    return re.sub(r"\n\s*\n+", "\n\n", "\n".join(x.strip() for x in text.split("\n"))).strip()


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
            "only": list(c.get("only", [])),
            # (set up before calendars and contacts existed: off until turned on - the app needs two more permissions)
            "calendars": bool(c.get("calendars", "client_id" not in c)), "contacts": bool(c.get("contacts", "client_id" not in c)),
            "sharepoint": bool(c.get("sharepoint", False)), "sites": list(c.get("sites", [])),
            "portal": bool(c.get("portal", False)), "portal_match": bool(c.get("portal_match", False)),
            "portal_map": dict(c.get("portal_map", {})),
            "restore_client_id": c.get("restore_client_id", ""), "restore_secret": c.get("restore_secret", ""),
            "portal_restore": bool(c.get("portal_restore", False))}


def _save_config(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = CFG + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(c, f)
    os.replace(tmp, CFG)


def _public(c: dict) -> dict:
    return {**{k: v for k, v in c.items() if k not in ("secret", "restore_secret")}, "has_secret": bool(c["secret"]),
            "has_restore_secret": bool(c.get("restore_secret"))}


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

    def _request(self, url: str, auth: bool = True, timeout: int = 120, prefer: str | None = None,
                 method: str = "GET", body: bytes | None = None, ctype: str | None = None):
        if url.startswith("/"):
            url = GRAPH + url
        if not url.startswith("https://graph.microsoft.com/"):
            # (paging/delta links always point back to Graph; the token never goes anywhere else)
            raise GraphError(0, "BadUrl", "not a Microsoft Graph address")
        refreshed = False
        for attempt in range(8):
            # (delta queries return only 10 messages a page unless asked for more)
            headers = {"User-Agent": "Cynthology-M365-Backup", "Prefer": prefer or "odata.maxpagesize=200"}
            if ctype:
                headers["Content-Type"] = ctype
            if auth:
                headers["Authorization"] = "Bearer " + self.token()
            try:
                return self._open(urllib.request.Request(url, headers=headers, data=body, method=method), timeout)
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

    def get(self, url: str, prefer: str | None = None) -> dict:
        with self._request(url, prefer=prefer) as r:
            return json.loads(r.read())

    def send(self, method: str, url: str, data=None, raw: bytes | None = None, ctype: str = "application/json") -> dict:
        """POST/PUT/PATCH to Graph (restoring). data: JSON; raw: bytes as they are."""
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else b"")
        with self._request(url, method=method, body=body, ctype=ctype, prefer="return=representation") as r:
            out = r.read()
        return json.loads(out) if out else {}

    def put_upload(self, url: str, chunk: bytes, start: int, total: int) -> dict:
        """A piece of a large file to an upload session (its address is pre-signed: no token is sent with it, and only
        Microsoft's file hosts are accepted)."""
        host = urllib.parse.urlsplit(url).hostname or ""
        if not url.startswith("https://") or not (host.endswith(".sharepoint.com") or host.endswith(".svc.ms")
                                                   or host.endswith(".files.1drv.com") or host == "graph.microsoft.com"
                                                   or host in ("outlook.office.com", "outlook.office365.com")):
            raise GraphError(0, "BadUrl", f"unexpected upload address ({host})")
        req = urllib.request.Request(url, data=chunk, method="PUT", headers={
            "Content-Length": str(len(chunk)), "Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{total}",
            "User-Agent": "Cynthology-M365-Backup"})
        for attempt in range(6):
            try:
                with self._open(req, 600) as r:
                    out = r.read()
                return json.loads(out) if out else {}
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    self._sleep(min(2 ** attempt * 2, 60))
                    continue
                raise GraphError(e.code, "", f"upload: {e}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < 5:
                    self._sleep(min(2 ** attempt * 2, 60))
                    continue
                raise GraphError(0, "Network", str(e))
        raise GraphError(0, "Retries", "upload gave up")

    def pages(self, url: str, prefer: str | None = None):
        """Every item of a (paged) list; the last page's deltaLink is kept in .delta_link."""
        self.delta_link = None
        while url:
            d = self.get(url, prefer)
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
      CREATE TABLE IF NOT EXISTS dirs (key TEXT PRIMARY KEY, parent TEXT, name TEXT);
      CREATE TABLE IF NOT EXISTS sites (id TEXT PRIMARY KEY, name TEXT, url TEXT, files INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0,
        last_ok INTEGER, error TEXT DEFAULT '');
    """)
    cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    for col in ("events", "contacts"):
        if col not in cols:
            c.execute(f"ALTER TABLE users ADD COLUMN {col} INTEGER DEFAULT 0")
    if "dir" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN dir TEXT")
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

    def read(self, rel: str, limit: int = 4096) -> bytes | None:
        """A small file's contents (None if it isn't there), through folders opened without following links."""
        parts = [p for p in rel.split("/") if p]
        fd = os.dup(self.fd)
        try:
            for p in parts[:-1]:
                nfd = os.open(p, safepath.DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = nfd
            f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
            try:
                return os.read(f, limit)
            finally:
                os.close(f)
        except OSError:
            return None
        finally:
            os.close(fd)

    def exists(self, rel: str) -> bool:
        parts = [p for p in rel.split("/") if p]
        try:
            fd = os.dup(self.fd)
            try:
                for p in parts[:-1]:
                    nfd = os.open(p, safepath.DIR_FLAGS, dir_fd=fd)
                    os.close(fd)
                    fd = nfd
                return safepath.lstat_at(fd, parts[-1]) is not None
            finally:
                os.close(fd)
        except OSError:
            return False


# ---------- backing up ----------

class Run:
    def __init__(self, g: Graph, store: Store, db: sqlite3.Connection, cfg: dict, log=print):
        self.g, self.store, self.db, self.cfg, self.log = g, store, db, cfg, log
        self.stats = {"mail_new": 0, "files_new": 0, "bytes": 0, "removed": 0, "errors": [], "events": 0, "contacts": 0, "sites": 0}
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
        return self.drive(uid, drive["id"], f"{udir}/OneDrive", "drive", "OneDrive")

    def drive(self, owner: str, did: str, base: str, key: str, part: str) -> int:
        """One drive (a user's OneDrive or a SharePoint document library), incrementally, into base."""
        uid = owner
        self.progress(True, part=part, folder="")
        root = self.g.get(f"/drives/{did}/root?$select=id")["id"]
        url = self._delta(uid, key) or f"/drives/{did}/root/delta?$select=id,name,parentReference,file,folder,deleted,eTag,cTag,size,root,lastModifiedDateTime,fileSystemInfo"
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
            rel = f"{base}/{p}"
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
        self._set_delta(uid, key, link)
        self.db.commit()
        return done

    # ----- calendars and contacts (no delta for whole folders: a cheap id/changeKey listing tells if anything changed) -----

    def _fingerprint(self, url: str) -> str:
        h = hashlib.sha256()
        for x in sorted((i["id"], i.get("changeKey") or "") for i in self.g.pages(url)):
            h.update(f"{x[0]}\0{x[1]}\n".encode())
        return h.hexdigest()

    def _export(self, uid: str, kind: str, fid: str, base: str, files: dict[str, bytes], used: set) -> int:
        """Write <base>.<ext> for each file (a folder's calendar/address book); a rename moves the old ones."""
        n, stem = 2, base
        while base.lower() in used:
            base, n = f"{stem} ({n})", n + 1
        used.add(base.lower())
        old = self._item(uid, kind, fid)
        if old and old[2] != base:
            for ext in files:
                self.store.move(f"{old[2]}.{ext}", f"{base}.{ext}")
        size = 0
        for ext, data in files.items():
            size += self.store.write(f"{base}.{ext}", lambda w, d=data: (w(d), len(d))[1])
        self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, path, size, folder) VALUES (?,?,?,?,?,0)", (uid, kind, fid, base, size))
        self.stats["bytes"] += size
        return size

    def _vanished(self, uid: str, kind: str, seen: set, exts: tuple) -> None:
        for (fid, path) in self.db.execute("SELECT id, path FROM items WHERE user=? AND kind=? AND deleted=0", (uid, kind)).fetchall():
            if fid in seen:
                continue
            if self.cfg["keep_deleted"]:
                self.db.execute("UPDATE items SET deleted=1 WHERE user=? AND kind=? AND id=?", (uid, kind, fid))
            else:
                for ext in exts:
                    self.store.remove(f"{path}.{ext}")
                self.db.execute("DELETE FROM items WHERE user=? AND kind=? AND id=?", (uid, kind, fid))
                self.stats["removed"] += 1

    def _folder_set(self, uid: str, kind: str, label: str, folders: list[tuple[str, str, str]], select: str, render) -> int:
        """folders: (id, name, list url). Re-exported only when something in them changed."""
        utc = 'outlook.timezone="UTC"'
        seen, used, count = set(), set(), 0
        for fid, name, url in folders:
            seen.add(fid)
            self.progress(True, folder=name)
            sep = "&" if "?" in url else "?"
            try:
                fp = self._fingerprint(f"{url}{sep}$select=id,changeKey&$top=500")
            except GraphError as e:
                if e.status in (400, 403, 404):                       # (e.g. a calendar shared in that can't be read)
                    self.log(f"{label}: {name}: skipped ({e})")
                    continue
                raise
            old = self._item(uid, kind, fid)
            want = f"{label}/{safe_name(name or fid[:12])}"
            row = self.db.execute("SELECT etag, deleted FROM items WHERE user=? AND kind=? AND id=?", (uid, kind, fid)).fetchone()
            if old and row and row[0] == fp and not row[1] and (old[2] == want or old[2].startswith(want + " (")):
                used.add(old[2].lower())                              # (nothing changed)
                cnt = self._item(uid, kind + "n", fid)
                count += cnt[4] if cnt else 0
                continue
            things = list(self.g.pages(f"{url}{sep}$select={select}&$top=200", prefer=utc))
            for t in things:
                body = t.get("body") or {}
                if body.get("contentType") == "html":
                    t["body"] = {"contentType": "text", "content": html_text(body.get("content") or "")}
            files = render(things, name)
            self._export(uid, kind, fid, want, files, used)
            self.db.execute("UPDATE items SET etag=?, deleted=0 WHERE user=? AND kind=? AND id=?", (fp, uid, kind, fid))
            self.db.execute("INSERT OR REPLACE INTO items (user, kind, id, size, folder) VALUES (?,?,?,?,0)",
                            (uid, kind + "n", fid, len(things)))      # (how many events/contacts, for the overview)
            count += len(things)
            self.db.commit()
        self._vanished(uid, kind, seen, ("ics", "json") if kind == "calendar" else ("vcf", "json"))
        for (fid,) in self.db.execute("SELECT id FROM items WHERE user=? AND kind=?", (uid, kind + "n")).fetchall():
            if fid not in seen:
                self.db.execute("DELETE FROM items WHERE user=? AND kind=? AND id=?", (uid, kind + "n", fid))
        self.db.commit()
        return count

    def calendars(self, u: dict, udir: str) -> int:
        uid = u["id"]
        self.progress(True, part="Calendar", folder="")
        cals = [(c["id"], c.get("name") or "Calendar", f"/users/{uid}/calendars/{c['id']}/events")
                for c in self.g.pages(f"/users/{uid}/calendars?$select=id,name&$top=100")]
        n = self._folder_set(uid, "calendar", f"{udir}/Calendar", cals, EVENT_FIELDS,
                             lambda evs, name: {"ics": m365fmt.ics(evs, name).encode(), "json": _json(evs)})
        self.stats["events"] += n
        return n

    def contacts(self, u: dict, udir: str) -> int:
        uid = u["id"]
        self.progress(True, part="Contacts", folder="")
        folders = [("default", "Contacts", f"/users/{uid}/contacts")]

        def walk(url, prefix):
            for f in self.g.pages(url):
                name = f"{prefix}{f.get('displayName') or f['id'][:12]}"
                folders.append((f["id"], name, f"/users/{uid}/contactFolders/{f['id']}/contacts"))
                walk(f"/users/{uid}/contactFolders/{f['id']}/childFolders?$top=100", name + " - ")
        walk(f"/users/{uid}/contactFolders?$top=100", "")
        n = self._folder_set(uid, "contacts", f"{udir}/Contacts", folders, CONTACT_FIELDS,
                             lambda cs, name: {"vcf": m365fmt.vcf(cs).encode(), "json": _json(cs)})
        self.stats["contacts"] += n
        return n

    # ----- SharePoint -----

    def site_list(self) -> list[dict]:
        want = [w.lower().rstrip("/") for w in self.cfg.get("sites") or []]
        out = []
        for s in self.g.pages("/sites?search=*&$select=id,name,displayName,webUrl,isPersonalSite&$top=200"):
            url = (s.get("webUrl") or "").rstrip("/")
            if s.get("isPersonalSite") or "-my.sharepoint." in url.lower():        # (people's OneDrives: done per user)
                continue
            if want and not ({url.lower(), (s.get("displayName") or "").lower(), (s.get("name") or "").lower()} & set(want)):
                continue
            out.append(s)
        return out

    def sharepoint(self) -> None:
        sites = self.site_list()
        self.log(f"SharePoint: {len(sites)} site(s)")
        for n, s in enumerate(sites, 1):
            sid = s["id"]
            name = s.get("displayName") or s.get("name") or sid[:12]
            self.progress(True, user=f"SharePoint: {name}", index=n, of=len(sites), part="SharePoint", folder="")
            sdir = self.stable_dir("site:" + sid, "", name)
            self.db.execute("INSERT INTO sites (id, name, url) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, url=excluded.url",
                            (sid, name, s.get("webUrl") or ""))
            err, done = [], 0
            try:
                for d in self.g.pages(f"/sites/{sid}/drives?$select=id,name,driveType"):
                    if d.get("driveType") != "documentLibrary":
                        continue
                    try:
                        lib = self.stable_dir("lib:" + d["id"], sdir, d.get("name") or d["id"][:12])
                        done += self.drive("site:" + sid, d["id"], f"SharePoint/{sdir}/{lib}",
                                           "drive:" + d["id"], "SharePoint")
                    except GraphError as e:
                        err.append(f"{d.get('name')}: {e}")
            except GraphError as e:
                err.append(str(e))
            for e in err:
                self.log(f"SharePoint {name}: {e}")
            self.log(f"SharePoint {name}: {done} new/changed file(s)")
            c = self.db.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM items WHERE user=? AND kind='drive' AND folder=0", ("site:" + sid,)).fetchone()
            self.db.execute("UPDATE sites SET files=?, bytes=?, error=?, last_ok=CASE WHEN ?='' THEN ? ELSE last_ok END WHERE id=?",
                            (c[0], c[1], "; ".join(err)[:500], "; ".join(err), int(time.time()), sid))
            self.db.commit()
            self.stats["errors"] += [f"SharePoint {name}: {e}" for e in err]
        self.stats["sites"] = len(sites)

    def stable_dir(self, key: str, parent: str, name: str) -> str:
        """A folder name for a site or library that stays the same from run to run: the first name it got (by its
        id), unique among its neighbours - two sites called the same never swap or mix their files."""
        row = self.db.execute("SELECT name FROM dirs WHERE key=?", (key,)).fetchone()
        if row:
            return row[0]
        want = safe_name(name)
        taken = {r[0].lower() for r in self.db.execute("SELECT name FROM dirs WHERE parent=?", (parent,))}
        if want.lower() in taken:
            want = safe_name(f"{name} [{hashlib.sha1(key.encode()).hexdigest()[:6]}]")
        self.db.execute("INSERT INTO dirs (key, parent, name) VALUES (?,?,?)", (key, parent, want))
        self.db.commit()
        return want

    # ----- whose folder is whose -----

    OWNER = ".cyn-owner"

    def user_dir(self, uid: str, upn: str) -> str:
        """A person's folder: named after their address, but tied to their account id (kept in the folder as
        .cyn-owner). An address that is given to someone else later never leads them into the old folder; a renamed
        address renames the folder."""
        want = safe_name(upn.lower())
        row = self.db.execute("SELECT dir FROM users WHERE id=?", (uid,)).fetchone()
        have = row[0] if row and row[0] else None

        def free(name):
            other = self.db.execute("SELECT 1 FROM users WHERE dir=? AND id<>?", (name, uid)).fetchone()
            if other:
                return False
            mark = self.store.read(f"{name}/{self.OWNER}")
            if mark is not None:
                return mark.decode("utf-8", "replace").strip() == uid
            return not self.store.exists(name) or have is None     # (an unmarked folder from before 1.14: its address's)
        if have and have != want and free(want) and not self.store.exists(want):
            self.store.move(have, want)                             # (the address was renamed: the folder follows)
            have = want
        if not have:
            have = want if free(want) else safe_name(f"{upn.lower()} [{hashlib.sha1(uid.encode()).hexdigest()[:6]}]")
        self.store.mkdir(have)
        if (self.store.read(f"{have}/{self.OWNER}") or b"").decode("utf-8", "replace").strip() != uid:
            data = uid.encode()
            self.store.write(f"{have}/{self.OWNER}", lambda w: (w(data), len(data))[1])
        self.db.execute("UPDATE users SET dir=? WHERE id=?", (have, uid))
        self.db.commit()
        return have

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
            udir = self.user_dir(uid, upn)
            err = []
            for what, on, fn in (("mail", self.cfg["mail"], self.mail), ("OneDrive", self.cfg["onedrive"], self.onedrive),
                                 ("calendar", self.cfg.get("calendars"), self.calendars), ("contacts", self.cfg.get("contacts"), self.contacts)):
                if not on:
                    continue
                try:
                    n = fn(u, udir)
                    self.log(f"{upn}: {what}: {n} new")
                except GraphError as e:
                    if what in ("mail", "calendar", "contacts") and e.code in ("MailboxNotEnabledForRESTAPI", "MailboxNotHostedInExchangeOnline", "ResourceNotFound"):
                        continue                                      # (no mailbox: not an error)
                    need = {"mail": "Mail.Read", "OneDrive": "Files.Read.All", "calendar": "Calendars.Read", "contacts": "Contacts.Read"}[what]
                    if e.status == 403 or e.code in ("ErrorAccessDenied", "Authorization_RequestDenied", "accessDenied"):
                        e = f"access denied - add the application permission {need} to the app in Microsoft Entra and grant admin consent"
                    err.append(f"{what}: {e}")
                    self.log(f"{upn}: {what}: {e}")
            counts = {k: self.db.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM items WHERE user=? AND kind=? AND folder=0",
                                         (uid, k)).fetchone() for k in ("mail", "drive")}
            nev, nco = (self.db.execute("SELECT COALESCE(SUM(size),0) FROM items WHERE user=? AND kind=?", (uid, k)).fetchone()[0]
                        for k in ("calendarn", "contactsn"))
            extra = self.db.execute("SELECT COALESCE(SUM(size),0) FROM items WHERE user=? AND kind IN ('calendar','contacts')", (uid,)).fetchone()[0]
            self.db.execute("UPDATE users SET mail=?, files=?, bytes=?, events=?, contacts=?, error=?, last_ok=CASE WHEN ?='' THEN ? ELSE last_ok END WHERE id=?",
                            (counts["mail"][0], counts["drive"][0], counts["mail"][1] + counts["drive"][1] + extra, nev, nco,
                             "; ".join(err)[:500], "; ".join(err), int(time.time()), uid))
            self.db.commit()
            self.stats["errors"] += [f"{upn}: {e}" for e in err]
        self.stats["users"] = len(users)
        if self.cfg.get("sharepoint"):
            try:
                self.sharepoint()
            except GraphError as e:
                self.log(f"SharePoint: {e}")
                self.stats["errors"].append(f"SharePoint: {e}")
        return self.stats


def _write_status(**v) -> dict:
    """Merge into status.json - under a lock (a backup and a restore may both be writing)."""
    import fcntl
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(STATUS + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(STATUS) as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        st.update(v)
        tmp = f"{STATUS}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, STATUS)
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
    calendars: bool = True
    contacts: bool = True
    sharepoint: bool = False
    sites: list[str] = Field([], max_length=2000)      # (just these SharePoint sites: name or address; empty = all)
    portal: bool = False                               # (people can browse and download their own backup)
    portal_match: bool = False                         # (NAS user name = the part of the Microsoft 365 address before @)
    portal_map: dict[str, str] = Field({}, max_length=5000)   # NAS user -> Microsoft 365 address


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
            "only": _addresses(b.only), "calendars": b.calendars, "contacts": b.contacts, "sharepoint": b.sharepoint,
            "sites": _sites(b.sites), "portal": b.portal, "portal_match": b.portal_match, "portal_map": _portal_map(b.portal_map)}


def _sites(items: list[str]) -> list[str]:
    out = sorted({x.strip().rstrip("/") for x in items if x.strip()})
    for x in out:
        if len(x) > 400 or re.search(r"[\x00-\x1f]", x):
            raise HTTPException(400, f"'{x[:60]}' isn't a site name or address")
    return out


def _portal_map(m: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in m.items():
        k = k.strip().lower()
        if not k and not v.strip():
            continue
        if not re.fullmatch(r"[a-z0-9_][a-z0-9_.@-]{0,63}", k):
            raise HTTPException(400, f"'{k}' isn't a NAS user name")
        out[k] = _addresses([v])[0] if v.strip() else ""
        if not out[k]:
            raise HTTPException(400, f"enter the Microsoft 365 address for '{k}'")
    return out


def _running() -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


@router.get("")
def overview(_=Depends(require_admin)):
    c = config()
    users, sites = [], []
    if os.path.exists(DB):
        db = _db()
        try:
            users = [{"id": r[0], "upn": r[1], "name": r[2], "mail": r[3], "files": r[4], "bytes": r[5], "last_ok": r[6], "error": r[7],
                      "events": r[8], "contacts": r[9]}
                     for r in db.execute("SELECT id, upn, name, mail, files, bytes, last_ok, error, events, contacts FROM users ORDER BY upn")]
            sites = [{"id": r[0], "name": r[1], "url": r[2], "files": r[3], "bytes": r[4], "last_ok": r[5], "error": r[6]}
                     for r in db.execute("SELECT id, name, url, files, bytes, last_ok, error FROM sites ORDER BY name")]
        finally:
            db.close()
    s = next((x for x in shares_mod.load() if x["name"] == c["share"]), None)
    st, running = read_status(), _running()
    if st.get("state") == "running" and not running and not DEV:      # (the run ended without saying so: e.g. a restart)
        st = {**st, "state": "stopped", "progress": None}
    return {"config": _public(c), "status": {**st, "running": running}, "users": users, "sites": sites,
            "permissions": PERMISSIONS, "intervals": INTERVALS,
            "restore_permissions": ["Mail.ReadWrite", "Files.ReadWrite.All", "Calendars.ReadWrite", "Contacts.ReadWrite"],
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
    for perm, path, on in (("Mail.Read", "/users/{id}/mailFolders?$top=1", c["mail"]),
                           ("Files.Read.All", "/users/{id}/drive?$select=id", c["onedrive"] or c["sharepoint"]),
                           ("Calendars.Read", "/users/{id}/calendars?$top=1", c["calendars"]),
                           ("Contacts.Read", "/users/{id}/contactFolders?$top=1", c["contacts"])):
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
        checks.append({**(res or {"permission": perm, "ok": None, "detail": "no users to check with"}), "needed": bool(on)})
    try:
        g.get("/sites?search=*&$select=id&$top=1")
        checks.append({"permission": "Sites.Read.All", "ok": True, "detail": "allowed", "needed": c["sharepoint"]})
    except GraphError as e:
        checks.append({"permission": "Sites.Read.All", "ok": False if e.status in (401, 403) else None, "detail": e.message,
                       "needed": c["sharepoint"]})
    checks[0]["needed"] = True
    return {"ok": all(x["ok"] is not False for x in checks if x["needed"]), "checks": checks}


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


# ---------- people's own backups (self-service) ----------
# Which backup is whose is decided by the administrator only: an explicit list (NAS user -> Microsoft 365
# address) or, if turned on, matching the NAS user name with the part of the address before the @. The
# email address people can set in their own profile is never used - anyone could enter someone else's.

_TICKETS: dict[str, tuple[float, str, str]] = {}


def owner_of(user: str, c: dict | None = None) -> dict | None:
    """The backed-up Microsoft 365 account of a NAS user ({id, upn, ...}), or None."""
    c = c or config()
    if not c["portal"] or not os.path.exists(DB):
        return None
    user = user.lower()
    db = _db()
    try:
        cols = "id, upn, name, mail, files, events, contacts, bytes, last_ok, dir, rowid"
        if user in c["portal_map"]:
            rows = db.execute(f"SELECT {cols} FROM users WHERE lower(upn)=?", (c["portal_map"][user],)).fetchall()
        elif c["portal_match"]:
            # (unique only: the same name in two of the tenant's domains matches no one; an address given to someone
            # in the list is theirs alone)
            taken = set(c["portal_map"].values())
            rows = [r for r in db.execute(f"SELECT {cols} FROM users").fetchall()
                    if (r[1] or "").lower().split("@")[0] == user and (r[1] or "").lower() not in taken]
        else:
            rows = []
    finally:
        db.close()
    if len(rows) > 1 and user in c["portal_map"]:
        # (an address given to someone new: the account backed up most recently has it now - each account keeps its
        # own folder, so the earlier one's files stay out of reach)
        rows = [max(rows, key=lambda r: (r[8] or 0, r[10]))]
    if len(rows) != 1:
        return None
    r = rows[0]
    return dict(zip(("id", "upn", "name", "mail", "files", "events", "contacts", "bytes", "last_ok", "dir"), r))


def _own_dir(user: str, rel: str = "") -> tuple[str, str]:
    """(share root, the full path of rel inside the user's own backup) - checked, not yet opened."""
    c = config()
    who = owner_of(user, c)
    if not who:
        raise HTTPException(404, "there is no Microsoft 365 backup for your account")
    try:
        root = os.path.realpath(backup_root(c))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    parts = [p for p in (rel or "").split("/") if p]
    if any(p in (".", "..") or p.startswith(".") or "\x00" in p for p in parts):
        raise HTTPException(400, "bad path")
    base = [safe_name(p) for p in c["folder"].split("/") if p] or ["Microsoft 365"]
    return root, os.path.join(root, *base, who.get("dir") or safe_name((who["upn"] or who["id"]).lower()), *parts)


@router.get("/me")
def me(user=Depends(current_user)):
    c = config()
    if not c["portal"]:
        return {"enabled": False}
    who = owner_of(user["user"], c)
    if not who:
        return {"enabled": True, "linked": False}
    return {"enabled": True, "linked": True, **{k: v for k, v in who.items() if k not in ("id", "dir")},
            "can_restore": bool(c["portal_restore"] and c["restore_client_id"] and c["restore_secret"]),
            "last_run": read_status().get("finished")}


@router.get("/me/list")
def me_list(path: str = "", offset: int = 0, limit: int = 300, user=Depends(current_user)):
    import stat as st_
    root, full = _own_dir(user["user"], path)
    try:
        fd = safepath.open_dir(root, full)
    except HTTPException as e:
        if e.status_code == 404:
            return {"path": path, "items": [], "total": 0}
        raise
    try:
        out = []
        for n in safepath.listdir_now(fd):
            if n.startswith("."):
                continue
            st = safepath.lstat_at(fd, n)
            if st is None or not (st_.S_ISDIR(st.st_mode) or st_.S_ISREG(st.st_mode)):
                continue
            out.append({"name": n, "dir": st_.S_ISDIR(st.st_mode), "size": st.st_size, "mtime": int(st.st_mtime)})
    finally:
        os.close(fd)
    out.sort(key=lambda x: (not x["dir"], x["name"].lower() if x["dir"] else -x["mtime"], x["name"].lower()))
    limit = max(1, min(limit, 1000))
    return {"path": path, "items": out[max(0, offset):max(0, offset) + limit], "total": len(out)}


class Ticket(BaseModel):
    path: str = Field("", max_length=4096)


@router.post("/me/download")
def me_ticket(b: Ticket, user=Depends(current_user)):
    _own_dir(user["user"], b.path)
    import secrets
    now = time.time()
    for k in [k for k, v in _TICKETS.items() if v[0] < now]:
        del _TICKETS[k]
    t = secrets.token_urlsafe(24)
    _TICKETS[t] = (now + 60, user["user"], b.path)
    return {"url": f"/api/m365/me/file?ticket={t}"}


@router.get("/me/file")
def me_file(ticket: str):
    import stat as st_

    from fastapi.responses import StreamingResponse

    from . import files as files_mod
    exp, who, rel = _TICKETS.pop(ticket, (0, "", ""))
    if exp < time.time():
        raise HTTPException(403, "download link expired - try again")
    root, full = _own_dir(who, rel)      # (checked again: the administrator may have changed the mapping meanwhile)
    pfd, name = safepath.open_parent(root, full)
    try:
        st = safepath.lstat_at(pfd, name)
    finally:
        os.close(pfd)
    if st is None:
        raise HTTPException(404, "not found")
    label = os.path.basename(full) if rel.strip("/") else "Microsoft 365 backup"
    if st_.S_ISDIR(st.st_mode):
        return StreamingResponse(files_mod.zip_stream([(full, label)], root=root), media_type="application/zip",
                                 headers=files_mod._disposition(label + ".zip"))
    return files_mod.file_response(root, full, headers=files_mod._disposition(name))


# ---------- restoring into Microsoft 365 (m365restore.py) ----------

RUNIT = "cyn-m365-restore"


class RestoreSettings(BaseModel):
    client_id: str = Field("", max_length=64)
    secret: str | None = Field(None, max_length=1024)      # None = keep the stored one
    portal_restore: bool = False


@router.put("/restore-settings")
def put_restore_settings(b: RestoreSettings, _=Depends(require_admin)):
    cid = b.client_id.strip()
    if cid and not GUID_RE.match(cid):
        raise HTTPException(400, "client ID: the restore app's Application (client) ID - a GUID")
    with _lock:
        c = config()
        c.update(restore_client_id=cid, restore_secret=c["restore_secret"] if b.secret is None else b.secret.strip(),
                 portal_restore=b.portal_restore)
        if not cid:
            c.update(restore_secret="", portal_restore=False)
        _save_config(c)
    return overview(None)


@router.post("/restore-test")
def restore_test(_=Depends(require_admin)):
    """Sign in with the restore app and show which of its permissions are granted."""
    from . import m365restore
    try:
        g = m365restore.restore_graph()
        roles = set(m365restore.token_roles(g))
    except GraphError as e:
        raise HTTPException(400, f"Microsoft refused the sign-in: {e.message}")
    return {"ok": all(p in roles for p in m365restore.PERMISSIONS),
            "checks": [{"permission": p, "ok": p in roles} for p in m365restore.PERMISSIONS]}


class RestoreReq(BaseModel):
    user: str = Field(max_length=100)
    path: str = Field("", max_length=4096)


_restore_lock = threading.Lock()
_me_restored: dict[str, float] = {}


def _start_restore(params: dict) -> None:
    from . import m365restore
    parts = [p for p in params["path"].split("/") if p]
    if any(p in (".", "..") or p.startswith(".") or "\x00" in p for p in parts) or (parts and parts[0] not in ("Mail", "OneDrive", "Calendar", "Contacts")):
        raise HTTPException(400, "choose mail, OneDrive files, a calendar or contacts to restore")
    c = config()
    if not (c["restore_client_id"] and c["restore_secret"]):
        raise HTTPException(400, "connect the restore app first (Settings > Restoring)")
    if DEV:
        m365restore.run_restore(params)
        return
    with _restore_lock:                     # (check, write and start as one: two requests can't swap each other's)
        if subprocess.run(["systemctl", "is-active", "--quiet", RUNIT]).returncode == 0:
            raise HTTPException(409, "a restore is running - wait for it to finish")
        with open(os.path.join(DIR, "restore.json"), "w") as f:
            json.dump(params, f)
        run(["systemctl", "reset-failed", RUNIT], check=False)
        run(["systemd-run", f"--unit={RUNIT}", "--collect", "--property=MemoryMax=1G", "--property=Nice=10",
             f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cynthology/backend",
             "/usr/bin/python3", "-m", "cynthology.m365restore"])


@router.post("/restore")
def admin_restore(b: RestoreReq, user=Depends(require_admin)):
    if not re.fullmatch(r"[A-Za-z0-9-]{1,100}", b.user):
        raise HTTPException(400, "bad account")
    _start_restore({"user": b.user, "path": b.path, "by": user["user"]})
    return {"ok": True}


class MeRestore(BaseModel):
    path: str = Field("", max_length=4096)


@router.post("/me/restore")
def me_restore(b: MeRestore, user=Depends(current_user)):
    """People restore their own backup - only into their own account, and only if the administrator allows it."""
    c = config()
    if not c["portal_restore"]:
        raise HTTPException(403, "restoring isn't turned on - ask your administrator")
    who = owner_of(user["user"], c)
    if not who:
        raise HTTPException(404, "there is no Microsoft 365 backup for your account")
    _own_dir(user["user"], b.path)                        # (the same checks as browsing)
    if time.time() - _me_restored.get(user["user"], 0) < 600:
        raise HTTPException(429, "you started a restore a few minutes ago - wait a little before the next one")
    _start_restore({"user": who["id"], "path": b.path, "by": user["user"]})
    _me_restored[user["user"]] = time.time()
    return {"ok": True}


@router.get("/restore-log")
def restore_log(_=Depends(require_admin)):
    try:
        with open(LOG + ".restore", errors="replace") as f:
            return {"log": f.read()[-60000:]}
    except FileNotFoundError:
        return {"log": ""}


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
