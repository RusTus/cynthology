"""Microsoft 365 Backup - putting things back into Microsoft 365.

Restores use their own app registration (application permissions Mail.ReadWrite, Files.ReadWrite.All,
Calendars.ReadWrite, Contacts.ReadWrite): the backup's app stays read-only, and restoring can stay unconnected until
it's needed. Nothing is ever overwritten - everything goes into new places named "Restored from NAS <date>":
  Mail      -> a mail folder of that name (with the backed-up folder structure below it). Messages come back as
               received messages (not drafts), with their dates, read, and with their attachments.
  OneDrive  -> a folder of that name in the person's OneDrive (large files in pieces); file dates kept.
  Calendar  -> a calendar "Restored from NAS <date> - <name>"; attendees aren't invited again (they're listed in the
               event's notes instead).
  Contacts  -> a contact folder "Restored from NAS <date> - <name>".
Files are read from the backup through folders opened without following links (safepath).
"""
import base64
import email
import email.policy
import email.utils
import json
import os
import stat
import sys
import time
import urllib.parse

from . import safepath
from .m365 import CONTACT_FIELDS, Graph, GraphError, config, safe_name

PERMISSIONS = ["Mail.ReadWrite", "Files.ReadWrite.All", "Calendars.ReadWrite", "Contacts.ReadWrite"]
SMALL = 3 << 20                 # (attachments up to this in one request; larger ones in pieces)
PIECE = 10 * 320 * 1024 * 4     # (upload pieces: a multiple of 320 KiB)


def restore_graph(c: dict | None = None) -> Graph:
    c = c or config()
    if not (c["tenant"] and c.get("restore_client_id") and c.get("restore_secret")):
        raise GraphError(0, "NotSetUp", "connect the restore app first (Settings > Restoring)")
    return Graph(c["tenant"], c["restore_client_id"], c["restore_secret"])


def token_roles(g: Graph) -> list[str]:
    """The application permissions the token carries (read from it - for showing what's missing, not for trust)."""
    tok = g.token()
    try:
        payload = tok.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("roles", [])
    except (IndexError, ValueError):
        return []


def eml_to_message(raw: bytes) -> tuple[dict, list[dict]]:
    """A message as Graph creates it (received, not a draft: its flags are set at creation) and its attachments."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)

    def addrs(h):
        return [{"emailAddress": {"name": n or a, "address": a}} for n, a in email.utils.getaddresses(msg.get_all(h, [])) if a]
    body = msg.get_body(preferencelist=("html", "plain"))
    content = body.get_content() if body is not None else ""
    out = {"subject": str(msg.get("Subject", "") or ""), "body": {"contentType": "html" if body is not None and body.get_content_type() == "text/html" else "text",
                                                                "content": content if isinstance(content, str) else ""},
           "toRecipients": addrs("To"), "ccRecipients": addrs("Cc"), "bccRecipients": addrs("Bcc"), "replyTo": addrs("Reply-To"),
           "internetMessageId": str(msg.get("Message-ID", "") or "") or None}
    frm = addrs("From")
    if frm:
        out["from"] = out["sender"] = frm[0]
    when = None
    try:
        d = email.utils.parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
        when = d.astimezone(__import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if d else None
    except (TypeError, ValueError):
        pass
    props = [{"id": "Integer 0x0E07", "value": "1"}]                 # (PR_MESSAGE_FLAGS: read, not unsent - not a draft)
    if when:
        props += [{"id": "SystemTime 0x0E06", "value": when}, {"id": "SystemTime 0x0039", "value": when}]   # (delivered / sent)
    out["singleValueExtendedProperties"] = props
    out = {k: v for k, v in out.items() if v not in (None, [], "")}
    atts = []
    for part in msg.iter_attachments():
        data = part.get_payload(decode=True)
        if data is None and part.get_content_type() == "message/rfc822":       # (a forwarded message: the message itself)
            try:
                data = part.get_content().as_bytes()
            except Exception:  # noqa: BLE001
                data = b""
        data = data or b""
        atts.append({"name": part.get_filename() or "attachment", "contentType": part.get_content_type(), "data": data,
                     "isInline": part.get_content_disposition() == "inline", "contentId": (part.get("Content-ID") or "").strip("<>") or None})
    if body is not None and body.get_content_type() == "text/html":     # (inline images of an HTML body)
        for part in msg.walk():
            if part.get("Content-ID") and not part.is_multipart() and part is not body and not part.get_filename():
                atts.append({"name": "image", "contentType": part.get_content_type(), "data": part.get_payload(decode=True) or b"",
                             "isInline": True, "contentId": part["Content-ID"].strip("<>")})
    return out, atts


def _why(e: Exception) -> str:
    return str(getattr(e, "detail", None) or e) or type(e).__name__


class Restorer:
    def __init__(self, g: Graph, share_root: str, user_dir: str, uid: str, log=print, stamp: str | None = None):
        self.g, self.root, self.udir, self.uid, self.log = g, os.path.realpath(share_root), user_dir, uid, log
        self.label = f"Restored from NAS {stamp or time.strftime('%Y-%m-%d %H%M')}"
        self.stats = {"mail": 0, "files": 0, "events": 0, "contacts": 0, "bytes": 0, "errors": []}
        self._folders = {}

    # ----- reading the backup -----
    def _full(self, rel: str) -> str:
        parts = [p for p in rel.split("/") if p]
        if any(p in (".", "..") or p.startswith(".") for p in parts):
            raise GraphError(0, "BadPath", "bad path")
        return os.path.join(self.udir, *parts)

    def _read(self, full: str, limit: int = 1 << 31) -> bytes:
        fd = safepath.open_file(self.root, full, os.O_RDONLY | os.O_NONBLOCK)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                raise GraphError(0, "BadFile", f"{os.path.basename(full)}: not a file, or too large")
            out = bytearray()
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    return bytes(out)
                out += b
        finally:
            os.close(fd)

    def _walk(self, full: str):
        """(relative folder, file name, size, mtime) below full - links and hidden items left out."""
        try:
            top = safepath.open_dir(self.root, full)
        except Exception:  # noqa: BLE001 - (a single file, or nothing)
            return
        try:
            for dirpath, dirs, files, dfd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files):
                    if f.startswith("."):
                        continue
                    st = safepath.lstat_at(dfd, f)
                    if st and stat.S_ISREG(st.st_mode):
                        yield (os.path.relpath(dirpath, ".") if dirpath != "." else ""), f, st.st_size, st.st_mtime
        finally:
            os.close(top)

    def _isdir(self, full: str) -> bool:
        try:
            os.close(safepath.open_dir(self.root, full))
            return True
        except Exception:  # noqa: BLE001
            return False

    # ----- everything / one part -----
    def run(self, rel: str = "") -> dict:
        parts = [p for p in rel.split("/") if p]
        top = parts[0] if parts else ""
        sub = "/".join(parts[1:])
        for what, fn in (("Mail", self.mail), ("OneDrive", self.onedrive), ("Calendar", self.calendars), ("Contacts", self.contacts)):
            if top in ("", what):
                try:
                    fn(sub)
                except Exception as e:  # noqa: BLE001
                    self.log(f"{what}: {_why(e)}")
                    self.stats["errors"].append(f"{what}: {_why(e)}")
        return self.stats

    # ----- mail -----
    def _mail_folder(self, path: list[str]) -> str:
        """The id of Restored.../<path>, made as needed."""
        key = "/".join(path)
        if key in self._folders:
            return self._folders[key]
        if not path:
            f = self.g.send("POST", f"/users/{self.uid}/mailFolders", {"displayName": self.label})
        else:
            parent = self._mail_folder(path[:-1])
            f = self.g.send("POST", f"/users/{self.uid}/mailFolders/{parent}/childFolders", {"displayName": path[-1]})
        self._folders[key] = f["id"]
        return f["id"]

    def mail(self, sub: str) -> None:
        base = self._full(f"Mail/{sub}" if sub else "Mail")
        items = list(self._walk(base)) if self._isdir(base) else [("", os.path.basename(base), 0, 0)] if base.endswith(".eml") else []
        if base.endswith(".eml") and not self._isdir(base):
            base = os.path.dirname(base)
        start = [p for p in sub.split("/") if p][:-1] if sub.endswith(".eml") else [p for p in sub.split("/") if p]
        for folder, name, _, _ in items:
            if not name.endswith(".eml"):
                continue
            path = start + [p for p in folder.split("/") if p]
            try:
                raw = self._read(os.path.join(base, folder, name), 150 << 20)
                msg, atts = eml_to_message(raw)
                created = self.g.send("POST", f"/users/{self.uid}/mailFolders/{self._mail_folder(path)}/messages", msg)
                for a in atts:
                    self._attach(created["id"], a)
                self.stats["mail"] += 1
                self.stats["bytes"] += len(raw)
            except Exception as e:  # noqa: BLE001 - (one bad message - a strange charset, a damaged file - never stops the rest)
                self.stats["errors"].append(f"{name}: {_why(e)}")
                self.log(f"mail {name}: {_why(e)}")

    def _attach(self, mid: str, a: dict) -> None:
        if len(a["data"]) <= SMALL:
            self.g.send("POST", f"/users/{self.uid}/messages/{mid}/attachments", {
                "@odata.type": "#microsoft.graph.fileAttachment", "name": a["name"], "contentType": a["contentType"],
                "contentBytes": base64.b64encode(a["data"]).decode(), "isInline": a["isInline"],
                **({"contentId": a["contentId"]} if a.get("contentId") else {})})
            return
        s = self.g.send("POST", f"/users/{self.uid}/messages/{mid}/attachments/createUploadSession",
                        {"AttachmentItem": {"attachmentType": "file", "name": a["name"], "size": len(a["data"]), "isInline": a["isInline"]}})
        self._pieces(s["uploadUrl"], a["data"])

    def _pieces(self, url: str, data: bytes) -> dict:
        out = {}
        for start in range(0, len(data), PIECE):
            out = self.g.put_upload(url, data[start:start + PIECE], start, len(data))
        return out

    # ----- OneDrive -----
    def onedrive(self, sub: str) -> None:
        base = self._full(f"OneDrive/{sub}" if sub else "OneDrive")
        if self._isdir(base):
            items = list(self._walk(base))
            prefix = [p for p in sub.split("/") if p]
        else:
            items = [("", os.path.basename(base), None, None)]
            prefix = [p for p in sub.split("/") if p][:-1]
            base = os.path.dirname(base)
        for folder, name, _, mtime in items:
            rel = "/".join([self.label, *prefix, *[p for p in folder.split("/") if p], name])
            try:
                full = os.path.join(base, folder, name)
                enc = urllib.parse.quote(rel)
                fd = safepath.open_file(self.root, full, os.O_RDONLY | os.O_NONBLOCK)
                try:
                    st = os.fstat(fd)
                    if not stat.S_ISREG(st.st_mode):
                        raise GraphError(0, "BadFile", f"{name}: not a file")
                    size = st.st_size
                    mtime = mtime or st.st_mtime
                    if size <= (4 << 20):
                        data = os.pread(fd, size, 0)
                        item = self.g.send("PUT", f"/users/{self.uid}/drive/root:/{enc}:/content?@microsoft.graph.conflictBehavior=rename",
                                           raw=data, ctype="application/octet-stream")
                    else:                                  # (big files: piece by piece from the disk, never all in memory)
                        s = self.g.send("POST", f"/users/{self.uid}/drive/root:/{enc}:/createUploadSession",
                                        {"item": {"@microsoft.graph.conflictBehavior": "rename"}})
                        item = {}
                        for start in range(0, size, PIECE):
                            item = self.g.put_upload(s["uploadUrl"], os.pread(fd, min(PIECE, size - start), start), start, size)
                finally:
                    os.close(fd)
                if item.get("id") and mtime:
                    when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))
                    self.g.send("PATCH", f"/users/{self.uid}/drive/items/{item['id']}", {"fileSystemInfo": {"lastModifiedDateTime": when}})
                self.stats["files"] += 1
                self.stats["bytes"] += size
            except Exception as e:  # noqa: BLE001
                self.stats["errors"].append(f"{name}: {_why(e)}")
                self.log(f"file {name}: {_why(e)}")

    # ----- calendars and contacts (from the .json copies, which hold everything) -----
    def _jsons(self, part: str, sub: str) -> list[tuple[str, list]]:
        base = self._full(part)
        out = []
        for folder, name, _, _ in self._walk(base):
            if not name.endswith(".json"):
                continue
            if sub and os.path.splitext(name)[0] != os.path.splitext(os.path.basename(sub))[0]:
                continue
            try:
                items = json.loads(self._read(os.path.join(base, folder, name), 64 << 20) or b"[]")
            except Exception as e:  # noqa: BLE001 - (damaged or too large: noted, the others still restored)
                self.stats["errors"].append(f"{name}: {_why(e)}")
                continue
            out.append((os.path.splitext(name)[0], items if isinstance(items, list) else []))
        return out

    def calendars(self, sub: str) -> None:
        for name, events in self._jsons("Calendar", sub):
            cal = self.g.send("POST", f"/users/{self.uid}/calendars", {"name": f"{self.label} - {name}"})
            for ev in events:
                if ev.get("type") == "occurrence":
                    continue
                body = (ev.get("body") or {}).get("content") or ""
                people = [((a.get("emailAddress") or {}).get("name") or (a.get("emailAddress") or {}).get("address") or "") for a in ev.get("attendees") or []]
                if people:                                     # (not invited again: listed instead)
                    body = (body + "\n\n" if body else "") + "Attendees: " + ", ".join(p for p in people if p)
                new = {k: ev[k] for k in ("subject", "start", "end", "isAllDay", "location", "categories", "showAs", "sensitivity",
                                          "importance", "recurrence") if ev.get(k) is not None}
                new["body"] = {"contentType": "text", "content": body}
                new["isReminderOn"] = False
                try:
                    self.g.send("POST", f"/users/{self.uid}/calendars/{cal['id']}/events", new)
                    self.stats["events"] += 1
                except Exception as e:  # noqa: BLE001
                    self.stats["errors"].append(f"{ev.get('subject', '?')}: {e}")
                    self.log(f"event {ev.get('subject', '?')}: {e}")

    def contacts(self, sub: str) -> None:
        keep = [f for f in CONTACT_FIELDS.split(",") if f not in ("id", "changeKey", "createdDateTime", "lastModifiedDateTime")]
        for name, people in self._jsons("Contacts", sub):
            folder = self.g.send("POST", f"/users/{self.uid}/contactFolders", {"displayName": f"{self.label} - {name}"})
            for c in people:
                new = {k: c[k] for k in keep if c.get(k) not in (None, "", [], {})}
                try:
                    self.g.send("POST", f"/users/{self.uid}/contactFolders/{folder['id']}/contacts", new)
                    self.stats["contacts"] += 1
                except Exception as e:  # noqa: BLE001
                    self.stats["errors"].append(f"{c.get('displayName', '?')}: {_why(e)}")
                    self.log(f"contact {c.get('displayName', '?')}: {_why(e)}")


# ---------- runs ----------

def run_restore(params: dict, g: Graph | None = None, log=None) -> dict:
    """params: {"user": account id, "path": inside their backup ("" = everything), "by": who asked}."""
    from . import m365
    os.makedirs(m365.DIR, mode=0o700, exist_ok=True)
    with open(m365.LOG + ".restore", "w") as lf:
        def say(msg):
            line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
            print(line, file=lf, flush=True)
            if log:
                log(line)
        m365._write_status(restore={"state": "running", "started": int(time.time()), "path": params.get("path", ""), "user": params.get("upn", "")})
        try:
            return _run(params, g, say)
        except Exception as e:  # noqa: BLE001 - (whatever happens, the status never stays "running")
            say(f"failed: {_why(e)}")
            return m365._write_status(restore={"state": "failed", "error": _why(e)[:500], "finished": int(time.time())})


def _run(params: dict, g, say) -> dict:
    from . import m365
    if True:
        try:
            c = config()
            db = m365._db()
            try:
                row = db.execute("SELECT upn, dir FROM users WHERE id=?", (params["user"],)).fetchone()
            finally:
                db.close()
            if not row:
                raise GraphError(0, "NoUser", "no backup of that account")
            root = m365.backup_root(c)
            base = [safe_name(p) for p in c["folder"].split("/") if p] or ["Microsoft 365"]
            udir = os.path.join(os.path.realpath(root), *base, row[1] or safe_name(row[0].lower()))
            g = g or restore_graph(c)
            say(f"restoring {params.get('path') or 'everything'} of {row[0]} into '{Restorer(g, root, udir, params['user']).label}'")
            r = Restorer(g, root, udir, params["user"], say)
            st = r.run(params.get("path", ""))
            state = "partial" if st["errors"] else "ok"
            say(f"done: {st['mail']} message(s), {st['files']} file(s), {st['events']} event(s), {st['contacts']} contact(s)")
            return m365._write_status(restore={**{k: v for k, v in st.items() if k != "errors"}, "state": state, "label": r.label,
                                               "errors": st["errors"][:20], "finished": int(time.time()), "user": row[0],
                                               "path": params.get("path", "")})
        except (GraphError, RuntimeError, OSError) as e:
            say(f"failed: {e}")
            return m365._write_status(restore={"state": "failed", "error": str(e)[:500], "finished": int(time.time())})


if __name__ == "__main__":
    from . import m365
    with open(os.path.join(m365.DIR, "restore.json")) as f:
        st = run_restore(json.load(f))
    if (st.get("restore") or {}).get("state") == "failed":
        from .notify import notify
        notify("warning", "Microsoft 365 restore failed", st["restore"].get("error", ""), event="backup")
    sys.exit(0)
