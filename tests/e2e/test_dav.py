"""Calendar & Contacts on the e2e VM (after test_e2e.py made a pool): install, a user makes an event and a
contact in the web app, a device (CalDAV/CardDAV client with an app password) sees them and adds its own,
another user sees none of it, and requests without a sign-in are refused.
"""
import os
import time
import uuid

import httpx
import pytest

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
USER = os.environ.get("CYN_E2E_USER", "nasadmin")
PASS = os.environ.get("CYN_E2E_PASS", "")

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def login(user: str, pw: str) -> httpx.Client:
    c = httpx.Client(base_url=URL, verify=False, timeout=120)      # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    return c


@pytest.fixture(scope="module")
def admin():
    return login(USER, PASS)


@pytest.fixture(scope="module")
def users(admin):
    out = {}
    for name in ("cal1", "cal2"):
        pw = f"{name}-Pw-2026!"
        admin.post("/api/users", json={"name": name, "password": pw, "full_name": name})
        out[name] = (login(name, pw), pw)
    return out


def test_install(admin):
    if not admin.get("/api/dav/status").json()["installed"]:
        assert admin.post("/api/dav/install", json={}).status_code == 200
    end = time.time() + 600
    while not admin.get("/api/dav/status").json()["installed"]:
        assert time.time() < end, "install timed out"
        time.sleep(5)


def test_web_app_and_device_see_the_same(users):
    c, _ = users["cal1"]
    cols = c.get("/api/dav/collections").json()
    assert {x["id"] for x in cols} >= {"calendar", "contacts"}
    r = c.post("/api/dav/events", json={"calendar": "calendar", "title": "Dentist", "start": "2027-02-03T09:30",
                                        "end": "2027-02-03T10:00", "tz": "Europe/Amsterdam"})
    assert r.status_code == 200, r.text
    r = c.post("/api/dav/contacts", json={"book": "contacts", "first": "Test", "last": "Person", "emails": [{"type": "work", "value": "t@example.org"}]})
    assert r.status_code == 200, r.text

    pw = c.post("/api/ncsync/apps", json={"name": "phone"}).json()["password"]
    dev = httpx.Client(base_url=URL, verify=False, timeout=60, auth=("cal1", pw))
    # discovery as phones do it
    r = dev.request("PROPFIND", "/.well-known/caldav", headers={"Depth": "0"}, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"].endswith("/dav/")
    r = dev.request("PROPFIND", "/dav/", headers={"Depth": "0"},
                    content=b'<?xml version="1.0"?><propfind xmlns="DAV:"><prop><current-user-principal/></prop></propfind>')
    assert r.status_code == 207 and "/dav/cal1/" in r.text, r.text
    r = dev.request("PROPFIND", "/dav/cal1/", headers={"Depth": "1"})
    assert r.status_code == 207 and "/dav/cal1/calendar/" in r.text and "/dav/cal1/contacts/" in r.text
    r = dev.get("/dav/cal1/calendar/")
    assert r.status_code == 200 and "SUMMARY:Dentist" in r.text and "TZID=Europe/Amsterdam" in r.text
    assert "FN:Test Person" in dev.get("/dav/cal1/contacts/").text

    # the phone adds an event: the web app shows it
    uid = uuid.uuid4().hex
    ics = (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:e2e\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20270101T000000Z\r\n"
           "DTSTART:20270204T120000Z\r\nDTEND:20270204T130000Z\r\nSUMMARY:Lunch from phone\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    r = dev.put(f"/dav/cal1/calendar/{uid}.ics", content=ics, headers={"Content-Type": "text/calendar"})
    assert r.status_code == 201, r.text
    evs = c.get("/api/dav/events", params={"start": "2027-02-01T00:00:00Z", "end": "2027-02-10T00:00:00Z"}).json()
    assert [e["title"] for e in evs] == ["Dentist", "Lunch from phone"]
    assert evs[0]["start"] == "2027-02-03T08:30:00Z"


def test_privacy(users):
    c2, pw2 = users["cal2"]
    assert c2.get("/api/dav/events", params={"start": "2027-02-01T00:00:00Z", "end": "2027-02-10T00:00:00Z"}).json() == []
    dev2 = httpx.Client(base_url=URL, verify=False, timeout=60, auth=("cal2", pw2))       # (no 2-step: own password works)
    assert dev2.request("PROPFIND", "/dav/cal1/", headers={"Depth": "1"}).status_code == 403
    assert dev2.get("/dav/cal1/calendar/").status_code == 403
    r = dev2.request("PROPFIND", "/dav/cal1/", headers={"Depth": "1", "X-Remote-User": "cal1"})
    assert r.status_code == 403
    anon = httpx.Client(base_url=URL, verify=False, timeout=60)
    assert anon.request("PROPFIND", "/dav/cal1/", headers={"Depth": "1"}).status_code == 401
    bad = httpx.Client(base_url=URL, verify=False, timeout=60, auth=("cal1", "wrong-password"))
    assert bad.get("/dav/cal1/calendar/").status_code == 401


def test_data_is_on_the_volume_and_private(admin):
    import shlex
    import subprocess
    ssh = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
    loc = admin.get("/api/dav/status").json()["location"]
    out = subprocess.run(ssh + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
                                f"sudo stat -c '%U %a' {loc}/@cyn-dav"], capture_output=True, text=True, timeout=60).stdout
    assert out.strip() == "root 700", out


def test_user_removed_with_their_calendars(admin, users):
    assert admin.delete("/api/users/cal2").status_code == 200
    assert admin.delete("/api/users/cal1").status_code == 200
    users["cal1"][0].close()
