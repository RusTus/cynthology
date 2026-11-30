"""Microsoft 365 Backup against a fake Microsoft 365 (the HTTP level: sign-in, paging, delta links, throttling)."""
import io
import json
import os
import urllib.error
import urllib.parse

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import m365, shares  # noqa: E402

G = "https://graph.microsoft.com/v1.0"


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeTenant:
    """Users, mail folders with messages, and OneDrive items - with a change log for delta queries."""

    def __init__(self):
        self.users = [{"id": "u-alice", "userPrincipalName": "Alice@Contoso.com", "displayName": "Alice"},
                      {"id": "u-bob", "userPrincipalName": "bob@contoso.com", "displayName": "Bob"},
                      {"id": "u-guest", "userPrincipalName": "eve_x.com#EXT#@contoso.com", "displayName": "Guest"}]
        self.folders = {"u-alice": {"f-inbox": ("Inbox", None), "f-proj": ("Projects", "f-inbox"), "f-sent": ("Sent Items", None)}}
        self.messages = {}           # id -> dict(folder, subject, received, mime)
        self.mail_log = []           # (version, folder, id, removed)
        self.drive = {"u-alice": "d-alice", "u-bob": "d-bob"}
        self.items = {}              # drive -> {id: dict(name, parent, folder, content, ctag)}
        self.drive_log = []          # (version, drive, id, deleted)
        self.v = 0
        self.downloads = 0
        self.throttle_next = 0
        self.expire_token_once = False
        self.tokens = 0
        for d in ("d-alice", "d-bob", "d-site"):
            self.items[d] = {f"{d}-root": {"name": "root", "parent": None, "folder": True, "root": True}}
        self.calendars = {"u-alice": {"c-main": "Calendar", "c-team": "Team (EU)"}}
        self.events = {}             # id -> dict (calendar, + Graph fields)
        self.contact_folders = {"u-alice": {"cf-1": ("Suppliers", None), "cf-2": ("Overseas", "cf-1")}}
        self.contacts = {}           # id -> dict (folder: "default" or a folder id, + Graph fields)
        self.full_fetches = 0
        self.prefers = []
        self.sites = [{"id": "s-1", "name": "sales", "displayName": "Sales", "webUrl": "https://contoso.sharepoint.com/sites/sales"},
                      {"id": "s-me", "name": "alice", "displayName": "Alice", "isPersonalSite": True,
                       "webUrl": "https://contoso-my.sharepoint.com/personal/alice"}]
        self.site_drives = {"s-1": [{"id": "d-site", "name": "Documents", "driveType": "documentLibrary"},
                                    {"id": "d-pages", "name": "Site Pages", "driveType": "business"}]}

    def put_event(self, eid, cal, subject, **kw):
        self.v += 1
        self.events[eid] = {"calendar": cal, "id": eid, "iCalUId": f"uid-{eid}", "subject": subject, "changeKey": f"k{self.v}",
                            "start": {"dateTime": "2026-12-01T09:00:00.0000000", "timeZone": "UTC"},
                            "end": {"dateTime": "2026-12-01T10:00:00.0000000", "timeZone": "UTC"},
                            "body": {"contentType": "html", "content": f"<p>About {subject}</p>"}, **kw}

    def put_contact(self, cid, folder, name, **kw):
        self.v += 1
        self.contacts[cid] = {"folder": folder, "id": cid, "displayName": name, "changeKey": f"k{self.v}", **kw}

    # --- changes ---
    def add_mail(self, mid, folder, subject, received="2026-11-30T10:15:00Z"):
        self.v += 1
        self.messages[mid] = {"folder": folder, "subject": subject, "received": received,
                              "mime": f"Subject: {subject}\r\n\r\nbody of {mid}\r\n".encode()}
        self.mail_log.append((self.v, folder, mid, False))

    def move_mail(self, mid, to):
        self.v += 1
        old = self.messages[mid]["folder"]
        self.messages[mid]["folder"] = to
        self.mail_log += [(self.v, old, mid, True), (self.v, to, mid, False)]

    def delete_mail(self, mid):
        self.v += 1
        f = self.messages.pop(mid)["folder"]
        self.mail_log.append((self.v, f, mid, True))

    def put_item(self, d, iid, name, parent, folder=False, content=b""):
        self.v += 1
        old = self.items[d].get(iid, {})
        ctag = f"c{self.v}" if (folder or content != old.get("content")) else old.get("ctag")
        self.items[d][iid] = {"name": name, "parent": parent, "folder": folder, "content": content, "ctag": ctag}
        self.drive_log.append((self.v, d, iid, False))

    def delete_item(self, d, iid):
        self.v += 1
        self.items[d].pop(iid)
        self.drive_log.append((self.v, d, iid, True))

    # --- HTTP ---
    def opener(self, req, timeout):
        url = req.full_url
        if "login.microsoftonline.com" in url:
            self.tokens += 1
            return Resp(json.dumps({"access_token": f"tok{self.tokens}", "expires_in": 3600}).encode())
        if self.throttle_next:
            self.throttle_next -= 1
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "7"}, io.BytesIO(b"{}"))
        if self.expire_token_once:
            self.expire_token_once = False
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":{"code":"InvalidAuthenticationToken"}}'))
        assert req.headers.get("Authorization", "").startswith("Bearer tok")
        self.prefers.append(req.headers.get("Prefer"))
        u = urllib.parse.urlsplit(url)
        path, q = u.path.removeprefix("/v1.0"), urllib.parse.parse_qs(u.query)
        try:
            body = self.route(path, q)
        except KeyError:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b'{"error":{"code":"ResourceNotFound","message":"nope"}}'))
        return Resp(body if isinstance(body, bytes) else json.dumps(body).encode())

    def route(self, path, q):
        parts = path.strip("/").split("/")
        if parts == ["users"]:
            self.listed = True
            return {"value": self.users}
        if parts[0] == "users" and len(parts) == 2:
            u = next((u for u in self.users if u["userPrincipalName"].lower() == urllib.parse.unquote(parts[1]).lower()), None)
            if u is None:
                raise KeyError(path)                                 # (-> 404)
            return u
        if parts[0] == "users" and parts[2] == "mailFolders":
            uid = parts[1]
            if uid not in self.folders:
                raise urllib.error.HTTPError(path, 404, "nf", {}, io.BytesIO(b'{"error":{"code":"MailboxNotEnabledForRESTAPI","message":"no mailbox"}}'))
            fs = self.folders[uid]
            if len(parts) == 3:
                return {"value": [self._f(uid, k) for k, (n, p) in fs.items() if p is None]}
            fid = parts[3]
            if parts[4] == "childFolders":
                return {"value": [self._f(uid, k) for k, (n, p) in fs.items() if p == fid]}
            if parts[4:] == ["messages", "delta"]:
                since = int(q.get("since", ["-1"])[0])
                if since < 0:
                    vals = [{"id": m, "subject": d["subject"], "receivedDateTime": d["received"]} for m, d in self.messages.items() if d["folder"] == fid]
                else:
                    vals = []
                    for v, f, m, removed in self.mail_log:
                        if v > since and f == fid:
                            if removed:
                                vals.append({"id": m, "@removed": {"reason": "deleted"}})
                            elif m in self.messages:
                                vals.append({"id": m, "subject": self.messages[m]["subject"], "receivedDateTime": self.messages[m]["received"]})
                # (two pages, to exercise paging)
                half = len(vals) // 2
                if "page" not in q and half:
                    return {"value": vals[:half], "@odata.nextLink": f"{G}{path}?since={since}&page=2"}
                vals = vals[half:] if "page" in q else vals
                return {"value": vals, "@odata.deltaLink": f"{G}{path}?since={self.v}"}
        if parts[0] == "users" and len(parts) == 5 and parts[2] == "messages" and parts[4] == "$value":
            self.downloads += 1
            return self.messages[parts[3]]["mime"]
        if parts[0] == "users" and parts[2] == "calendars":
            cals = self.calendars.get(parts[1])
            if cals is None:
                raise KeyError(path)
            if len(parts) == 3:
                return {"value": [{"id": k, "name": n} for k, n in cals.items()]}
            return self._list([e for e in self.events.values() if e["calendar"] == parts[3]], q)
        if parts[0] == "users" and parts[2] == "contacts":
            if parts[1] not in self.contact_folders:
                raise KeyError(path)
            return self._list([c for c in self.contacts.values() if c["folder"] == "default"], q)
        if parts[0] == "users" and parts[2] == "contactFolders":
            fs = self.contact_folders[parts[1]]
            if len(parts) == 3:
                return {"value": [{"id": k, "displayName": n} for k, (n, p) in fs.items() if p is None]}
            if parts[4] == "childFolders":
                return {"value": [{"id": k, "displayName": n} for k, (n, p) in fs.items() if p == parts[3]]}
            return self._list([c for c in self.contacts.values() if c["folder"] == parts[3]], q)
        if parts == ["sites"]:
            return {"value": self.sites}
        if parts[0] == "sites" and parts[2] == "drives":
            return {"value": self.site_drives.get(parts[1], [])}
        if parts[0] == "users" and parts[2] == "drive":
            return {"id": self.drive[parts[1]]}
        if parts[0] == "drives":
            d = parts[1]
            if parts[2:] == ["root"]:
                return {"id": f"{d}-root"}
            if parts[2:] == ["root", "delta"]:
                since = int(q.get("since", ["-1"])[0])
                if since < 0:
                    ids = list(self.items[d])
                    out = [self._item(d, i) for i in ids]
                else:
                    out = []
                    for v, dd, i, deleted in self.drive_log:
                        if v > since and dd == d:
                            out.append({"id": i, "deleted": {}} if deleted else self._item(d, i))
                return {"value": out, "@odata.deltaLink": f"{G}{path}?since={self.v}"}
            if parts[2] == "items" and parts[4] == "content":
                self.downloads += 1
                return self.items[d][parts[3]]["content"]
        raise KeyError(path)

    def _list(self, things, q):
        sel = q.get("$select", [""])[0].split(",")
        if set(sel) != {"id", "changeKey"}:
            self.full_fetches += 1
        return {"value": [{k: v for k, v in t.items() if k in sel} for t in things]}

    def _f(self, uid, fid):
        n, p = self.folders[uid][fid]
        return {"id": fid, "displayName": n, "childFolderCount": sum(1 for _, pp in self.folders[uid].values() if pp == fid)}

    def _item(self, d, i):
        it = self.items[d][i]
        out = {"id": i, "name": it["name"]}
        if it.get("root"):
            return {**out, "root": {}, "folder": {}}
        out["parentReference"] = {"id": it["parent"]}
        if it["folder"]:
            out["folder"] = {}
        else:
            out.update(file={}, size=len(it["content"]), cTag=it["ctag"])
        return out


@pytest.fixture
def env(tmp_path, monkeypatch):
    share = tmp_path / "backups"
    share.mkdir()
    monkeypatch.setattr(shares, "load", lambda: [{"name": "backups", "path": str(share), "read_users": [], "write_users": ["@administrators"]}])
    for k, v in {"DIR": tmp_path / "state", "CFG": tmp_path / "state/tenant.json", "DB": tmp_path / "state/index.db",
                 "STATUS": tmp_path / "state/status.json", "LOG": tmp_path / "state/run.log"}.items():
        monkeypatch.setattr(m365, k, str(v))
    os.makedirs(tmp_path / "state")
    m365._save_config({"tenant": "contoso.onmicrosoft.com", "client_id": "1a2b3c4d-1111-2222-3333-444455556666",
                       "secret": "s3cret", "share": "backups", "folder": "Microsoft 365", "interval": 60, "enabled": True,
                       "mail": True, "onedrive": True, "keep_deleted": True, "exclude": [], "calendars": True, "contacts": True})
    t = FakeTenant()
    sleeps = []
    g = m365.Graph("contoso.onmicrosoft.com", "x", "s3cret", opener=t.opener, sleep=sleeps.append)
    base = share / "Microsoft 365"
    return t, g, base, sleeps


def _tree(base):
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file() and not p.name.startswith("."))


def test_first_run_then_nothing_new(env):
    t, g, base, _ = env
    t.add_mail("m1", "f-inbox", "Hello there")
    t.add_mail("m2", "f-proj", "Q4 plan: draft/v2?")
    t.add_mail("m3", "f-inbox", "Third")
    t.put_item("d-alice", "fo1", "Documents", "d-alice-root", folder=True)
    t.put_item("d-alice", "fi1", "report.docx", "fo1", content=b"DOCX1")
    t.put_item("d-bob", "fi2", "notes.txt", "d-bob-root", content=b"bob notes")
    st = m365.run_backup(g)
    assert st["state"] == "ok", st
    files = _tree(base)
    assert any(f.startswith("alice@contoso.com/Mail/Inbox/") and f.endswith(".eml") and "Hello there" in f for f in files), files
    assert any(f.startswith("alice@contoso.com/Mail/Inbox/Projects/") and "Q4 plan_ draft_v2_" in f for f in files), files
    assert "alice@contoso.com/OneDrive/Documents/report.docx" in files
    assert "bob@contoso.com/OneDrive/notes.txt" in files                      # (no mailbox: just the files)
    assert not any("EXT" in f for f in files)                                   # (guests left out)
    assert (base / "alice@contoso.com/OneDrive/Documents/report.docx").read_bytes() == b"DOCX1"
    hello = next(base.rglob("*Hello there*.eml"))
    assert int(hello.stat().st_mtime) == 1796033700                             # (the message's own time: 2026-11-30 10:15 UTC)
    eml = hello.read_bytes()
    assert eml.startswith(b"Subject: Hello there")
    n = t.downloads
    assert m365.run_backup(g)["summary"] == {"users": 2, "mail_new": 0, "files_new": 0, "bytes": 0, "removed": 0}
    assert t.downloads == n                                                     # (incremental: nothing downloaded again)


def test_changes_moves_and_deletions(env):
    t, g, base, _ = env
    t.add_mail("m1", "f-inbox", "Move me")
    t.add_mail("m2", "f-inbox", "Delete me")
    t.put_item("d-alice", "fo1", "Work", "d-alice-root", folder=True)
    t.put_item("d-alice", "fi1", "a.txt", "fo1", content=b"one")
    t.put_item("d-alice", "fi2", "gone.txt", "d-alice-root", content=b"x")
    m365.run_backup(g)
    t.move_mail("m1", "f-proj")
    t.delete_mail("m2")
    t.add_mail("m3", "f-sent", "New one")
    t.put_item("d-alice", "fo1", "Work 2026", "d-alice-root", folder=True)      # (folder renamed)
    t.put_item("d-alice", "fi1", "a.txt", "fo1", content=b"two")                # (changed)
    t.put_item("d-alice", "fo2", "Archive", "d-alice-root", folder=True)
    t.delete_item("d-alice", "fi2")
    st = m365.run_backup(g)
    assert st["state"] == "ok", st
    files = _tree(base)
    assert any("Mail/Inbox/Projects/" in f and "Move me" in f for f in files)
    assert not any("Mail/Inbox/2026" in f and "Move me" in f for f in files if "/Projects/" not in f)
    assert any("Delete me" in f for f in files)                                 # (kept: "keep deleted items")
    assert any("Mail/Sent Items/" in f and "New one" in f for f in files)
    assert (base / "alice@contoso.com/OneDrive/Work 2026/a.txt").read_bytes() == b"two"
    assert not (base / "alice@contoso.com/OneDrive/Work").exists()
    assert (base / "alice@contoso.com/OneDrive/gone.txt").exists()               # (kept)
    # now without keeping deleted items: the next deletions really go
    c = m365.config()
    c["keep_deleted"] = False
    m365._save_config(c)
    t.delete_mail("m3")
    t.delete_item("d-alice", "fi1")
    m365.run_backup(g)
    files = _tree(base)
    assert not any("New one" in f for f in files)
    assert not (base / "alice@contoso.com/OneDrive/Work 2026/a.txt").exists()


def test_moved_mail_seen_in_new_folder_first_is_not_deleted(env):
    t, g, base, _ = env
    c = m365.config()
    c["keep_deleted"] = False
    m365._save_config(c)
    t.add_mail("m1", "f-sent", "Travels")
    m365.run_backup(g)
    t.move_mail("m1", "f-inbox")         # (Inbox is processed before Sent Items: the add comes before the removal)
    m365.run_backup(g)
    assert any("Mail/Inbox/" in f and "Travels" in f for f in _tree(base))


def test_throttling_and_expired_token(env):
    t, g, base, sleeps = env
    t.add_mail("m1", "f-inbox", "Hi")
    t.throttle_next = 2
    t.expire_token_once = True
    assert m365.run_backup(g)["state"] == "ok"
    assert sleeps[:2] == [7.0, 7.0]                                             # (Retry-After honoured)
    assert t.tokens >= 2                                                        # (signed in again after the 401)


def test_hostile_names_stay_inside(env):
    t, g, base, _ = env
    t.put_item("d-alice", "fo1", "..", "d-alice-root", folder=True)
    t.put_item("d-alice", "fi1", "../../../etc/passwd", "fo1", content=b"x")
    t.put_item("d-alice", "fi2", "CON.txt", "d-alice-root", content=b"y")
    t.add_mail("m1", "f-inbox", "../../escape \x00 me")
    assert m365.run_backup(g)["state"] == "ok"
    for p in base.rglob("*"):
        assert os.path.realpath(p).startswith(os.path.realpath(base))
    assert (base / "alice@contoso.com/OneDrive/_/.._.._.._etc_passwd").read_bytes() == b"x"
    assert (base / "alice@contoso.com/OneDrive/_CON.txt").exists()


def test_planted_link_is_not_followed(env, tmp_path):
    t, g, base, _ = env
    t.put_item("d-alice", "fi1", "a.txt", "d-alice-root", content=b"x")
    outside = tmp_path / "outside"
    outside.mkdir()
    base.mkdir(parents=True)
    os.symlink(outside, base / "alice@contoso.com")
    st = m365.run_backup(g)
    assert list(outside.iterdir()) == []                                        # (nothing written through the link)
    assert st["state"] in ("partial", "failed")


def test_settings_api_keeps_secret_hidden(env):
    app = FastAPI()
    app.include_router(m365.router)
    app.dependency_overrides[m365.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    d = c.get("/api/m365").json()
    assert d["config"]["has_secret"] and "secret" not in d["config"]
    good = {"tenant": "contoso.onmicrosoft.com", "client_id": "1a2b3c4d-1111-2222-3333-444455556666", "share": "backups"}
    assert c.put("/api/m365/settings", json={**good, "tenant": "evil/../x"}).status_code == 400
    assert c.put("/api/m365/settings", json={**good, "client_id": "nope"}).status_code == 400
    assert c.put("/api/m365/settings", json={**good, "interval": 7}).status_code == 400
    r = c.put("/api/m365/settings", json={**good, "folder": "../../etc", "enabled": True})   # (secret kept: None)
    assert r.status_code == 200 and r.json()["config"]["folder"] == "etc"      # ("..": dropped)
    assert m365.config()["secret"] == "s3cret"


def test_safe_name():
    assert m365.safe_name("a/b\\c:d*e?") == "a_b_c_d_e_"
    assert m365.safe_name("..") == "_" and m365.safe_name("") == "_"
    assert m365.safe_name("NUL.txt") == "_NUL.txt"
    assert len(m365.safe_name("é" * 300).encode()) <= 120


def test_schedule(env):
    assert m365.due(now=10**10) is True
    m365._write_status(started=10**10 - 600)
    assert m365.due(now=10**10) is False                                        # (hourly; 10 minutes ago)
    assert m365.due(now=10**10 + 3000) is True


def test_token_never_leaves_graph():
    import http.server
    import threading
    import urllib.request
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen[self.path] = self.headers.get("Authorization")
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.2:{self.server.server_port}/file")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"data")

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/start", headers={"Authorization": "Bearer secret"})
        with pytest.raises(urllib.error.URLError):          # (a redirect to plain http is refused outright)
            m365._OPENER.open(req, timeout=5)
        assert seen.get("/start") == "Bearer secret" and "/file" not in seen
    finally:
        srv.shutdown()
    g = m365.Graph("t", "c", "s", opener=lambda r, t: pytest.fail("must not be called"))
    g._token, g._exp = "tok", 10**12
    with pytest.raises(m365.GraphError):
        g.get("https://evil.example/users")                 # (only Graph addresses get the token)


def test_redirect_to_storage_host_drops_the_token():
    import urllib.request
    h = m365._NoAuthOnRedirect()
    req = urllib.request.Request("https://graph.microsoft.com/v1.0/drives/d/items/i/content", headers={"Authorization": "Bearer secret"})
    new = h.redirect_request(req, None, 302, "Found", {}, "https://contoso.sharepoint.com/download.aspx?tempauth=x")
    assert "Authorization" not in new.headers and new.full_url.startswith("https://contoso.sharepoint.com/")
    same = h.redirect_request(req, None, 302, "Found", {}, "https://graph.microsoft.com/v1.0/other")
    assert same.headers.get("Authorization") == "Bearer secret"


def test_only_these_users(env):
    t, g, base, _ = env
    t.add_mail("m1", "f-inbox", "Hi")
    t.put_item("d-bob", "fi2", "notes.txt", "d-bob-root", content=b"bob notes")
    c = m365.config()
    c["only"] = ["bob@contoso.com", "nobody@contoso.com"]
    m365._save_config(c)
    st = m365.run_backup(g)
    assert not getattr(t, "listed", False)                      # (just looked up - not the whole organisation)
    assert _tree(base) == ["bob@contoso.com/OneDrive/notes.txt"]
    assert st["state"] == "partial" and "nobody@contoso.com: no such user" in st["error"]
    assert m365._addresses([" Alice@Contoso.com ", "alice@contoso.com"]) == ["alice@contoso.com"]
    with pytest.raises(Exception):
        m365._addresses(["not an address"])


def test_progress_is_reported_and_cleared(env, monkeypatch):
    t, g, base, _ = env
    for i in range(5):
        t.add_mail(f"m{i}", "f-inbox", f"Message {i}")
    seen = []
    real = m365._write_status
    monkeypatch.setattr(m365, "_write_status", lambda **v: (seen.append(v.get("progress")) if "progress" in v else None, real(**v))[1])
    st = m365.run_backup(g)
    shown = [p for p in seen if p]
    assert any(p.get("user") == "Alice" and p.get("of") == 2 for p in shown)
    assert any(p.get("part") == "Mail" and p.get("folder") == "Inbox" for p in shown)
    assert st.get("progress") is None                                          # (gone when finished)


# ---------- phase 2: calendars, contacts, SharePoint, people's own backups ----------

def test_calendars_and_contacts(env):
    t, g, base, _ = env
    t.put_event("e1", "c-main", "Standup", recurrence={"pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"]},
                                                       "range": {"type": "noEnd"}})
    t.put_event("e2", "c-team", "Offsite; day 1", isAllDay=True, start={"dateTime": "2026-12-03T00:00:00.0000000"},
                end={"dateTime": "2026-12-04T00:00:00.0000000"})
    t.put_contact("p1", "default", "Pat Example", emailAddresses=[{"address": "pat@example.com"}], mobilePhone="+1 555 0100")
    t.put_contact("p2", "cf-2", "Sam Sample", companyName="Example Ltd")
    st = m365.run_backup(g)
    assert st["state"] == "ok", st
    files = _tree(base)
    a = "alice@contoso.com/"
    for f in ("Calendar/Calendar.ics", "Calendar/Calendar.json", "Calendar/Team (EU).ics", "Contacts/Contacts.vcf",
              "Contacts/Contacts.json", "Contacts/Suppliers.vcf", "Contacts/Suppliers - Overseas.vcf"):
        assert a + f in files, files
    ics = (base / a / "Calendar/Calendar.ics").read_text()
    assert "SUMMARY:Standup" in ics and "RRULE:FREQ=WEEKLY;BYDAY=MO" in ics and "DTSTART:20261201T090000Z" in ics
    assert "DESCRIPTION:About Standup" in ics                                 # (HTML body -> text)
    assert "DTSTART;VALUE=DATE:20261203" in (base / a / "Calendar/Team (EU).ics").read_text()
    vcf = (base / a / "Contacts/Contacts.vcf").read_text()
    assert "FN:Pat Example" in vcf and "EMAIL;TYPE=INTERNET:pat@example.com" in vcf
    assert "ORG:Example Ltd;" in (base / a / "Contacts/Suppliers - Overseas.vcf").read_text()
    assert json.loads((base / a / "Calendar/Calendar.json").read_text())[0]["id"] == "e1"
    assert 'outlook.timezone="UTC"' in t.prefers                              # (times asked for in UTC)
    db = m365._db()
    assert db.execute("SELECT events, contacts FROM users WHERE id='u-alice'").fetchone() == (2, 2)
    # nothing changed: only the cheap id/changeKey listings
    n = t.full_fetches
    m365.run_backup(g)
    assert t.full_fetches == n
    # one event changed, a calendar renamed, another deleted (keep_deleted off)
    c = m365.config()
    c["keep_deleted"] = False
    m365._save_config(c)
    t.put_event("e1", "c-main", "Standup (moved)")
    t.calendars["u-alice"]["c-main"] = "Work"
    del t.calendars["u-alice"]["c-team"]
    m365.run_backup(g)
    files = _tree(base)
    assert a + "Calendar/Work.ics" in files and a + "Calendar/Calendar.ics" not in files
    assert not any("Team (EU)" in f for f in files)
    assert "SUMMARY:Standup (moved)" in (base / a / "Calendar/Work.ics").read_text()


def test_sharepoint_libraries(env):
    t, g, base, _ = env
    c = m365.config()
    c.update(sharepoint=True, mail=False, onedrive=False, calendars=False, contacts=False)
    m365._save_config(c)
    t.put_item("d-site", "sf1", "Price list.xlsx", "d-site-root", content=b"XLSX")
    st = m365.run_backup(g)
    assert st["state"] == "ok", st
    assert _tree(base) == ["SharePoint/Sales/Documents/Price list.xlsx"]       # (personal sites and non-library drives skipped)
    db = m365._db()
    assert db.execute("SELECT name, files, bytes FROM sites").fetchall() == [("Sales", 1, 4)]
    t.put_item("d-site", "sf1", "Price list 2027.xlsx", "d-site-root", content=b"XLSX")
    m365.run_backup(g)
    assert _tree(base) == ["SharePoint/Sales/Documents/Price list 2027.xlsx"]
    c["sites"] = ["Marketing"]
    m365._save_config(c)
    assert m365.Run(g, None, db, m365.config()).site_list() == []


def _portal(env, monkeypatch, **cfg):
    t, g, base, _ = env
    t.users.append({"id": "u-alice2", "userPrincipalName": "alice@fabrikam.com", "displayName": "Other Alice"})
    t.put_item("d-alice", "fo1", "Docs", "d-alice-root", folder=True)
    t.put_item("d-alice", "fi1", "a.txt", "fo1", content=b"alice's file")
    t.drive["u-alice2"] = "d-alice"
    m365.run_backup(g)
    c = m365.config()
    c.update(portal=True, **cfg)
    m365._save_config(c)
    app = FastAPI()
    app.include_router(m365.router)
    who = {"user": "alice"}
    app.dependency_overrides[m365.current_user] = lambda: {"user": who["user"], "admin": False}
    return TestClient(app), who, base


def test_portal_explicit_mapping(env, monkeypatch):
    c, who, base = _portal(env, monkeypatch, portal_map={"alice": "alice@contoso.com"})
    d = c.get("/api/m365/me").json()
    assert d["linked"] and d["upn"] == "Alice@Contoso.com"
    top = c.get("/api/m365/me/list").json()
    assert [i["name"] for i in top["items"]] == ["Calendar", "Contacts", "Mail", "OneDrive"]
    assert [i["name"] for i in c.get("/api/m365/me/list", params={"path": "OneDrive/Docs"}).json()["items"]] == ["a.txt"]
    for bad in ("../bob@contoso.com", "OneDrive/../../bob@contoso.com", ".hidden", "OneDrive/./Docs"):
        assert c.get("/api/m365/me/list", params={"path": bad}).status_code == 400, bad
    url = c.post("/api/m365/me/download", json={"path": "OneDrive/Docs/a.txt"}).json()["url"]
    r = c.get(url)
    assert r.status_code == 200 and r.content == b"alice's file" and "attachment" in r.headers["content-disposition"]
    assert c.get(url).status_code == 403                                      # (single use)
    z = c.get(c.post("/api/m365/me/download", json={"path": "OneDrive"}).json()["url"])
    assert z.headers["content-type"] == "application/zip" and z.content[:2] == b"PK"
    # a link planted in the backup isn't followed
    os.symlink("/etc/passwd", base / "alice@contoso.com/OneDrive/Docs/link.txt")
    assert "link.txt" not in [i["name"] for i in c.get("/api/m365/me/list", params={"path": "OneDrive/Docs"}).json()["items"]]
    r = c.get(c.post("/api/m365/me/download", json={"path": "OneDrive/Docs/link.txt"}).json()["url"])
    assert r.status_code != 200 or b"root:" not in r.content
    # someone not on the list sees nothing
    who["user"] = "bob"
    assert c.get("/api/m365/me").json() == {"enabled": True, "linked": False}
    assert c.get("/api/m365/me/list").status_code == 404
    assert c.post("/api/m365/me/download", json={"path": ""}).status_code == 404


def test_portal_match_by_name_is_unambiguous(env, monkeypatch):
    c, who, _ = _portal(env, monkeypatch, portal_match=True)
    assert c.get("/api/m365/me").json()["linked"] is False                    # (alice@contoso and alice@fabrikam: no guessing)
    who["user"] = "bob"
    assert c.get("/api/m365/me").json()["upn"] == "bob@contoso.com"
    cfg = m365.config()
    cfg["portal"] = False
    m365._save_config(cfg)
    assert c.get("/api/m365/me").json() == {"enabled": False}
    assert c.get("/api/m365/me/list").status_code == 404


def test_portal_settings_validation(env):
    app = FastAPI()
    app.include_router(m365.router)
    app.dependency_overrides[m365.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    good = {"tenant": "contoso.onmicrosoft.com", "client_id": "1a2b3c4d-1111-2222-3333-444455556666", "share": "backups"}
    assert c.put("/api/m365/settings", json={**good, "portal_map": {"../x": "a@b.com"}}).status_code == 400
    assert c.put("/api/m365/settings", json={**good, "portal_map": {"alice": "not-an-address"}}).status_code == 400
    r = c.put("/api/m365/settings", json={**good, "portal": True, "portal_map": {" Alice ": "Alice@Contoso.com"}, "sites": ["Sales/"]})
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["portal_map"] == {"alice": "alice@contoso.com"} and cfg["sites"] == ["Sales"]


def test_upgrade_keeps_calendars_off_until_turned_on(env):
    c = {k: v for k, v in m365.config().items() if k not in ("calendars", "contacts")}
    m365._save_config(c)
    assert m365.config()["calendars"] is False and m365.config()["contacts"] is False     # (set up before phase 2)
    os.remove(m365.CFG)
    assert m365.config()["calendars"] is True                                            # (new set-ups: on)


def test_missing_permission_is_named(env):
    t, g, base, _ = env
    c = m365.config()
    c["calendars"] = True
    m365._save_config(c)
    real = t.route

    def deny(path, q):
        if "/calendars" in path:
            raise urllib.error.HTTPError(path, 403, "Forbidden", {}, io.BytesIO(b'{"error":{"code":"ErrorAccessDenied","message":"Access is denied."}}'))
        return real(path, q)
    t.route = deny
    st = m365.run_backup(g)
    assert st["state"] == "partial" and "add the application permission Calendars.Read" in st["error"]


def test_reused_address_gets_its_own_folder(env, monkeypatch):
    t, g, base, _ = env
    t.put_item("d-alice", "fi1", "secret.txt", "d-alice-root", content=b"old alice's file")
    m365.run_backup(g)
    assert (base / "alice@contoso.com/.cyn-owner").read_text() == "u-alice"
    # alice leaves; her address goes to someone new (another account id)
    t.users[0] = {"id": "u-new", "userPrincipalName": "alice@contoso.com", "displayName": "New Alice"}
    t.drive["u-new"] = "d-bob"
    m365.run_backup(g)
    db = m365._db()
    new_dir = db.execute("SELECT dir FROM users WHERE id='u-new'").fetchone()[0]
    assert new_dir != "alice@contoso.com" and new_dir.startswith("alice@contoso.com [")
    c, who, _ = None, None, None
    cfg = m365.config()
    cfg.update(portal=True, portal_map={"newalice": "alice@contoso.com"})
    m365._save_config(cfg)
    root, full = m365._own_dir("newalice")
    assert full.endswith(new_dir) and "secret.txt" not in os.listdir(full + "/OneDrive" if os.path.isdir(full + "/OneDrive") else full)


def test_a_mapped_address_is_not_also_matched_by_name(env):
    t, g, base, _ = env
    t.users.append({"id": "u-john", "userPrincipalName": "john@contoso.com", "displayName": "John Doe"})
    t.drive["u-john"] = "d-bob"
    m365.run_backup(g)
    cfg = m365.config()
    cfg.update(portal=True, portal_match=True, portal_map={"jdoe": "john@contoso.com"})
    m365._save_config(cfg)
    assert m365.owner_of("jdoe")["upn"] == "john@contoso.com"
    assert m365.owner_of("john") is None                      # (the NAS user 'john' is someone else)
