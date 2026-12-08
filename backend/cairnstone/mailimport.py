"""Mail Server: bring mailboxes over from another mail server (IMAP) - e.g. a hosting provider, Gmail,
Microsoft 365 with an app password, or Synology MailPlus.

Runs as its own systemd unit, one account after the other. For each folder it reads the messages
over IMAP (TLS, certificate always checked) and writes them straight into the person's Maildir,
keeping the read/answered/flagged state and the received date. It remembers how far it got, so
running it again only brings what's new (and a stopped import picks up where it left off).
Passwords are kept only while the import runs."""
from __future__ import annotations

import fcntl
import imaplib
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time

from .util import DEV, STATE_DIR

DIR = os.path.join(STATE_DIR, "mail")
JOB = os.path.join(DIR, "import-job.json")          # (holds the passwords: 0600, removed when done)
PROGRESS = os.path.join(DIR, "import-state.json")   # how far each account/folder got
STATUS = os.path.join(DIR, "import-status.json")
UNIT = "cyn-mail-import"
BATCH = 25
MAX_MSG = 200 * 1024 * 1024

SKIP_SPECIAL = {"\\all", "\\flagged", "\\important"}   # (Gmail's views: the same mail again)
SPECIAL = {"\\sent": "Sent", "\\drafts": "Drafts", "\\trash": "Trash", "\\junk": "Junk", "\\archive": "Archive"}
BY_NAME = {"sent": "Sent", "sent items": "Sent", "sent messages": "Sent", "sent mail": "Sent", "gesendet": "Sent",
           "gesendete elemente": "Sent", "drafts": "Drafts", "entwürfe": "Drafts", "trash": "Trash",
           "deleted items": "Trash", "deleted messages": "Trash", "papierkorb": "Trash", "junk": "Junk",
           "junk e-mail": "Junk", "junk email": "Junk", "spam": "Junk", "archive": "Archive"}
FLAGS = {"\\seen": "S", "\\answered": "R", "\\flagged": "F", "\\draft": "D"}


# ---------- pure helpers (unit tested) ----------

LIST_RE = re.compile(r'\((?P<flags>[^)]*)\) (?P<sep>"[^"]*"|NIL) (?P<name>.+)$')


def parse_list(line: bytes | str) -> tuple[list[str], str | None, str] | None:
    """One LIST response line -> (flags, separator, name)."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    m = LIST_RE.match(line)
    if not m:
        return None
    sep = None if m["sep"] == "NIL" else m["sep"][1:-1].replace('\\\\', '\\')
    name = m["name"].strip()
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1].replace('\\"', '"').replace('\\\\', '\\')
    return [f.lower() for f in m["flags"].split()], sep, imap_utf7_decode(name)


def imap_utf7_decode(s: str) -> str:
    """Modified UTF-7 (RFC 3501 mailbox names) -> text."""
    import base64
    out, i = [], 0
    while i < len(s):
        if s[i] == "&":
            j = s.find("-", i)
            if j < 0:
                return s
            chunk = s[i + 1:j]
            if not chunk:
                out.append("&")
            else:
                b = chunk.replace(",", "/")
                b += "=" * (-len(b) % 4)
                try:
                    out.append(base64.b64decode(b).decode("utf-16-be"))
                except (ValueError, UnicodeDecodeError):
                    return s
            i = j + 1
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def imap_quote(name: str) -> str:
    """A mailbox name for a command (modified UTF-7, quoted)."""
    import base64
    out, buf = [], ""

    def flush():
        nonlocal buf
        if buf:
            out.append("&" + base64.b64encode(buf.encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-")
            buf = ""
    for ch in name:
        if 0x20 <= ord(ch) <= 0x7e:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf += ch
    flush()
    return '"' + "".join(out).replace("\\", "\\\\").replace('"', '\\"') + '"'


def target_folder(flags: list[str], sep: str | None, name: str) -> str | None:
    """Where a folder from the other server goes here (None: skip it)."""
    if "\\noselect" in flags or "\\nonexistent" in flags or any(f in SKIP_SPECIAL for f in flags):
        return None
    if name.upper() == "INBOX":
        return "INBOX"
    for f in flags:
        if f in SPECIAL:
            return SPECIAL[f]
    parts = name.split(sep) if sep else [name]
    if parts[0].upper() == "INBOX" and len(parts) > 1:      # (INBOX.Sent on Courier-style servers)
        parts = parts[1:]
    if parts[0] == "[Gmail]" or parts[0] == "[Google Mail]":
        parts = parts[1:]
        if not parts:
            return None
    if len(parts) == 1 and parts[0].strip().lower() in BY_NAME:
        return BY_NAME[parts[0].strip().lower()]
    clean = [re.sub(r"[\x00-\x1f/*%]", "", p).replace(".", "-").strip() or "_" for p in parts]
    return "/".join(clean)


def maildir_flags(flags: list[str]) -> str:
    return "".join(sorted({FLAGS[f.lower()] for f in flags if f.lower() in FLAGS}))


FETCH_RE = re.compile(rb"UID (\d+)|FLAGS \(([^)]*)\)|INTERNALDATE \"([^\"]+)\"")


def parse_fetch_meta(meta: bytes) -> tuple[int | None, list[str], float | None]:
    uid, flags, when = None, [], None
    for m in FETCH_RE.finditer(meta):
        if m.group(1):
            uid = int(m.group(1))
        elif m.group(2) is not None:
            flags = m.group(2).decode("ascii", "replace").split()
        elif m.group(3):
            try:
                when = time.mktime(imaplib.Internaldate2tuple(b'INTERNALDATE "' + m.group(3) + b'"'))
            except (ValueError, TypeError, OverflowError):
                when = None
    return uid, flags, when


# ---------- status ----------

def _write(path: str, data: dict, mode: int = 0o600) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def status() -> dict:
    s = _read(STATUS)
    s["running"] = running()
    if s.get("state") == "running" and not s["running"]:
        s["state"] = "stopped"
    return s


def running() -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


# ---------- the import ----------

class Importer:
    def __init__(self, job: dict):
        self.job = job
        self.progress = _read(PROGRESS)
        self.st = {"state": "running", "started": time.time(), "accounts": [], "log": []}
        self.uid, self.gid = self._vmail()
        self.host = socket.gethostname().replace("/", "_").replace(":", "_")
        self.seq = 0

    def _vmail(self) -> tuple[int, int]:
        from .mailserver import vmail
        return vmail()

    def log(self, msg: str) -> None:
        self.st["log"] = (self.st["log"] + [time.strftime("%H:%M:%S ") + msg])[-200:]
        self.save()

    def save(self) -> None:
        _write(STATUS, self.st)

    def connect(self) -> imaplib.IMAP4:
        ctx = ssl.create_default_context()          # (the other server's certificate is always checked)
        host, port = self.job["host"], int(self.job["port"])
        if self.job.get("security") == "starttls":
            c = imaplib.IMAP4(host, port, timeout=60)
            c.starttls(ssl_context=ctx)
        else:
            c = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=60)
        return c

    # where things go on this NAS
    def folder_path(self, user: str, folder: str) -> str:
        subprocess.run(["doveadm", "mailbox", "create", "-u", user, "-s", folder], capture_output=True)
        r = subprocess.run(["doveadm", "mailbox", "path", "-u", user, folder], capture_output=True, text=True)
        path = r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else ""
        if not path.startswith("/"):
            raise RuntimeError(f"couldn't make the folder {folder}: {(r.stderr or '').strip()[-200:]}")
        for sub in ("cur", "new", "tmp"):
            os.makedirs(os.path.join(path, sub), exist_ok=True)
            os.chown(os.path.join(path, sub), self.uid, self.gid)
        return path

    def store(self, path: str, data: bytes, flags: list[str], when: float | None) -> None:
        self.seq += 1
        now = time.time()
        base = f"{int(now)}.M{int(now * 1e6) % 1000000}P{os.getpid()}Q{self.seq}.{self.host},S={len(data)}"
        tmp = os.path.join(path, "tmp", base)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chown(tmp, self.uid, self.gid)
        if when:
            os.utime(tmp, (when, when))             # (Dovecot takes the received date from here)
        os.rename(tmp, os.path.join(path, "cur", f"{base}:2,{maildir_flags(flags)}"))

    def run(self) -> None:
        accounts = self.job["accounts"]
        self.st["accounts"] = [{"login": a["login"], "user": a["user"], "state": "waiting", "done": 0, "total": None}
                               for a in accounts]
        self.save()
        bad = 0
        for i, a in enumerate(accounts):
            row = self.st["accounts"][i]
            row["state"] = "running"
            self.save()
            try:
                self.account(a, row)
                row["state"] = "done"
            except Exception as e:  # noqa: BLE001 - one account's trouble mustn't stop the others
                row["state"], row["error"] = "failed", _why(e)
                bad += 1
                self.log(f"{a['login']}: {_why(e)}")
            self.save()
        self.st.update(state="failed" if bad == len(accounts) else "done", finished=time.time(),
                       message=f"{len(accounts) - bad} of {len(accounts)} mailbox(es) brought over")
        self.save()

    def account(self, a: dict, row: dict) -> None:
        key = f"{self.job['host']}|{a['login']}|{a['user']}"
        prog = self.progress.setdefault(key, {})
        c = self.connect()
        try:
            c.login(a["login"], a["password"])
        except imaplib.IMAP4.error as e:
            raise RuntimeError("the other server refused the user name or password") from e
        try:
            typ, lines = c.list()
            folders = []
            for ln in lines or []:
                p = parse_list(ln)
                if p:
                    tgt = target_folder(*p)
                    if tgt:
                        folders.append((p[2], tgt))
            self.log(f"{a['login']} → {a['user']}: {len(folders)} folder(s)")
            total = 0
            for name, _ in folders:
                try:
                    typ, d = c.status(imap_quote(name), "(MESSAGES)")
                    total += int(re.search(rb"MESSAGES (\d+)", d[0]).group(1))
                except (imaplib.IMAP4.error, AttributeError, TypeError, IndexError):
                    pass
            row["total"] = total
            self.save()
            for name, tgt in folders:
                self.folder(c, a, row, prog, name, tgt)
                _write(PROGRESS, self.progress)
        finally:
            try:
                c.logout()
            except (imaplib.IMAP4.error, OSError):
                pass

    def folder(self, c: imaplib.IMAP4, a: dict, row: dict, prog: dict, name: str, tgt: str) -> None:
        typ, d = c.select(imap_quote(name), readonly=True)
        if typ != "OK":
            self.log(f"{a['login']}: skipped {name} (can't open it)")
            return
        uv = c.untagged_responses.get("UIDVALIDITY", [b"0"])[-1]
        uv = int(uv) if uv else 0
        p = prog.get(name) or {}
        if p.get("uidvalidity") != uv:
            p = {"uidvalidity": uv, "last": 0}
        typ, d = c.uid("SEARCH", None, f"UID {p['last'] + 1}:*")
        uids = sorted(u for u in (int(x) for x in (d[0] or b"").split()) if u > p["last"])
        if not uids:
            prog[name] = p
            return
        path = self.folder_path(a["user"], tgt)
        self.log(f"{a['login']}: {name} → {tgt}: {len(uids)} message(s)")
        for k in range(0, len(uids), BATCH):
            chunk = uids[k:k + BATCH]
            typ, data = c.uid("FETCH", ",".join(map(str, chunk)), "(UID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[])")
            if typ != "OK":
                raise RuntimeError(f"reading {name} failed")
            for item in data:
                if not isinstance(item, tuple) or len(item) < 2:
                    continue
                uid, flags, when = parse_fetch_meta(item[0])
                body = item[1]
                if uid is None or not isinstance(body, bytes):
                    continue
                if "\\Deleted" in flags or len(body) > MAX_MSG:
                    continue
                self.store(path, body, flags, when)
                row["done"] += 1
            p["last"] = chunk[-1]
            prog[name] = p
            _write(PROGRESS, self.progress)
            self.save()


def _why(e: Exception) -> str:
    if isinstance(e, ssl.SSLCertVerificationError):
        return "the other server's certificate isn't valid for that name (it must be a trusted certificate)"
    if isinstance(e, (socket.gaierror,)):
        return "that server name wasn't found"
    if isinstance(e, (ConnectionRefusedError, TimeoutError, socket.timeout)):
        return "couldn't connect to the other server (check the name and port)"
    return str(e)[-300:] or e.__class__.__name__


def start(job: dict) -> None:
    _write(JOB, job)
    _write(STATUS, {"state": "running", "started": time.time(), "accounts": [], "log": []})
    if DEV:
        return
    from .util import run
    run(["systemctl", "reset-failed", UNIT], check=False)
    run(["systemd-run", f"--unit={UNIT}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.mailimport"])


def stop() -> None:
    if not DEV:
        subprocess.run(["systemctl", "stop", UNIT], capture_output=True)


def main() -> None:
    import signal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))     # (stopped: still clean up the passwords)
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    lock = open(os.path.join(DIR, "import.lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    job = _read(JOB)
    try:
        if not job:
            return
        Importer(job).run()
    finally:
        try:
            os.unlink(JOB)                          # (the other server's passwords go away)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
