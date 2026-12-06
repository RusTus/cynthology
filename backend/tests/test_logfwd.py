"""Log Center > Send logs: turning journal entries into syslog / JSON lines, sending, and the settings API."""
import json
import os
import socket
import threading

import pytest

os.environ["CYN_DEV"] = "1"

from fastapi import HTTPException  # noqa: E402

from cynthology import connections, kibana, logfwd  # noqa: E402

OWN = {"_UID": "0", "_SYSTEMD_UNIT": "cynthology-ui.service"}         # (journald's own fields for the web service)
REC = {"__REALTIME_TIMESTAMP": "1765000000123456", "PRIORITY": "3", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "smbd",
       "_PID": "812", "_SYSTEMD_UNIT": "smbd.service", "MESSAGE": "something broke\nsecond line", "__CURSOR": "c1"}


def test_rfc5424_and_rfc3164_lines():
    ev = logfwd.to_event(REC)
    line = logfwd.format_line(ev, "rfc5424", "FAGIN").decode()
    assert line.startswith("<27>1 2025-12-06T05:46:40.123Z FAGIN smbd 812 - - something broke second line")
    assert line.endswith("\n") and line.count("\n") == 1
    old = logfwd.format_line(ev, "rfc3164", "FAGIN").decode()
    assert old.startswith("<27>Dec ") and " FAGIN smbd[812]: something broke second line" in old


def test_json_line_has_ecs_fields():
    d = json.loads(logfwd.format_line(logfwd.to_event(REC), "json", "FAGIN"))
    assert d["@timestamp"] == "2025-12-06T05:46:40.123Z" and d["host"]["name"] == "FAGIN"
    assert d["log"]["level"] == "error" and d["process"] == {"name": "smbd", "pid": 812}
    assert d["service"]["name"] == "smbd.service" and d["cynthology"]["type"] == "log"
    assert d["message"] == "something broke\nsecond line"


def test_signin_and_stats_events():
    rec = {**REC, **OWN, "SYSLOG_IDENTIFIER": "cynthology", "PRIORITY": "4", "CYN_TYPE": "signin",
           "CYN_DATA": json.dumps({"event": "failed", "user": "bob", "ip": "203.0.113.9", "detail": "wrong password"})}
    d = json.loads(logfwd.format_line(logfwd.to_event(rec), "json", "FAGIN"))
    assert d["user"]["name"] == "bob" and d["source"]["ip"] == "203.0.113.9"
    assert d["event"]["outcome"] == "failure" and d["event"]["action"] == "failed"
    assert d["cynthology"]["signin"] == {"event": "failed", "detail": "wrong password"}
    rec = {**REC, **OWN, "CYN_TYPE": "stats", "CYN_DATA": json.dumps({"cpu_pct": 12.5, "mem_pct": 40.0})}
    d = json.loads(logfwd.format_line(logfwd.to_event(rec), "json", "FAGIN"))
    assert d["cynthology"]["stats"]["cpu_pct"] == 12.5 and d["event"]["dataset"] == "cynthology.stats"


def test_file_access_from_samba_audit():
    rec = {**REC, "_EXE": "/usr/sbin/smbd", "SYSLOG_IDENTIFIER": "smbd_audit", "PRIORITY": "5", "MESSAGE": "alice|192.168.1.5|family|openat|ok|w|/volume1/family/a.txt"}
    ev = logfwd.to_event(rec)
    assert ev["type"] == "file_access" and ev["data"]["path"] == "a.txt"
    d = json.loads(logfwd.format_line(ev, "json", "FAGIN"))
    assert d["file"]["path"] == "a.txt" and d["event"]["action"] == "write" and d["user"]["name"] == "alice"
    assert not logfwd.wanted(ev, {**logfwd.DEFAULTS, "file_access": False})


def test_wanted_by_priority_and_kind():
    cfg = {**logfwd.DEFAULTS, "min_priority": 4}
    assert logfwd.wanted(logfwd.to_event(REC), cfg)                                    # error
    assert not logfwd.wanted(logfwd.to_event({**REC, "PRIORITY": "6"}), cfg)           # info
    assert logfwd.wanted(logfwd.to_event({**REC, **OWN, "PRIORITY": "6", "CYN_TYPE": "alert", "CYN_DATA": "{}"}), cfg)
    assert not logfwd.wanted(logfwd.to_event({**REC, **OWN, "CYN_TYPE": "stats", "CYN_DATA": "{}"}), {**cfg, "stats": False})


def test_odd_journal_entries_dont_break_it():
    ev = logfwd.to_event({**OWN, "MESSAGE": [104, 105], "PRIORITY": "x", "CYN_DATA": "not json", "CYN_TYPE": "stats"})
    assert ev["message"] == "hi" and ev["priority"] == 6 and ev["data"] == {}
    assert logfwd.format_line(ev, "rfc5424", "FAGIN").startswith(b"<30>1 ")
    assert len(logfwd.format_line({**ev, "message": "x" * 50000}, "rfc5424", "FAGIN")) <= logfwd.MAX_MSG + 1


def test_pump_over_tcp_and_cursor():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = []

    def accept():
        c, _ = srv.accept()
        with c:
            while True:
                b = c.recv(65536)
                if not b:
                    break
                got.append(b)
    t = threading.Thread(target=accept)
    t.start()
    cfg = {**logfwd.DEFAULTS, "host": "127.0.0.1", "port": srv.getsockname()[1], "protocol": "tcp", "format": "json"}
    s = logfwd.Sender(cfg)
    cursors = []
    lines = [json.dumps(REC), "garbage", json.dumps({**REC, "PRIORITY": "7", "__CURSOR": "c2"}),
             json.dumps({**REC, "__CURSOR": "c3", "MESSAGE": "third"})]
    n = logfwd.pump(lines, cfg, s, "FAGIN", lambda c, k: cursors.append((c, k)))
    s.close()
    t.join(5)
    srv.close()
    out = b"".join(got).decode().splitlines()
    assert n == 2 and len(out) == 2 and json.loads(out[1])["message"] == "third"
    assert cursors == [("c1", 1), ("c2", 1), ("c3", 2)]                     # (debug skipped, but its cursor kept)


def test_settings_checked(monkeypatch, tmp_path):
    monkeypatch.setattr(logfwd, "CONF", str(tmp_path / "lf.json"))
    monkeypatch.setattr(logfwd, "CURSOR", str(tmp_path / "cur"))
    monkeypatch.setattr(logfwd, "STATUS", str(tmp_path / "st.json"))
    for bad in ({"host": "a b"}, {"host": "x;rm -rf /"}, {"enabled": True, "host": ""}, {"host": "h", "protocol": "ftp"},
                {"host": "h", "ca_pem": "nope"}):
        with pytest.raises(HTTPException):
            logfwd.put_forward(logfwd.Forward(**bad), _=None)
    (tmp_path / "cur").write_text("old")
    r = logfwd.put_forward(logfwd.Forward(enabled=True, host="172.16.1.92", port=5514, protocol="tcp", format="json"), _=None)
    assert r["host"] == "172.16.1.92" and r["enabled"] and not (tmp_path / "cur").exists()
    assert oct(os.stat(tmp_path / "lf.json").st_mode & 0o777) == "0o600"
    assert logfwd.load()["format"] == "json"


def test_tls_never_skips_verification():
    ctx = logfwd._ssl_context({"ca_pem": ""})
    assert ctx.verify_mode.name == "CERT_REQUIRED" and ctx.check_hostname


def test_connections_parsing():
    out = json.dumps({"sessions": {"1": {"hostname": "ipv4:192.168.1.23:50422", "remote_machine": "OFFICE-PC", "username": "alice",
                                         "session_dialect": "SMB3_11"},
                                   "2": {"hostname": "ipv6:[fd00::5]:445", "remote_machine": "fd00::5", "username": "bob"}}})
    rows = connections.parse_smbstatus(out)
    assert rows[0]["ip"] == "192.168.1.23" and rows[0]["device"] == "OFFICE-PC"
    assert rows[1]["ip"] == "fd00::5" and rows[1]["device"] == ""
    assert connections.parse_smbstatus("garbage") == []
    ss = connections.parse_ss("0 0 192.168.1.2:22 192.168.1.50:51234\n", "SSH")
    assert ss == [{"ip": "192.168.1.50", "device": "", "user": "", "protocol": "SSH", "detail": ""}]
    assert connections.is_outside("8.8.8.8") and not connections.is_outside("100.101.1.2")
    assert not connections.is_outside("192.168.1.5") and not connections.is_outside("::ffff:10.0.0.1")


def test_new_and_outside_devices(monkeypatch, tmp_path):
    monkeypatch.setattr(connections, "DEVICES", str(tmp_path / "dev.json"))
    monkeypatch.setattr(connections, "_name", lambda ip, deadline=None: "")
    rows = [{"ip": "192.168.1.23", "device": "OFFICE-PC", "user": "alice", "protocol": "SMB", "detail": ""},
            {"ip": "192.168.1.23", "device": "", "user": "alice", "protocol": "Web", "detail": ""}]
    monkeypatch.setattr(connections, "raw", lambda: rows)
    t0 = 1_000_000_000
    c = connections.current(t0)
    assert c["counts"]["total"] == 1 and c["devices"][0]["protocols"] == ["SMB", "Web"]
    assert not c["devices"][0]["new"]                                     # (the list is brand new: nothing flagged)
    rows.append({"ip": "1.1.1.1", "device": "", "user": "", "protocol": "SSH", "detail": ""})
    c = connections.current(t0 + 5 * 86400)
    out = c["devices"][0]
    assert out["ip"] == "1.1.1.1" and out["outside"] and out["new"]
    assert not c["devices"][1]["new"]
    assert [f["level"] for f in c["flags"]] == ["warning", "info"]


def test_kibana_objects_and_pipeline():
    objs = [json.loads(ln) for ln in kibana.saved_objects().splitlines() if ln.strip()]
    ids = {o["id"] for o in objs}
    assert {"cyn-dash-health", "cyn-dash-storage", "cyn-dash-security", "cyn-dash-files", "cynthology-dataview"} <= ids
    for o in objs:                                  # every panel points at an object in the file
        for ref in o.get("references", []):
            assert ref["id"] in ids, (o["id"], ref)
    p = kibana.logstash_pipeline(5514)
    assert "port => 5514" in p and "cynthology-%{+YYYY.MM.dd}" in p and "ssl_verification_mode => none" not in p


def test_forged_events_are_plain_log_lines():
    """Any program can write CYN_TYPE / smbd_audit into the journal: only Cynthology's own services (as root)
    and smbd itself count."""
    forged = {**REC, "_UID": "65534", "_SYSTEMD_UNIT": "user@1000.service", "CYN_TYPE": "signin",
              "CYN_DATA": json.dumps({"event": "login", "user": "admin", "ip": "81.2.69.160"})}
    ev = logfwd.to_event(forged)
    assert ev["type"] == "log" and ev["data"] == {} and ev["app"].startswith("untrusted:")
    assert logfwd.to_event({**forged, "_UID": "0", "_SYSTEMD_UNIT": "docker-abc.scope"})["type"] == "log"
    assert logfwd.to_event({**forged, **OWN, "CYN_TYPE": "type"})["type"] == "log"       # (unknown kinds: no)
    fake = {**REC, "SYSLOG_IDENTIFIER": "smbd_audit", "_EXE": "/usr/bin/python3", "MESSAGE": "bob|1.2.3.4|docs|unlinkat|ok|payroll.xlsx"}
    assert logfwd.to_event(fake)["type"] == "log"
    assert logfwd.to_event({**REC, **OWN, "CYN_TYPE": "backup", "CYN_DATA": "{}", "_SYSTEMD_UNIT": "cynthology-backup.service"})["type"] == "backup"
    assert logfwd.to_event({**REC, "SYSLOG_FACILITY": "999"})["facility"] == 23


def test_long_binary_and_repeated_fields_keep_their_text():
    ev = logfwd.to_event({**REC, "MESSAGE": list(b"name adm\x1bin\r")})
    assert ev["message"] == "name adm\x1bin\r"
    line = logfwd.format_line(ev, "rfc5424", "FAGIN").decode()
    assert "\x1b" not in line and "\r" not in line and line.endswith("name adm in \n")
    assert logfwd.to_event({**REC, "MESSAGE": ["one", "two"]})["message"] == "one two"
    assert len(logfwd.to_event({**REC, "MESSAGE": "x" * 20000})["message"]) == logfwd.MAX_MSG


def test_tcp_server_hanging_up_loses_nothing():
    """After the server closes, the first send still 'works' at the socket level - the line must not be lost."""
    import time
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    cfg = {**logfwd.DEFAULTS, "host": "127.0.0.1", "port": srv.getsockname()[1], "protocol": "tcp", "format": "rfc5424"}
    s = logfwd.Sender(cfg)
    c, _ = srv.accept()
    s.send(b"line 1\n")
    assert c.recv(100) == b"line 1\n"
    c.close()
    time.sleep(0.1)
    with pytest.raises(ConnectionError):
        s.send(b"line 2\n")                   # (refused before writing: the cursor stays before line 2)
    s.close()
    srv.close()


def test_devices_list_stays_bounded(monkeypatch, tmp_path):
    """A scan from many addresses must not grow devices.json (or the name cache) without end."""
    monkeypatch.setattr(connections, "DEVICES", str(tmp_path / "dev.json"))
    monkeypatch.setattr(connections, "MAX_DEVICES", 50)
    monkeypatch.setattr(connections, "_name", lambda ip, deadline=None: "")
    for minute in range(5):
        rows = [{"ip": f"fd00::{minute}:{i}", "device": "", "user": "", "protocol": "SSH", "detail": ""} for i in range(40)]
        monkeypatch.setattr(connections, "raw", lambda rows=rows: rows)
        connections.current(1_000_000_000 + minute * 60)
    known = json.load(open(tmp_path / "dev.json"))
    assert len(known) - 1 <= 50 and "fd00::4:39" in known
