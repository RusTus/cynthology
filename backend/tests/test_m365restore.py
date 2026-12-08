"""Restoring into Microsoft 365: what is sent to Graph (a fake tenant that records it)."""
import base64
import json
import os

os.environ["CYN_DEV"] = "1"

from cairnstone import m365, m365restore  # noqa: E402
from test_m365 import FakeTenant, env  # noqa: E402,F401

EML = (b"From: Pat Example <pat@example.com>\r\nTo: Alice <alice@contoso.com>\r\nSubject: Q4 numbers\r\n"
       b"Date: Mon, 30 Nov 2026 10:15:00 +0000\r\nMessage-ID: <abc@example.com>\r\nMIME-Version: 1.0\r\n"
       b"Content-Type: multipart/mixed; boundary=b1\r\n\r\n--b1\r\nContent-Type: text/html\r\n\r\n<p>See attached</p>\r\n"
       b"--b1\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=report.pdf\r\n"
       b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.b64encode(b"%PDF-1.4 tiny") + b"\r\n--b1--\r\n")


def test_eml_becomes_a_received_message():
    msg, atts = m365restore.eml_to_message(EML)
    assert msg["subject"] == "Q4 numbers" and msg["from"]["emailAddress"]["address"] == "pat@example.com"
    assert msg["toRecipients"][0]["emailAddress"]["address"] == "alice@contoso.com"
    assert msg["body"]["contentType"] == "html" and "See attached" in msg["body"]["content"]
    props = {p["id"]: p["value"] for p in msg["singleValueExtendedProperties"]}
    assert props["Integer 0x0E07"] == "1" and props["SystemTime 0x0E06"] == "2026-11-30T10:15:00Z"   # (not a draft; its date)
    assert atts == [{"name": "report.pdf", "contentType": "application/pdf", "data": b"%PDF-1.4 tiny", "isInline": False, "contentId": None}]


class Writes(FakeTenant):
    """The fake tenant, also taking what a restore sends."""

    def __init__(self):
        super().__init__()
        self.sent = []

    def opener(self, req, timeout):
        if req.get_method() in ("POST", "PUT", "PATCH") and "login.microsoftonline.com" not in req.full_url:
            from test_m365 import Resp
            body = req.data or b""
            path = req.full_url.split("/v1.0", 1)[-1]
            self.sent.append((req.get_method(), path, body))
            return Resp(json.dumps({"id": f"new-{len(self.sent)}"}).encode())
        return super().opener(req, timeout)


def test_restoring_everything_of_a_person(env):
    t, g, base, _ = env
    t.add_mail("m1", "f-inbox", "Hello there")
    t.put_item("d-alice", "fo1", "Docs", "d-alice-root", folder=True)
    t.put_item("d-alice", "fi1", "a.txt", "fo1", content=b"alice's file")
    t.put_event("e1", "c-main", "Standup", attendees=[{"emailAddress": {"name": "Bob", "address": "bob@contoso.com"}}])
    t.put_contact("p1", "default", "Pat Example", emailAddresses=[{"address": "pat@example.com"}])
    m365.run_backup(g)
    w = Writes()
    wg = m365.Graph("contoso.onmicrosoft.com", "r", "s", opener=w.opener, sleep=lambda s: None)
    c = m365.config()
    c.update(restore_client_id="1a2b3c4d-1111-2222-3333-444455556667", restore_secret="r")
    m365._save_config(c)
    st = m365restore.run_restore({"user": "u-alice", "path": ""}, g=wg)["restore"]
    assert st["state"] == "ok", st
    assert st["mail"] == 1 and st["files"] == 1 and st["events"] == 1 and st["contacts"] == 1
    calls = [(m, p.split("?")[0]) for m, p, _ in w.sent]
    label = st["label"]
    assert ("POST", "/users/u-alice/mailFolders") in calls
    folder = json.loads(next(b for m, p, b in w.sent if p == "/users/u-alice/mailFolders"))
    assert folder["displayName"] == label and label.startswith("Restored from NAS ")
    put = next(p for m, p, b in w.sent if m == "PUT")
    assert put.startswith("/users/u-alice/drive/root:/Restored%20from%20NAS") and put.split("?")[0].endswith("/Docs/a.txt:/content")
    assert "conflictBehavior=rename" in put                       # (never overwrites)
    ev = json.loads(next(b for m, p, b in w.sent if p.endswith("/events")))
    assert "attendees" not in ev and "Attendees: Bob" in ev["body"]["content"] and ev["isReminderOn"] is False   # (nobody invited again)
    ct = json.loads(next(b for m, p, b in w.sent if p.endswith("/contacts")))
    assert ct["displayName"] == "Pat Example" and "id" not in ct


def test_self_service_restore_is_off_unless_allowed(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    t, g, base, _ = env
    m365.run_backup(g)
    c = m365.config()
    c.update(portal=True, portal_map={"alice": "alice@contoso.com"}, restore_client_id="1a2b3c4d-1111-2222-3333-444455556667", restore_secret="r")
    m365._save_config(c)
    app = FastAPI()
    app.include_router(m365.router)
    app.dependency_overrides[m365.current_user] = lambda: {"user": "alice", "admin": False}
    cl = TestClient(app)
    assert cl.post("/api/m365/me/restore", json={"path": "Mail"}).status_code == 403
    assert cl.get("/api/m365/me").json()["can_restore"] is False
    c["portal_restore"] = True
    m365._save_config(c)
    assert cl.get("/api/m365/me").json()["can_restore"] is True
    assert cl.post("/api/m365/me/restore", json={"path": "../bob@contoso.com"}).status_code == 400
    assert cl.post("/api/m365/me/restore", json={"path": "SharePoint"}).status_code == 400


def test_one_strange_message_doesnt_stop_the_restore(env):
    """A received mail with an unknown charset (anyone can send one) used to end the whole restore."""
    t, g, base, _ = env
    t.add_mail("m1", "f-inbox", "Hello there")
    m365.run_backup(g)
    inbox = next(p for p in base.rglob("Inbox") if p.is_dir())
    (inbox / "zz bogus.eml").write_bytes(b"Subject: x\r\nContent-Type: text/plain; charset=bogus-xx\r\n\r\nhi\r\n")
    w = Writes()
    wg = m365.Graph("contoso.onmicrosoft.com", "r", "s", opener=w.opener, sleep=lambda s: None)
    c = m365.config()
    c.update(restore_client_id="1a2b3c4d-1111-2222-3333-444455556667", restore_secret="r")
    m365._save_config(c)
    st = m365restore.run_restore({"user": "u-alice", "path": "Mail"}, g=wg)["restore"]
    assert st["state"] in ("ok", "partial") and st["mail"] >= 1, st          # (the rest still restored, it finished)
