import datetime
import os
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import indexing  # noqa: E402

T = datetime.time.fromisoformat


def test_in_window():
    assert indexing.in_window(T("02:00"), "01:00", "06:00")
    assert not indexing.in_window(T("06:00"), "01:00", "06:00")
    assert not indexing.in_window(T("12:00"), "01:00", "06:00")
    assert indexing.in_window(T("23:30"), "22:00", "06:00") and indexing.in_window(T("03:00"), "22:00", "06:00")
    assert not indexing.in_window(T("12:00"), "22:00", "06:00")
    assert indexing.in_window(T("12:00"), "00:00", "00:00")          # (same start and end: always)


def test_may_run(tmp_path, monkeypatch):
    monkeypatch.setattr(indexing, "NOW_FILE", str(tmp_path / "now"))
    w = {"enabled": True, "start": "01:00", "end": "06:00"}
    monkeypatch.setattr(indexing, "window", lambda: w)
    noon = datetime.datetime(2026, 12, 2, 12, 0)
    assert not indexing.may_run(noon)
    assert indexing.may_run(noon.replace(hour=3))
    indexing.request_now()                                               # (Re-index pressed: runs now)
    assert indexing.may_run(noon)
    os.utime(indexing.NOW_FILE, (time.time() - 3600, time.time() - 3600))
    assert not indexing.may_run(noon)
    w["enabled"] = False
    assert indexing.may_run(noon)


def test_put_validates(monkeypatch):
    saved = {}
    monkeypatch.setattr(indexing.settings, "update", lambda **kw: saved.update(kw))
    indexing.put_indexing(indexing.Window(enabled=True, start="22:00", end="06:00"), None)
    assert saved["index_window"]["start"] == "22:00"
    for bad in ("25:00", "1:00", "noon"):
        with pytest.raises(HTTPException):
            indexing.put_indexing(indexing.Window(enabled=True, start=bad, end="06:00"), None)
