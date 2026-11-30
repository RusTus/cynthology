"""Calendars and contacts as .ics / .vcf (m365fmt)."""
from cynthology import m365fmt as f


def test_rrule():
    assert f.rrule(None) == ""
    assert f.rrule({"pattern": {"type": "weekly", "interval": 2, "daysOfWeek": ["monday", "Friday"], "firstDayOfWeek": "sunday"},
                    "range": {"type": "endDate", "endDate": "2027-03-31"}}) == "FREQ=WEEKLY;BYDAY=MO,FR;WKST=SU;INTERVAL=2;UNTIL=20270331T235959Z"
    assert f.rrule({"pattern": {"type": "relativeMonthly", "daysOfWeek": ["thursday"], "index": "last"},
                    "range": {"type": "numbered", "numberOfOccurrences": 6}}) == "FREQ=MONTHLY;BYDAY=-1TH;COUNT=6"
    assert f.rrule({"pattern": {"type": "absoluteYearly", "month": 7, "dayOfMonth": 4}, "range": {"type": "noEnd"}}) == "FREQ=YEARLY;BYMONTH=7;BYMONTHDAY=4"
    assert f.rrule({"pattern": {"type": "somethingNew"}}) == ""


def test_ics_escaping_folding_and_required_fields():
    long = "Ünïcödé " * 20
    out = f.ics([{"id": "e1", "subject": "Plan; budget, v2\nnext", "body": {"content": long},
                  "start": {"dateTime": "2026-12-01T09:00:00.0000000"}, "end": {"dateTime": "2026-12-01T10:00:00.0000000"},
                  "attendees": [{"emailAddress": {"name": "Pat", "address": "pat@example.com"}, "status": {"response": "accepted"}}]},
                 {"id": "o1", "type": "occurrence"}], "Work")
    assert out.startswith("BEGIN:VCALENDAR\r\n") and out.endswith("END:VCALENDAR\r\n")
    assert out.count("BEGIN:VEVENT") == 1                                    # (occurrences come from the RRULE)
    assert "SUMMARY:Plan\; budget\\, v2\\nnext" in out and "DTSTAMP:" in out
    assert "PARTSTAT=ACCEPTED:mailto:pat@example.com" in out.replace("\r\n ", "")
    for line in out.split("\r\n"):
        assert len(line.encode()) <= 75
    unfolded = out.replace("\r\n ", "")
    assert long.strip() in unfolded                                          # (folding never splits a character)


def test_vcf():
    out = f.vcf([{"id": "c1", "givenName": "Pat", "surname": "Example", "emailAddresses": [{"address": "pat@example.com"}],
                  "businessAddress": {"street": "1 Main St", "city": "Springfield"}, "birthday": "1990-05-04T11:59:00Z"}])
    assert "FN:Pat Example" in out and "N:Example;Pat;;;" in out and "ADR;TYPE=WORK:;;1 Main St;Springfield;;;" in out
    assert "BDAY:1990-05-04" in out and "EMAIL;TYPE=INTERNET:pat@example.com" in out
    assert f.vcf([]) == ""
