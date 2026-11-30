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
        for d in ("d-alice", "d-bob"):
            self.items[d] = {f"{d}-root": {"name": "root", "parent": None, "folder": True, "root": True}}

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
                       "mail": True, "onedrive": True, "keep_deleted": True, "exclude": []})
    t = FakeTenant()
    sleeps = []
    g = m365.Graph("contoso.onmicrosoft.com", "x", "s3cret", opener=t.opener, sleep=sleeps.append)
    base = share / "Microsoft 365"
    return t, g, base, sleeps


def _tree(base):
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file())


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
