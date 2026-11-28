"""Calendar & Contacts: CalDAV and CardDAV for phones, Thunderbird, macOS/iOS, Outlook (with a CalDAV add-in),
plus the Calendar and Contacts apps of the web interface.

The server is Radicale (Debian's python3-radicale), run inside this web server as a WSGI application - no
port of its own. Every request is signed in here first (app password, or the account password when the
account has no second factor - the same rules as the Nextcloud apps, ncsync.authenticate), Application
Privileges ("Calendar & Contacts") apply, and Radicale then only sees the user name (auth "remote_user")
and lets everyone use only their own collections (rights "owner_only").

Addresses for devices:   https://<nas>:5001/dav/<user>/          (also found via /.well-known/caldav|carddav)
Data: <volume>/@cyn-dav (root only), on the volume chosen when installing.

The web apps use the same server through dav_call() (with the signed-in user), and these JSON endpoints
turn iCalendar/vCard into simple fields and back (vobject, which Radicale itself uses).
"""
import datetime as dt
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route

from .auth import current_user, require_admin
from .privileges import allowed, require_app
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/dav", tags=["dav"])
APP_USER = require_app("dav")
CONF = os.path.join(STATE_DIR, "dav.json")
INSTALL_UNIT = "cynthology-dav-install"
FOLDER = "@cyn-dav"
MAX_BODY = 20 << 20
_lock = threading.Lock()
_app = None
_app_path = None
DAV_NS, CAL_NS, CARD_NS, ICAL_NS = "DAV:", "urn:ietf:params:xml:ns:caldav", "urn:ietf:params:xml:ns:carddav", "http://apple.com/ns/ical/"
COLORS = ["#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#14b8a6", "#ec4899", "#64748b"]


def config() -> dict:
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(c: dict) -> None:
    with open(CONF + ".new", "w") as f:
        json.dump(c, f)
    os.replace(CONF + ".new", CONF)


def installed() -> bool:
    if DEV:
        return True
    try:
        import radicale  # noqa: F401
    except ImportError:
        return False
    return bool(config().get("location"))


def data_dir() -> str:
    if DEV:
        return os.path.join(STATE_DIR, "dav")
    loc = config().get("location") or ""
    if not loc or not os.path.ismount(loc):
        raise HTTPException(503, f"the volume of Calendar & Contacts ({loc or '?'}) isn't available")
    return os.path.join(loc, FOLDER)


def _radicale():
    """The Radicale WSGI application (built once; again when the data folder changes)."""
    global _app, _app_path
    path = data_dir()
    with _lock:
        if _app is None or _app_path != path:
            if not os.path.isdir(path):
                os.makedirs(path, mode=0o700, exist_ok=True)
            os.chmod(path, 0o700)
            import radicale
            import radicale.config as rc
            conf = rc.load([])
            conf.update({"auth": {"type": "remote_user"}, "rights": {"type": "owner_only"},
                         "storage": {"filesystem_folder": os.path.join(path, "collections")},
                         "server": {"max_content_length": str(MAX_BODY)},
                         "web": {"type": "none"}, "logging": {"level": "warning", "mask_passwords": "True"}},
                        "cynthology", privileged=True)
            _app, _app_path = radicale.Application(conf), path
        return _app


def dav_call(user: str, method: str, path: str, body: bytes = b"", headers: dict | None = None,
             host: str = "localhost", scheme: str = "https", query: str = "") -> tuple[int, dict, bytes]:
    """One request to Radicale as `user` (already signed in). path is below /dav (e.g. /bob/calendar/)."""
    env = {"REQUEST_METHOD": method, "SCRIPT_NAME": "/dav", "PATH_INFO": path, "QUERY_STRING": query,
           "SERVER_NAME": host.split(":")[0], "SERVER_PORT": "443", "SERVER_PROTOCOL": "HTTP/1.1",
           "wsgi.url_scheme": scheme, "wsgi.input": io.BytesIO(body), "wsgi.errors": sys.stderr,
           "wsgi.version": (1, 0), "wsgi.multithread": True, "wsgi.multiprocess": False, "wsgi.run_once": False,
           "CONTENT_LENGTH": str(len(body)), "REMOTE_USER": user.lower(), "REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": host}
    for k, v in (headers or {}).items():
        k = k.lower()
        if k in ("authorization", "host", "content-length", "x-remote-user", "x-script-name", "remote-user"):
            continue           # (who it is and where it's mounted are decided here, never by the client)
        if k == "content-type":
            env["CONTENT_TYPE"] = v
        else:
            env["HTTP_" + k.upper().replace("-", "_")] = v
    st = {}

    def start_response(status, hdrs, exc_info=None):
        st["status"], st["headers"] = status, hdrs
    out = b"".join(_radicale()(env, start_response))
    return int(st["status"].split()[0]), {k.lower(): v for k, v in st["headers"]}, out


# ---------- the CalDAV/CardDAV endpoint for devices (mounted at /dav by main.py) ----------

def _deny() -> Response:
    return Response("Sign in with your NAS user name and an app password (Personal > Security > App passwords).",
                    status_code=401, headers={"WWW-Authenticate": 'Basic realm="Cynthology Calendar & Contacts", charset="UTF-8"'})


async def _endpoint(request: Request) -> Response:
    from . import ncsync
    if not installed():
        return Response("Calendar & Contacts isn't installed on this NAS.", status_code=404)
    user = await run_in_threadpool(ncsync.authenticate, request)
    if not user:
        return _deny()
    ip = request.client.host if request.client else None
    if not allowed("dav", user["user"], ip, user.get("admin")):
        return Response("You don't have permission to use Calendar & Contacts.", status_code=403)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return Response("too large", status_code=413)
    path = request.scope.get("path", "/")
    root = request.scope.get("root_path", "")
    if root and path.startswith(root):
        path = path[len(root):]
    try:
        status, headers, out = await run_in_threadpool(
            dav_call, user["user"], request.method, urllib.parse.unquote(path) or "/", body, dict(request.headers),
            request.headers.get("host", "localhost"), request.url.scheme, request.url.query)
    except HTTPException as e:
        return Response(e.detail, status_code=e.status_code)
    headers.pop("content-length", None)
    return Response(out, status_code=status, headers=headers)


dav_app = Starlette(routes=[Route("/{rest:path}", _endpoint, methods=[
    "GET", "HEAD", "OPTIONS", "PUT", "DELETE", "POST", "PROPFIND", "PROPPATCH", "REPORT", "MKCOL", "MKCALENDAR", "MOVE", "COPY", "LOCK", "UNLOCK"])])


def well_known(request: Request):
    return RedirectResponse("/dav/", status_code=301)


def remove_user(name: str) -> None:
    """A deleted account's calendars and address books go with it."""
    if DEV or not installed():
        return
    try:
        d = os.path.join(data_dir(), "collections", "collection-root", name.lower())
    except HTTPException:
        return
    if os.path.isdir(d) and not os.path.islink(d):
        shutil.rmtree(d, ignore_errors=True)


# ---------- install / status ----------

def _active(unit: str) -> bool:
    return not DEV and subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


@router.get("/status")
def status(request: Request, user=Depends(APP_USER)):
    inst = _active(INSTALL_UNIT)
    host = request.headers.get("host", "nas")
    # (as reached now when that's HTTPS - e.g. through a forwarded port; else the NAS's HTTPS port)
    base = f"https://{host}" if request.url.scheme == "https" else f"https://{host.rsplit(':', 1)[0] if ':' in host and not host.endswith(']') else host}:5001"
    return {"installed": installed() and not inst, "installing": inst, "admin": user["admin"],
            "location": config().get("location"), "user": user["user"].lower(),
            "url": f"{base}/dav/{user['user'].lower()}/", "server": base}


class Install(BaseModel):
    location: str = ""


@router.post("/install")
def install(body: Install, _=Depends(require_admin)):
    from .storage import load_pools
    mounts = [p["mount"] for p in load_pools() if DEV or os.path.ismount(p["mount"])]
    loc = body.location or (mounts[0] if mounts else "")
    if loc not in mounts:
        raise HTTPException(400, "choose a volume (create a storage pool first)")
    c = config()
    c["location"] = loc
    _save(c)
    if not installed():
        script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q || true; "
                  "apt-get install -y -q --no-install-recommends python3-radicale")
        run(["systemd-run", f"--unit={INSTALL_UNIT}", "--collect", "sh", "-c", script])
    return {"ok": True}


# ---------- collections ----------

def _ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _propfind(user: str, path: str, depth: str, props: str) -> list[ET.Element]:
    body = (f'<?xml version="1.0"?><D:propfind xmlns:D="DAV:" xmlns:C="{CAL_NS}" xmlns:CR="{CARD_NS}" '
            f'xmlns:A="{ICAL_NS}"><D:prop>{props}</D:prop></D:propfind>').encode()
    st, _, out = dav_call(user, "PROPFIND", path, body, {"Depth": depth, "Content-Type": "application/xml"})
    if st == 404:
        return []
    if st != 207:
        raise HTTPException(502, f"calendar server: {st}")
    return ET.fromstring(out).findall(f"{{{DAV_NS}}}response")


def _ok_props(resp: ET.Element) -> dict:
    out = {}
    for ps in resp.findall(f"{{{DAV_NS}}}propstat"):
        if "200" in (ps.findtext(f"{{{DAV_NS}}}status") or ""):
            for p in ps.find(f"{{{DAV_NS}}}prop"):
                out[_ns(p.tag)] = p
    return out


def _mkcol(user: str, path: str, kind: str, name: str, color: str = "") -> None:
    rt = f"<D:collection/><C:calendar/>" if kind == "calendar" else "<D:collection/><CR:addressbook/>"
    extra = ""
    if kind == "calendar":
        extra = (f"<C:supported-calendar-component-set><C:comp name=\"VEVENT\"/></C:supported-calendar-component-set>"
                 + (f"<A:calendar-color>{escape(color)}</A:calendar-color>" if color else ""))
    body = (f'<?xml version="1.0"?><D:mkcol xmlns:D="DAV:" xmlns:C="{CAL_NS}" xmlns:CR="{CARD_NS}" xmlns:A="{ICAL_NS}">'
            f"<D:set><D:prop><D:resourcetype>{rt}</D:resourcetype><D:displayname>{escape(name)}</D:displayname>{extra}"
            f"</D:prop></D:set></D:mkcol>").encode()
    st, _, out = dav_call(user, "MKCOL", path, body, {"Content-Type": "application/xml"})
    if st not in (201, 405):
        raise HTTPException(502, f"couldn't create {name}: {st} {out[:200]!r}")


def collections(user: str) -> list[dict]:
    """The user's calendars and address books (a first 'Calendar' and 'Contacts' are made on first use)."""
    home = f"/{user.lower()}/"
    props = ("<D:resourcetype/><D:displayname/><A:calendar-color/><C:supported-calendar-component-set/>"
             "<D:getctag xmlns:D=\"http://calendarserver.org/ns/\"/>")
    resps = _propfind(user, home, "1", props)
    if not resps:                                    # (no home yet: Radicale makes it on the first request)
        dav_call(user, "PROPFIND", "/", b"", {"Depth": "0"})
    out = []
    for r in resps:
        href = urllib.parse.unquote(r.findtext(f"{{{DAV_NS}}}href") or "")
        p = _ok_props(r)
        rt = p.get("resourcetype")
        kinds = {_ns(c.tag) for c in rt} if rt is not None else set()
        kind = "calendar" if "calendar" in kinds else "addressbook" if "addressbook" in kinds else None
        if not kind:
            continue
        cid = href.rstrip("/").rsplit("/", 1)[-1]
        name = (p["displayname"].text if "displayname" in p else "") or cid
        color = ((p["calendar-color"].text or "") if "calendar-color" in p else "")[:7]
        out.append({"id": cid, "kind": kind, "name": name, "color": color or (COLORS[0] if kind == "calendar" else "")})
    if not any(c["kind"] == "calendar" for c in out):
        _mkcol(user, home + "calendar/", "calendar", "Calendar", COLORS[0])
        out.append({"id": "calendar", "kind": "calendar", "name": "Calendar", "color": COLORS[0]})
    if not any(c["kind"] == "addressbook" for c in out):
        _mkcol(user, home + "contacts/", "addressbook", "Contacts")
        out.append({"id": "contacts", "kind": "addressbook", "name": "Contacts", "color": ""})
    return sorted(out, key=lambda c: (c["kind"], c["name"].lower()))


def _need(user: dict) -> str:
    if not installed():
        raise HTTPException(400, "Calendar & Contacts isn't installed (Package Center)")
    return user["user"].lower()


ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _cid(cid: str) -> str:
    if not ID_RE.fullmatch(cid) or cid.startswith(".Radicale"):
        raise HTTPException(400, "bad collection")
    return cid


@router.get("/collections")
def list_collections(user=Depends(APP_USER)):
    return collections(_need(user))


class NewCollection(BaseModel):
    kind: str = Field("calendar", pattern="^(calendar|addressbook)$")
    name: str = Field(..., min_length=1, max_length=100)
    color: str = Field("", pattern="^(#[0-9a-fA-F]{6})?$")


@router.post("/collections")
def new_collection(body: NewCollection, user=Depends(APP_USER)):
    u = _need(user)
    cid = secrets.token_hex(6)
    _mkcol(u, f"/{u}/{cid}/", body.kind, body.name.strip(), body.color or COLORS[len(collections(u)) % len(COLORS)])
    return {"id": cid}


@router.put("/collections/{cid}")
def edit_collection(cid: str, body: NewCollection, user=Depends(APP_USER)):
    u = _need(user)
    color = f"<A:calendar-color>{escape(body.color)}</A:calendar-color>" if body.color else ""
    x = (f'<?xml version="1.0"?><D:propertyupdate xmlns:D="DAV:" xmlns:A="{ICAL_NS}"><D:set><D:prop>'
         f"<D:displayname>{escape(body.name.strip())}</D:displayname>{color}</D:prop></D:set></D:propertyupdate>").encode()
    st, _, _ = dav_call(u, "PROPPATCH", f"/{u}/{_cid(cid)}/", x, {"Content-Type": "application/xml"})
    if st != 207:
        raise HTTPException(400, f"couldn't rename ({st})")
    return {"ok": True}


@router.delete("/collections/{cid}")
def delete_collection(cid: str, user=Depends(APP_USER)):
    u = _need(user)
    cols = collections(u)
    col = next((c for c in cols if c["id"] == cid), None)
    if not col:
        raise HTTPException(404, "no such calendar or address book")
    if sum(c["kind"] == col["kind"] for c in cols) <= 1:
        raise HTTPException(400, "keep at least one calendar and one address book")
    st, _, _ = dav_call(u, "DELETE", f"/{u}/{_cid(cid)}/")
    if st not in (200, 204):
        raise HTTPException(400, f"couldn't delete ({st})")
    return {"ok": True}


# ---------- events ----------

def _parse_dt(v):
    """vobject value -> (iso string, all_day)."""
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            return v.strftime("%Y-%m-%dT%H:%M:%S"), False          # (floating: shown as is)
        return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), False
    return v.isoformat(), True


def _event_out(cid: str, name: str, ev, start, end, recurring: bool) -> dict:
    s, allday = _parse_dt(start)
    e, _ = _parse_dt(end) if end is not None else (s, allday)
    g = (lambda k: str(getattr(ev, k).value) if hasattr(ev, k) else "")
    rr = g("rrule")
    freq = re.search(r"FREQ=(\w+)", rr)
    return {"calendar": cid, "href": name, "uid": g("uid"), "title": g("summary"), "location": g("location"),
            "notes": g("description"), "start": s, "end": e, "allday": allday, "recurring": recurring,
            "repeat": (freq.group(1).lower() if freq else ""), "tz": _tzid(ev)}


def _tzid(ev) -> str:
    try:
        p = ev.dtstart.params.get("TZID", [""])[0]
        z = getattr(ev.dtstart.value, "tzinfo", None)
        return p or str(getattr(z, "tzid", "") or getattr(z, "_tzid", "") or getattr(z, "zone", "") or "")
    except AttributeError:
        return ""


def _expand(cid: str, name: str, ev, a: dt.datetime, b: dt.datetime) -> list[dict]:
    from dateutil import tz
    start = ev.dtstart.value
    end = ev.dtend.value if hasattr(ev, "dtend") else None
    if end is None and hasattr(ev, "duration"):
        end = start + ev.duration.value
    if end is None:
        end = start + (dt.timedelta(days=1) if not isinstance(start, dt.datetime) else dt.timedelta(0))
    length = end - start
    if not hasattr(ev, "rrule") and not hasattr(ev, "rdate"):
        ss = start if isinstance(start, dt.datetime) else dt.datetime.combine(start, dt.time())
        ee = end if isinstance(end, dt.datetime) else dt.datetime.combine(end, dt.time())
        ss = ss if ss.tzinfo else ss.replace(tzinfo=tz.UTC)
        ee = ee if ee.tzinfo else ee.replace(tzinfo=tz.UTC)
        return [_event_out(cid, name, ev, start, end, False)] if ss < b and ee > a else []
    out = []
    try:
        rs = ev.getrruleset(addRDate=True)
    except Exception:
        return [_event_out(cid, name, ev, start, end, True)]
    allday = not isinstance(start, dt.datetime)
    naive = allday or start.tzinfo is None
    lo, hi = (a.replace(tzinfo=None), b.replace(tzinfo=None)) if naive else (a, b)
    for occ in rs.between(lo - length - dt.timedelta(days=1), hi, inc=True)[:500]:
        o = occ.date() if allday else occ
        oe = o + length
        cmp_s = occ if not naive else occ
        if (cmp_s + length) > lo and cmp_s < hi:
            out.append(_event_out(cid, name, ev, o, oe, True))
    return out


def _split_ics(text: str):
    import vobject
    for cal in vobject.readComponents(text, ignoreUnreadable=True):
        for ev in getattr(cal, "vevent_list", []):
            yield ev


@router.get("/events")
def events(start: str, end: str, calendars: str = "", user=Depends(APP_USER)):
    """Events between start and end (ISO dates/times), recurring ones expanded."""
    u = _need(user)
    try:
        a = dt.datetime.fromisoformat(start.replace("Z", "+00:00"))
        b = dt.datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "bad range")
    a = a if a.tzinfo else a.replace(tzinfo=dt.timezone.utc)
    b = b if b.tzinfo else b.replace(tzinfo=dt.timezone.utc)
    if (b - a).days > 400:
        raise HTTPException(400, "range too long")
    from dateutil import tz
    a, b = a.astimezone(tz.UTC), b.astimezone(tz.UTC)
    cols = [c for c in collections(u) if c["kind"] == "calendar"]
    want = set(filter(None, calendars.split(","))) or {c["id"] for c in cols}
    out = []
    for c in cols:
        if c["id"] not in want:
            continue
        for name in _hrefs(u, c["id"]):
            st, _, data = dav_call(u, "GET", f"/{u}/{c['id']}/{name}")
            if st != 200:
                continue
            try:
                evs = list(_split_ics(data.decode("utf-8", "replace")))
            except Exception:
                continue
            masters = [e for e in evs if not hasattr(e, "recurrence_id")]
            for ev in masters:
                try:
                    out += _expand(c["id"], name, ev, a, b)
                except Exception:
                    continue
    out.sort(key=lambda e: e["start"])
    return out


def _hrefs(u: str, cid: str) -> list[str]:
    resps = _propfind(u, f"/{u}/{_cid(cid)}/", "1", "<D:getetag/>")
    names = []
    for r in resps:
        h = urllib.parse.unquote(r.findtext(f"{{{DAV_NS}}}href") or "")
        if not h.endswith("/"):
            names.append(h.rsplit("/", 1)[-1])
    return names


NAME_RE = re.compile(r"[A-Za-z0-9@._-]{1,200}\.(ics|vcf)")


def _item_path(u: str, cid: str, name: str, ext: str) -> str:
    if not NAME_RE.fullmatch(name) or not name.endswith("." + ext):
        raise HTTPException(400, "bad item")
    return f"/{u}/{_cid(cid)}/{name}"


class Event(BaseModel):
    calendar: str
    href: str = ""                   # existing item (edit) - empty: new
    title: str = Field("", max_length=500)
    location: str = Field("", max_length=500)
    notes: str = Field("", max_length=20000)
    allday: bool = False
    start: str                       # all day: YYYY-MM-DD; else local YYYY-MM-DDTHH:MM in tz
    end: str                         # all day: the last day (inclusive)
    tz: str = Field("UTC", max_length=64)
    repeat: str = Field("", pattern="^(|daily|weekly|monthly|yearly)$")


def _build_event(body: Event, uid: str, old=None) -> str:
    import vobject
    from dateutil import tz
    cal = vobject.iCalendar()
    cal.add("prodid").value = "-//Cynthology//Calendar//EN"
    ev = cal.add("vevent")
    ev.add("uid").value = uid
    ev.add("dtstamp").value = dt.datetime.now(tz.UTC)
    ev.add("summary").value = body.title.strip() or "New event"
    try:
        if body.allday:
            s, e = dt.date.fromisoformat(body.start[:10]), dt.date.fromisoformat(body.end[:10])
            e = max(e, s) + dt.timedelta(days=1)
        else:
            zone = tz.gettz(body.tz) if body.tz and body.tz != "UTC" else tz.UTC
            if zone is None:
                raise ValueError("unknown time zone")
            if zone is not tz.UTC:
                zone.tzid = body.tz                   # (written as TZID=Europe/Berlin with its VTIMEZONE)
            s = dt.datetime.fromisoformat(body.start[:16]).replace(tzinfo=zone)
            e = dt.datetime.fromisoformat(body.end[:16]).replace(tzinfo=zone)
            if e < s:
                e = s
    except ValueError as x:
        raise HTTPException(400, f"bad date: {x}")
    ev.add("dtstart").value = s
    ev.add("dtend").value = e
    if body.location.strip():
        ev.add("location").value = body.location.strip()
    if body.notes.strip():
        ev.add("description").value = body.notes.strip()
    if body.repeat:
        keep = str(old.rrule.value) if old is not None and hasattr(old, "rrule") else ""
        if keep and re.search(r"FREQ=" + body.repeat.upper() + r"(;|$)", keep):
            ev.add("rrule").value = keep          # (unchanged frequency: keep what a phone set, e.g. an end date)
        else:
            ev.add("rrule").value = f"FREQ={body.repeat.upper()}"
    if old is not None:                            # keep what the web app doesn't edit (alarms, attendees, ...)
        for child in old.getChildren():
            n = child.name.lower()
            if n in ("valarm", "attendee", "organizer", "categories", "url", "status", "class", "transp", "exdate"):
                ev.add(child)
        if hasattr(old, "sequence"):
            try:
                ev.add("sequence").value = str(int(old.sequence.value) + 1)
            except ValueError:
                pass
    return cal.serialize()


@router.post("/events")
def save_event(body: Event, user=Depends(APP_USER)):
    u = _need(user)
    old, uid, headers = None, secrets.token_hex(16) + "@cynthology", {"Content-Type": "text/calendar; charset=utf-8"}
    if body.href:
        path = _item_path(u, body.calendar, body.href, "ics")
        st, h, data = dav_call(u, "GET", path)
        if st != 200:
            raise HTTPException(404, "that event no longer exists")
        evs = list(_split_ics(data.decode("utf-8", "replace")))
        if any(hasattr(e, "recurrence_id") for e in evs):
            raise HTTPException(400, "this repeating event has changed single dates (made on a phone or in another app) - edit it there")
        old = next((e for e in evs if not hasattr(e, "recurrence_id")), None)
        uid = str(old.uid.value) if old is not None and hasattr(old, "uid") else uid
        if h.get("etag"):
            headers["If-Match"] = h["etag"]
    else:
        path = _item_path(u, body.calendar, secrets.token_hex(12) + ".ics", "ics")
        headers["If-None-Match"] = "*"
    st, _, out = dav_call(u, "PUT", path, _build_event(body, uid, old).encode(), headers)
    if st == 412:
        raise HTTPException(409, "the event was changed elsewhere meanwhile - reopen it")
    if st not in (200, 201, 204):
        raise HTTPException(400, f"couldn't save ({st}): {out[:200].decode('utf-8', 'replace')}")
    return {"href": path.rsplit("/", 1)[-1]}


class Move(BaseModel):
    calendar: str
    href: str
    to: str


@router.post("/events/move")
def move_event(body: Move, user=Depends(APP_USER)):
    u = _need(user)
    src = _item_path(u, body.calendar, body.href, "ics")
    st, _, data = dav_call(u, "GET", src)
    if st != 200:
        raise HTTPException(404, "that event no longer exists")
    dst = _item_path(u, body.to, body.href, "ics")
    st, _, _ = dav_call(u, "PUT", dst, data, {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
    if st not in (200, 201, 204):
        raise HTTPException(400, f"couldn't move ({st})")
    dav_call(u, "DELETE", src)
    return {"ok": True}


@router.delete("/events")
def delete_event(calendar: str, href: str, user=Depends(APP_USER)):
    u = _need(user)
    st, _, _ = dav_call(u, "DELETE", _item_path(u, calendar, href, "ics"))
    if st not in (200, 204, 404):
        raise HTTPException(400, f"couldn't delete ({st})")
    return {"ok": True}


# ---------- contacts ----------

def _contact_out(book: str, name: str, card) -> dict:
    def vals(k):
        return [{"type": ",".join(x.params.get("TYPE", [])).lower(), "value": str(x.value)} for x in getattr(card, k + "_list", [])]
    n = getattr(card, "n", None)
    adr = []
    for a in getattr(card, "adr_list", []):
        v = a.value
        adr.append({"type": ",".join(a.params.get("TYPE", [])).lower(),
                    "value": "\n".join(x for x in [v.street, " ".join(filter(None, [v.code, v.city])), v.region, v.country] if x)})
    org = getattr(card, "org", None)
    return {"book": book, "href": name, "uid": str(card.uid.value) if hasattr(card, "uid") else "",
            "name": str(card.fn.value) if hasattr(card, "fn") else "",
            "first": (n.value.given if n is not None else "") or "", "last": (n.value.family if n is not None else "") or "",
            "org": (org.value[0] if org is not None and isinstance(org.value, list) and org.value else str(org.value) if org is not None else ""),
            "title": str(card.title.value) if hasattr(card, "title") else "",
            "emails": vals("email"), "phones": vals("tel"), "addresses": adr,
            "birthday": str(card.bday.value)[:10] if hasattr(card, "bday") else "",
            "notes": str(card.note.value) if hasattr(card, "note") else ""}


@router.get("/contacts")
def contacts(books: str = "", user=Depends(APP_USER)):
    import vobject
    u = _need(user)
    cols = [c for c in collections(u) if c["kind"] == "addressbook"]
    want = set(filter(None, books.split(","))) or {c["id"] for c in cols}
    out = []
    for c in cols:
        if c["id"] not in want:
            continue
        for name in _hrefs(u, c["id"]):
            st, _, data = dav_call(u, "GET", f"/{u}/{c['id']}/{name}")
            if st != 200:
                continue
            try:
                for card in vobject.readComponents(data.decode("utf-8", "replace"), ignoreUnreadable=True):
                    out.append(_contact_out(c["id"], name, card))
            except Exception:
                continue
    out.sort(key=lambda x: (x["name"] or x["org"] or "~").lower())
    return out


class Labeled(BaseModel):
    type: str = Field("", max_length=40)
    value: str = Field("", max_length=1000)


class Contact(BaseModel):
    book: str
    href: str = ""
    first: str = Field("", max_length=200)
    last: str = Field("", max_length=200)
    org: str = Field("", max_length=200)
    title: str = Field("", max_length=200)
    emails: list[Labeled] = Field(default_factory=list, max_length=20)
    phones: list[Labeled] = Field(default_factory=list, max_length=20)
    addresses: list[Labeled] = Field(default_factory=list, max_length=10)
    birthday: str = Field("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    notes: str = Field("", max_length=20000)


TYPE_RE = re.compile(r"[a-z,-]{0,40}")


def _build_card(body: Contact, uid: str, old=None) -> str:
    import vobject
    card = vobject.vCard()
    card.add("version").value = "3.0"
    card.add("prodid").value = "-//Cynthology//Contacts//EN"
    card.add("uid").value = uid
    fn = " ".join(filter(None, [body.first.strip(), body.last.strip()])) or body.org.strip() or "No name"
    card.add("fn").value = fn
    card.add("n").value = vobject.vcard.Name(family=body.last.strip(), given=body.first.strip())
    if body.org.strip():
        card.add("org").value = [body.org.strip()]
    if body.title.strip():
        card.add("title").value = body.title.strip()

    def typed(key, items):
        for it in items:
            if it.value.strip():
                x = card.add(key)
                x.value = it.value.strip()
                t = it.type.lower() if TYPE_RE.fullmatch(it.type.lower()) else ""
                if t:
                    x.type_param = t.upper()
    typed("email", body.emails)
    typed("tel", body.phones)
    for a in body.addresses:
        if a.value.strip():
            lines = [ln.strip() for ln in a.value.strip().splitlines() if ln.strip()]
            x = card.add("adr")
            x.value = vobject.vcard.Address(street=lines[0] if lines else "", city=" ".join(lines[1:2]),
                                            country=lines[-1] if len(lines) > 2 else "", region=" ".join(lines[2:-1]) if len(lines) > 3 else "")
            t = a.type.lower() if TYPE_RE.fullmatch(a.type.lower()) else ""
            if t:
                x.type_param = t.upper()
    if body.birthday:
        card.add("bday").value = body.birthday
    if body.notes.strip():
        card.add("note").value = body.notes.strip()
    if old is not None:                         # keep what the web app doesn't edit (photo, websites, ...)
        for child in old.getChildren():
            if child.name.lower() in ("photo", "url", "nickname", "categories", "x-socialprofile", "impp", "related", "anniversary"):
                card.add(child)
    return card.serialize()


@router.post("/contacts")
def save_contact(body: Contact, user=Depends(APP_USER)):
    import vobject
    u = _need(user)
    old, uid, headers = None, secrets.token_hex(16), {"Content-Type": "text/vcard; charset=utf-8"}
    if body.href:
        path = _item_path(u, body.book, body.href, "vcf")
        st, h, data = dav_call(u, "GET", path)
        if st != 200:
            raise HTTPException(404, "that contact no longer exists")
        try:
            old = vobject.readOne(data.decode("utf-8", "replace"))
            uid = str(old.uid.value) if hasattr(old, "uid") else uid
        except Exception:
            old = None
        if h.get("etag"):
            headers["If-Match"] = h["etag"]
    else:
        path = _item_path(u, body.book, secrets.token_hex(12) + ".vcf", "vcf")
        headers["If-None-Match"] = "*"
    st, _, out = dav_call(u, "PUT", path, _build_card(body, uid, old).encode(), headers)
    if st == 412:
        raise HTTPException(409, "the contact was changed elsewhere meanwhile - reopen it")
    if st not in (200, 201, 204):
        raise HTTPException(400, f"couldn't save ({st}): {out[:200].decode('utf-8', 'replace')}")
    return {"href": path.rsplit("/", 1)[-1]}


@router.delete("/contacts")
def delete_contact(book: str, href: str, user=Depends(APP_USER)):
    u = _need(user)
    st, _, _ = dav_call(u, "DELETE", _item_path(u, book, href, "vcf"))
    if st not in (200, 204, 404):
        raise HTTPException(400, f"couldn't delete ({st})")
    return {"ok": True}


# ---------- import / export ----------

@router.get("/export/{cid}")
def export(cid: str, user=Depends(APP_USER)):
    u = _need(user)
    col = next((c for c in collections(u) if c["id"] == cid), None)
    if not col:
        raise HTTPException(404, "no such calendar or address book")
    st, h, data = dav_call(u, "GET", f"/{u}/{_cid(cid)}/")
    if st != 200:
        raise HTTPException(400, f"couldn't export ({st})")
    ext, ctype = ("ics", "text/calendar") if col["kind"] == "calendar" else ("vcf", "text/vcard")
    fname = re.sub(r"[^\w .-]", "_", col["name"])[:80] or cid
    return Response(data, media_type=ctype, headers={"Content-Disposition": f"attachment; filename=\"{fname}.{ext}\""})


@router.post("/import/{cid}")
async def import_file(cid: str, request: Request, user=Depends(APP_USER)):
    """An .ics (events) or .vcf (contacts) file as the request body - e.g. exported from Google, Outlook, Apple."""
    u = _need(user)
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise HTTPException(413, "file too large (20 MB at most)")
    return await run_in_threadpool(_import, u, _cid(cid), data.decode("utf-8", "replace"))


def _import(u: str, cid: str, text: str) -> dict:
    import vobject
    col = next((c for c in collections(u) if c["id"] == cid), None)
    if not col:
        raise HTTPException(404, "no such calendar or address book")
    added = failed = 0
    try:
        comps = list(vobject.readComponents(text, ignoreUnreadable=True))
    except Exception as e:
        raise HTTPException(400, f"not a calendar or contacts file: {e}")
    if col["kind"] == "addressbook":
        for card in comps:
            if card.name.upper() != "VCARD":
                continue
            if not hasattr(card, "uid"):
                card.add("uid").value = secrets.token_hex(16)
            name = secrets.token_hex(12) + ".vcf"
            st, _, _ = dav_call(u, "PUT", f"/{u}/{cid}/{name}", card.serialize().encode(), {"Content-Type": "text/vcard; charset=utf-8"})
            added, failed = (added + 1, failed) if st in (200, 201, 204) else (added, failed + 1)
        return {"added": added, "failed": failed}
    for cal in comps:
        if cal.name.upper() != "VCALENDAR":
            continue
        tzs = [c for c in cal.getChildren() if c.name.upper() == "VTIMEZONE"]
        groups: dict[str, list] = {}
        for ev in getattr(cal, "vevent_list", []):
            uid = str(ev.uid.value) if hasattr(ev, "uid") else secrets.token_hex(16)
            if not hasattr(ev, "uid"):
                ev.add("uid").value = uid
            groups.setdefault(uid, []).append(ev)     # (a repeating event and its changed dates stay together)
        for uid, evs in groups.items():
            one = vobject.iCalendar()
            for t in tzs:
                one.add(t)
            for ev in evs:
                one.add(ev)
            name = secrets.token_hex(12) + ".ics"
            try:
                body = one.serialize().encode()
            except Exception:
                failed += 1
                continue
            st, _, _ = dav_call(u, "PUT", f"/{u}/{cid}/{name}", body, {"Content-Type": "text/calendar; charset=utf-8"})
            added, failed = (added + 1, failed) if st in (200, 201, 204) else (added, failed + 1)
    return {"added": added, "failed": failed}
