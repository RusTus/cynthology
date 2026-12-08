"""Calendars and contacts from Microsoft Graph as standard files: iCalendar (.ics, RFC 5545) and vCard 3.0 (.vcf,
RFC 2426) - so any calendar or address book (Outlook, Apple, Thunderbird, Google, phones) can open or import them.

Pure functions (unit tested). Graph is asked for times in UTC and bodies as plain text (m365.py).
"""
import re

_DAYS = {"sunday": "SU", "monday": "MO", "tuesday": "TU", "wednesday": "WE", "thursday": "TH", "friday": "FR", "saturday": "SA"}
_INDEX = {"first": 1, "second": 2, "third": 3, "fourth": 4, "last": -1}


def _esc(s: str) -> str:
    """TEXT value escaping (RFC 5545 3.3.11 / RFC 2426 4)."""
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line, starting with a space (never splitting a character)."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode()
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode())
            cur = b""
        cur += b
    out.append(cur.decode())
    return "\r\n ".join(out)


def _utc(dt: str | None) -> str:
    """'2026-11-30T10:15:00.0000000' (UTC) -> '20261130T101500Z'."""
    d = re.sub(r"[^0-9T]", "", (dt or "")[:19])
    return (d + "Z") if len(d) == 15 else ""


def _date(dt: str | None) -> str:
    return re.sub(r"[^0-9]", "", (dt or "")[:10])


def rrule(rec: dict | None) -> str:
    """Graph's patternedRecurrence -> an RRULE value ('' when there is none or it can't be expressed)."""
    if not rec or not rec.get("pattern"):
        return ""
    p, r = rec["pattern"], rec.get("range") or {}
    kind = p.get("type")
    parts = []
    days = ",".join(_DAYS[d.lower()] for d in p.get("daysOfWeek") or [] if d.lower() in _DAYS)
    idx = _INDEX.get((p.get("index") or "first").lower(), 1)
    if kind == "daily":
        parts.append("FREQ=DAILY")
    elif kind == "weekly":
        parts += ["FREQ=WEEKLY"] + ([f"BYDAY={days}"] if days else [])
        if p.get("firstDayOfWeek", "").lower() in _DAYS:
            parts.append(f"WKST={_DAYS[p['firstDayOfWeek'].lower()]}")
    elif kind == "absoluteMonthly":
        parts += ["FREQ=MONTHLY", f"BYMONTHDAY={int(p.get('dayOfMonth') or 1)}"]
    elif kind == "relativeMonthly":
        parts += ["FREQ=MONTHLY", "BYDAY=" + ",".join(f"{idx}{d}" for d in days.split(",") if d)]
    elif kind == "absoluteYearly":
        parts += ["FREQ=YEARLY", f"BYMONTH={int(p.get('month') or 1)}", f"BYMONTHDAY={int(p.get('dayOfMonth') or 1)}"]
    elif kind == "relativeYearly":
        parts += ["FREQ=YEARLY", f"BYMONTH={int(p.get('month') or 1)}", "BYDAY=" + ",".join(f"{idx}{d}" for d in days.split(",") if d)]
    else:
        return ""
    if int(p.get("interval") or 1) > 1:
        parts.append(f"INTERVAL={int(p['interval'])}")
    if r.get("type") == "endDate" and r.get("endDate"):
        parts.append(f"UNTIL={_date(r['endDate'])}T235959Z")
    elif r.get("type") == "numbered" and r.get("numberOfOccurrences"):
        parts.append(f"COUNT={int(r['numberOfOccurrences'])}")
    return ";".join(parts)


def _person(p: dict | None) -> tuple[str, str]:
    """(display name, address) - cleaned: neither can break out of its iCalendar line."""
    e = (p or {}).get("emailAddress") or {}
    addr = e.get("address") or ""
    if re.search(r"[\x00-\x20\x7f\",:;<>\\]", addr):
        addr = ""                                   # (not an address: left out)
    return e.get("name") or "", addr


def _param(v: str) -> str:
    """A parameter value (CN=...) in DQUOTEs - which it may not contain - without control characters."""
    return '"' + re.sub(r'[\x00-\x1f\x7f"]', "", v) + '"'


def ics(events: list[dict], name: str) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Cairnstone//Microsoft 365 Backup//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_esc(name)}"]
    for ev in events:
        if ev.get("type") == "occurrence":
            continue
        uid = ev.get("iCalUId") or ev.get("id", "")
        lines += ["BEGIN:VEVENT", f"UID:{_esc(uid)}"]
        stamp = _utc(ev.get("lastModifiedDateTime")) or _utc(ev.get("createdDateTime")) or "19700101T000000Z"
        lines.append(f"DTSTAMP:{stamp}")          # (required by RFC 5545)
        if ev.get("createdDateTime"):
            lines.append(f"CREATED:{_utc(ev['createdDateTime'])}")
        if ev.get("isAllDay"):
            lines += [f"DTSTART;VALUE=DATE:{_date((ev.get('start') or {}).get('dateTime'))}",
                      f"DTEND;VALUE=DATE:{_date((ev.get('end') or {}).get('dateTime'))}"]
        else:
            lines += [f"DTSTART:{_utc((ev.get('start') or {}).get('dateTime'))}", f"DTEND:{_utc((ev.get('end') or {}).get('dateTime'))}"]
        rule = rrule(ev.get("recurrence"))
        if rule:
            lines.append(f"RRULE:{rule}")
        lines.append(f"SUMMARY:{_esc(ev.get('subject') or '')}")
        loc = (ev.get("location") or {}).get("displayName")
        if loc:
            lines.append(f"LOCATION:{_esc(loc)}")
        body = (ev.get("body") or {}).get("content") or ev.get("bodyPreview") or ""
        if body.strip():
            lines.append(f"DESCRIPTION:{_esc(body.strip())}")
        oname, oaddr = _person(ev.get("organizer"))
        if oaddr:
            lines.append(f"ORGANIZER;CN={_param(oname or oaddr)}:mailto:{oaddr}")
        for a in ev.get("attendees") or []:
            aname, aaddr = _person(a)
            if aaddr:
                role = "OPT-PARTICIPANT" if a.get("type") == "optional" else "REQ-PARTICIPANT"
                resp = {"accepted": "ACCEPTED", "declined": "DECLINED", "tentativelyAccepted": "TENTATIVE"}.get(
                    (a.get("status") or {}).get("response"), "NEEDS-ACTION")
                lines.append(f"ATTENDEE;CN={_param(aname or aaddr)};ROLE={role};PARTSTAT={resp}:mailto:{aaddr}")
        if ev.get("categories"):
            lines.append("CATEGORIES:" + ",".join(_esc(c) for c in ev["categories"]))
        if ev.get("isCancelled"):
            lines.append("STATUS:CANCELLED")
        if ev.get("sensitivity") in ("private", "confidential"):
            lines.append("CLASS:" + ("PRIVATE" if ev["sensitivity"] == "private" else "CONFIDENTIAL"))
        lines.append("TRANSP:" + ("TRANSPARENT" if ev.get("showAs") == "free" else "OPAQUE"))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def _adr(a: dict | None) -> str:
    a = a or {}
    return ";".join(["", "", _esc(a.get("street", "")), _esc(a.get("city", "")), _esc(a.get("state", "")),
                     _esc(a.get("postalCode", "")), _esc(a.get("countryOrRegion", ""))])


def vcf(contacts: list[dict]) -> str:
    out = []
    for c in contacts:
        fn = c.get("displayName") or " ".join(x for x in (c.get("givenName"), c.get("surname")) if x) or \
            next((e.get("address") for e in c.get("emailAddresses") or [] if e.get("address")), "") or "(no name)"
        lines = ["BEGIN:VCARD", "VERSION:3.0", f"UID:{_esc(c.get('id', ''))}", f"FN:{_esc(fn)}",
                 "N:" + ";".join(_esc(c.get(k) or "") for k in ("surname", "givenName", "middleName")) + ";;"]
        if c.get("nickName"):
            lines.append(f"NICKNAME:{_esc(c['nickName'])}")
        if c.get("companyName") or c.get("department"):
            lines.append(f"ORG:{_esc(c.get('companyName') or '')};{_esc(c.get('department') or '')}")
        if c.get("jobTitle"):
            lines.append(f"TITLE:{_esc(c['jobTitle'])}")
        for e in c.get("emailAddresses") or []:
            if e.get("address"):
                lines.append(f"EMAIL;TYPE=INTERNET:{_esc(e['address'])}")
        for n in c.get("businessPhones") or []:
            lines.append(f"TEL;TYPE=WORK,VOICE:{_esc(n)}")
        for n in c.get("homePhones") or []:
            lines.append(f"TEL;TYPE=HOME,VOICE:{_esc(n)}")
        if c.get("mobilePhone"):
            lines.append(f"TEL;TYPE=CELL:{_esc(c['mobilePhone'])}")
        for key, typ in (("businessAddress", "WORK"), ("homeAddress", "HOME"), ("otherAddress", "OTHER")):
            if any((c.get(key) or {}).values()):
                lines.append(f"ADR;TYPE={typ}:{_adr(c.get(key))}")
        if c.get("birthday"):
            lines.append(f"BDAY:{(c['birthday'] or '')[:10]}")
        if c.get("personalNotes"):
            lines.append(f"NOTE:{_esc(c['personalNotes'])}")
        for cat in c.get("categories") or []:
            lines.append(f"CATEGORIES:{_esc(cat)}")
        lines.append("END:VCARD")
        out += lines
    return "\r\n".join(_fold(x) for x in out) + ("\r\n" if out else "")
