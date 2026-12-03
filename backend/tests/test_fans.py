"""Fan control: curves, safety overrides, the opt-in fan test on a pretend board, the service loop, and the
fans always given back to the BIOS."""
import json
import os
import threading
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import fans  # noqa: E402

ADMIN = {"user": "chris", "admin": True}


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(fans, "HWMON", str(tmp_path / "hwmon"))
    monkeypatch.setattr(fans, "CFG", str(tmp_path / "fans.json"))
    monkeypatch.setattr(fans, "STATE", str(tmp_path / "fans-state.json"))
    monkeypatch.setattr(fans, "_service", lambda on: None)                   # (the loop is started by the tests)
    fans.dev_board()
    (tmp_path / "hwmon" / "hwmon0").mkdir()
    (tmp_path / "hwmon" / "hwmon0" / "name").write_text("acpitz")         # (a chip without fan headers)
    return tmp_path / "hwmon" / "hwmon2"


def rd(b, f):
    return (b / f).read_text().strip()


def test_curve_and_safety():
    assert fans.curve([[30, 20], [50, 100]], 20) == 20 and fans.curve([[30, 20], [50, 100]], 40) == 60
    assert fans.curve([[30, 20], [50, 100]], 70) == 100
    assert fans.target("quiet", {"drive": 35, "cpu": 40}) == (31, "drives 35 °C")
    assert fans.target("quiet", {"drive": 33, "cpu": 80})[0] > 80              # (the hotter part wins)
    assert fans.target("quiet", {"drive": 56, "cpu": 30}) == (100, "a drive is at 56 °C")
    assert fans.target("quiet", {"drive": None, "cpu": 91})[0] == 100
    assert fans.target("cool", {"drive": None, "cpu": None}) == (100, "no temperature to go by")
    assert fans.target("quiet", {"drive": None, "cpu": None}, drives_seen=False) == (25, "drives asleep")
    assert fans.target("full", {"drive": 20, "cpu": 20})[0] == 100
    assert fans.smooth(80, 30) == 75 and fans.smooth(30, 80) == 80 and fans.smooth(None, 40) == 40


def test_nothing_touched_until_asked(board):
    before = {f: rd(board, f) for f in ("pwm1", "pwm1_enable", "pwm2", "pwm3")}
    d = fans.get_fans(ADMIN)
    assert d["mode"] == "bios" and not d["probed"] and len(d["headers"]) == 3
    with pytest.raises(HTTPException):
        fans.put_fans(fans.FanSettings(mode="quiet"), ADMIN)                # (find the fans first)
    assert {f: rd(board, f) for f in before} == before


def test_probe_finds_fans_and_puts_everything_back(board):
    found = fans.probe(settle=0)
    assert found["nct6798/pwm1"]["controls"] == ["nct6798/fan1"] and found["nct6798/pwm1"]["label"] == "CPU fan"
    assert found["nct6798/pwm2"]["controls"] == ["nct6798/fan2"]
    assert found["nct6798/pwm3"]["controls"] == []                           # (nothing connected)
    assert (rd(board, "pwm1"), rd(board, "pwm1_enable"), rd(board, "pwm2"), rd(board, "pwm3_enable")) == ("120", "5", "90", "5")
    assert found["nct6798/pwm1"]["orig_enable"] == "5"


def test_service_drives_the_found_headers_and_gives_back(board, monkeypatch):
    fans.probe(settle=0)
    monkeypatch.setattr(fans, "INTERVAL", 0.05)
    monkeypatch.setattr(fans, "drive_temps", lambda: {"sda": 42, "sdb": None})
    monkeypatch.setattr(fans, "temps", lambda drives: {"cpu": 50, "drive": 42})
    fans.put_fans(fans.FanSettings(mode="quiet", min_user={"nct6798/pwm2": 45}), ADMIN)
    th = threading.Thread(target=fans.run)
    th.start()
    for _ in range(100):
        if os.path.exists(fans.STATE):
            break
        time.sleep(0.02)
    time.sleep(0.15)
    st = json.loads(open(fans.STATE).read())
    assert st["want"] == 52 and st["why"] == "drives 42 °C"
    assert (rd(board, "pwm1_enable"), rd(board, "pwm1")) == ("1", str(round(52 * 255 / 100)))
    assert rd(board, "pwm3") == "255" and rd(board, "pwm3_enable") == "5"  # (a header that controls nothing: untouched)
    assert fans.get_fans(ADMIN)["state"]["headers"]["nct6798/pwm1"]["pct"] == 52
    # BIOS again: the loop ends and the BIOS has its fans back
    fans.put_fans(fans.FanSettings(mode="bios"), ADMIN)
    th.join(3)
    assert not th.is_alive()
    assert (rd(board, "pwm1_enable"), rd(board, "pwm2_enable")) == ("5", "5")


def test_health(board, monkeypatch):
    assert fans.health_issues() == {}
    fans.probe(settle=0)
    cfg = fans.load()
    cfg["mode"] = "cool"
    fans.save(cfg)
    assert "fans-control" in fans.health_issues()                          # (switched on but not running)
    json.dump({"time": int(time.time()), "headers": {"nct6798/pwm2": {"pct": 60, "fans": {"nct6798/fan2": 0}}}}, open(fans.STATE, "w"))
    assert list(fans.health_issues()) == ["fan-nct6798/fan2-stopped"]


def test_probe_refused_while_controlling(board):
    fans.probe(settle=0)
    fans.put_fans(fans.FanSettings(mode="cool"), ADMIN)
    with pytest.raises(HTTPException) as e:
        fans.start_probe(ADMIN)
    assert e.value.status_code == 409


def test_drive_temps_from_storage():
    """(the real readout, on the DEV storage data: spinning drives only, by name)"""
    t = fans.drive_temps()
    assert t and all(isinstance(k, str) for k in t) and all(v is None or isinstance(v, (int, float)) for v in t.values())
