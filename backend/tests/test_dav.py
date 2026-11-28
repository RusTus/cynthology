"""Calendar & Contacts: the embedded Radicale server, the web apps' JSON API, the device endpoint."""
import base64
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

pytest.importorskip("radicale")
from cynthology import dav, ncsync  # noqa: E402

who = {"user": "Bob", "admin": False}


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(dav, "data_dir", lambda: str(tmp_path / "dav"))
    monkeypatch.setattr(dav, "_app", None)
    monkeypatch.setattr(dav, "allowed", lambda *a, **k: True)
    app = FastAPI()
    app.include_router(dav.router)
    app.mount("/dav", dav.dav_app)
    app.dependency_overrides[dav.APP_USER] = lambda: dict(who)
    who.update(user="Bob")
    return TestClient(app)


def test_default_collections(c):
    cols = c.get("/api/dav/collections").json()
    assert {(x["id"], x["kind"]) for x in cols} == {("calendar", "calendar"), ("contacts", "addressbook")}
    assert c.post("/api/dav/collections", json={"kind": "calendar", "name": "Work", "color": "#22c55e"}).status_code == 200
    names = {x["name"]: x for x in c.get("/api/dav/collections").json()}
    assert names["Work"]["color"] == "#22c55e"
    assert c.delete("/api/dav/collections/contacts").status_code == 400      # (the last address book stays)


def test_weekly_event_keeps_local_time_over_dst(c):
    c.get("/api/dav/collections")
    r = c.post("/api/dav/events", json={"calendar": "calendar", "title": "Choir, practice", "start": "2026-03-20T19:00",
                                        "end": "2026-03-20T21:00", "tz": "Europe/Berlin", "repeat": "weekly"})
    assert r.status_code == 200, r.text
    evs = c.get("/api/dav/events", params={"start": "2026-03-15T00:00:00Z", "end": "2026-04-05T00:00:00Z"}).json()
    assert [e["start"] for e in evs] == ["2026-03-20T18:00:00Z", "2026-03-27T18:00:00Z", "2026-04-03T17:00:00Z"]
    assert evs[0]["title"] == "Choir, practice" and evs[0]["repeat"] == "weekly" and evs[0]["tz"] == "Europe/Berlin"


def test_all_day_and_edit_keeps_alarms(c):
    c.get("/api/dav/collections")
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:phone-1\r\nDTSTAMP:20260101T000000Z\r\n"
           "DTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261227\r\nSUMMARY:Holidays\r\n"
           "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nDESCRIPTION:x\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    st, _, _ = dav.dav_call("Bob", "PUT", "/bob/calendar/phone-1.ics", ics.encode(), {"Content-Type": "text/calendar"})
    assert st == 201
    ev = c.get("/api/dav/events", params={"start": "2026-12-01", "end": "2027-01-01"}).json()[0]
    assert ev["allday"] and ev["start"] == "2026-12-24" and ev["end"] == "2026-12-27"
    r = c.post("/api/dav/events", json={"calendar": "calendar", "href": ev["href"], "title": "Family", "allday": True,
                                        "start": "2026-12-24", "end": "2026-12-26"})
    assert r.status_code == 200, r.text
    _, _, data = dav.dav_call("Bob", "GET", "/bob/calendar/phone-1.ics")
    assert b"UID:phone-1" in data and b"BEGIN:VALARM" in data and b"SUMMARY:Family" in data
    assert c.delete("/api/dav/events", params={"calendar": "calendar", "href": "phone-1.ics"}).status_code == 200
    assert c.get("/api/dav/events", params={"start": "2026-12-01", "end": "2027-01-01"}).json() == []


def test_contacts(c):
    c.get("/api/dav/collections")
    r = c.post("/api/dav/contacts", json={"book": "contacts", "first": "Ada", "last": "Example", "org": "Engines Ltd",
                                          "emails": [{"type": "work", "value": "ada@example.org"}],
                                          "phones": [{"type": "cell", "value": "+1 555 0100"}],
                                          "addresses": [{"type": "home", "value": "1 Main St\nSpringfield"}], "birthday": "1815-12-10"})
    assert r.status_code == 200, r.text
    x = c.get("/api/dav/contacts").json()[0]
    assert x["name"] == "Ada Example" and x["org"] == "Engines Ltd" and x["emails"][0]["value"] == "ada@example.org"
    assert x["phones"][0]["type"] == "cell" and x["birthday"] == "1815-12-10" and "Springfield" in x["addresses"][0]["value"]
    r = c.post("/api/dav/contacts", json={**{k: x[k] for k in ("first", "org", "emails", "phones", "addresses", "birthday")},
                                          "book": "contacts", "href": x["href"], "last": "Lovelace"})
    assert r.status_code == 200
    assert c.get("/api/dav/contacts").json()[0]["name"] == "Ada Lovelace"


def test_import_and_export(c):
    c.get("/api/dav/collections")
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n"
           "BEGIN:VEVENT\r\nUID:a\r\nDTSTAMP:20260101T000000Z\r\nDTSTART:20260105T090000Z\r\nDTEND:20260105T100000Z\r\nSUMMARY:One\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nUID:b\r\nDTSTAMP:20260101T000000Z\r\nDTSTART:20260106T090000Z\r\nDTEND:20260106T100000Z\r\nSUMMARY:Two\r\nEND:VEVENT\r\n"
           "END:VCALENDAR\r\n")
    r = c.post("/api/dav/import/calendar", content=ics.encode())
    assert r.json() == {"added": 2, "failed": 0}
    assert [e["title"] for e in c.get("/api/dav/events", params={"start": "2026-01-01", "end": "2026-02-01"}).json()] == ["One", "Two"]
    out = c.get("/api/dav/export/calendar")
    assert out.status_code == 200 and out.text.count("BEGIN:VEVENT") == 2
    vcf = "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Grace\r\nN:;Grace;;;\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alan\r\nN:;Alan;;;\r\nEND:VCARD\r\n"
    assert c.post("/api/dav/import/contacts", content=vcf.encode()).json() == {"added": 2, "failed": 0}
    assert [x["name"] for x in c.get("/api/dav/contacts").json()] == ["Alan", "Grace"]


def test_users_only_see_their_own(c):
    c.get("/api/dav/collections")
    c.post("/api/dav/events", json={"calendar": "calendar", "title": "Bob's", "start": "2026-05-01T10:00", "end": "2026-05-01T11:00", "tz": "UTC"})
    st, _, _ = dav.dav_call("eve", "PROPFIND", "/bob/calendar/", b"", {"Depth": "1"})
    assert st == 403
    # a header can't change who it is
    st, _, _ = dav.dav_call("eve", "PROPFIND", "/bob/calendar/", b"", {"Depth": "1", "X-Remote-User": "bob", "Authorization": "Basic Ym9iOng="})
    assert st == 403
    with pytest.raises(Exception):
        c.delete("/api/dav/events", params={"calendar": "../bob", "href": "x.ics"}).raise_for_status()
    with pytest.raises(Exception):
        c.delete("/api/dav/events", params={"calendar": "calendar", "href": "../../x.ics"}).raise_for_status()


def test_device_endpoint_needs_sign_in(c, monkeypatch):
    r = c.request("PROPFIND", "/dav/", headers={"Depth": "0"})
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    monkeypatch.setattr(ncsync, "authenticate", lambda req: {"user": "Bob", "admin": False}
                        if req.headers.get("authorization") == "Basic " + base64.b64encode(b"bob:app-pw").decode() else None)
    auth = {"Authorization": "Basic " + base64.b64encode(b"bob:app-pw").decode()}
    r = c.request("PROPFIND", "/dav/", headers={**auth, "Depth": "0"})
    assert r.status_code == 207 and "/dav/bob/" in r.text
    c.get("/api/dav/collections")
    r = c.request("PROPFIND", "/dav/bob/", headers={**auth, "Depth": "1"})
    assert r.status_code == 207 and "/dav/bob/calendar/" in r.text and "/dav/bob/contacts/" in r.text
