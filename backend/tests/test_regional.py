import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import setup  # noqa: E402


def test_time_server_config():
    assert setup.time_conf("time.google.com", False).endswith("[Time]\nNTP=time.google.com\n")
    assert setup.time_conf("10.1.1.1", True).endswith("server 10.1.1.1 iburst\n")
    assert setup.time_conf("", True) == "" and setup.time_conf("", False) == ""


def test_serve_only_local_networks():
    c = setup.serve_conf()
    assert "allow 192.168.0.0/16" in c and "allow 10.0.0.0/8" in c
    assert "allow all" not in c and "0.0.0.0/0" not in c


def test_put_time_validation(monkeypatch):
    monkeypatch.setattr(setup, "timezones", lambda: ["America/Chicago", "UTC"])
    for body in ({"timezone": "Mars/Base"}, {"timezone": "UTC", "server": "bad host!"},
                 {"timezone": "UTC", "ntp": False, "manual": "yesterday"}, {"timezone": "UTC", "server": "-x.org"}):
        with pytest.raises(HTTPException):
            setup.put_time(setup.TimeSettings(**body), None)
    assert setup.put_time(setup.TimeSettings(timezone="America/Chicago", server="time.google.com"), None)["ok"]


def test_language_choices():
    with pytest.raises(HTTPException):
        setup.put_language(setup.Language(default="xx"), None)
