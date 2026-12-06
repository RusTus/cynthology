import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cynthology import auth, configbackup, settingshistory as sh  # noqa: E402


@pytest.fixture
def st(tmp_path, monkeypatch):
    d = tmp_path / "state"
    d.mkdir()
    h = d / "settings-history"
    for k, v in {"STATE_DIR": d, "DIR": h, "BLOBS": h / "blobs", "INDEX": h / "index.json", "LOG": h / "log.jsonl"}.items():
        monkeypatch.setattr(sh, k, str(v))
    monkeypatch.setattr(configbackup, "_reapply", lambda report: report.append("reapplied"))
    from cynthology import shares
    monkeypatch.setattr(shares, "write_configs", lambda s: None)
    return d


def put(d, rel, obj):
    p = d / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj))


def test_first_scan_is_baseline_then_changes_recorded(st):
    put(st, "notify.json", [{"name": "mail", "to": "ops@example.org"}])
    assert sh.record("system", "") is None and sh.entries() == []
    assert sh.record("admin", "PUT /api/notify") is None             # (nothing changed: no entry)
    put(st, "notify.json", [{"name": "mail", "to": "alerts@example.org"}])
    put(st, "ddns.json", [{"host": "nas.example.org"}])
    e = sh.record("admin", "PUT /api/notify")
    assert e["user"] == "admin" and {c["file"] for c in e["changes"]} == {"notify.json", "ddns.json"}
    d = sh.describe(e)
    rows = {c["area"]: c["rows"] for c in d["changes"]}
    assert rows["Notifications"] == [{"field": "[mail].to", "before": "ops@example.org", "after": "alerts@example.org"}]
    assert next(c for c in d["changes"] if c["file"] == "ddns.json")["created"]


def test_volatile_files_and_unknown_files_ignored(st):
    put(st, "backup/tasks.json", [{"name": "nightly"}])
    put(st, "backup/status.json", {"running": True})
    put(st, "sessions.json", {"x": 1})
    assert sh.watched() == ["backup/tasks.json"]


def test_secrets_shown_as_dots():
    rows = sh.diff(b'{"user":"me","password":"old","snmp":{"community":"c1"},"tls":true}',
                   b'{"user":"me","password":"new","snmp":{"community":"c2"},"tls":false}')
    assert {r["field"]: (r["before"], r["after"]) for r in rows} == {
        "password": ("••••••", "••••••"), "snmp.community": ("••••••", "••••••"), "tls": (True, False)}
    assert sh.diff(b"not json", b"x")[0]["field"] == "(file)"


def test_undo_restores_and_is_itself_undoable(st):
    put(st, "ups.json", {"enabled": False})
    sh.record("system", "")
    put(st, "ups.json", {"enabled": True, "mode": "usb"})
    put(st, "vpn.json", {"enabled": True})                             # (created by this change)
    e = sh.record("admin", "PUT /api/ups")
    r = sh.undo(e["id"], "admin")
    assert json.loads((st / "ups.json").read_text()) == {"enabled": False}
    assert not (st / "vpn.json").exists()
    assert "reapplied" in r["report"] and r["later_changes_overwritten"] == []
    undo_entry = sh.entries()[-1]
    assert undo_entry["via"] == "undo" and "by admin" in undo_entry["note"]
    sh.undo(undo_entry["id"], "admin")                                 # undo the undo
    assert json.loads((st / "ups.json").read_text())["mode"] == "usb"


def test_undo_one_file_and_later_change_warning(st):
    put(st, "ups.json", {"a": 1})
    put(st, "notify.json", [])
    sh.record("system", "")
    put(st, "ups.json", {"a": 2})
    put(st, "notify.json", [{"name": "x"}])
    e = sh.record("admin", "")
    put(st, "ups.json", {"a": 3})
    sh.record("admin", "")
    r = sh.undo(e["id"], "admin", files=["ups.json"])
    assert json.loads((st / "ups.json").read_text()) == {"a": 1}
    assert json.loads((st / "notify.json").read_text()) == [{"name": "x"}]     # (not chosen: left alone)
    assert r["later_changes_overwritten"] == ["UPS"]


def test_shares_and_network_not_undone_here(st):
    put(st, "shares.json", [{"name": "a"}])
    sh.record("system", "")
    put(st, "shares.json", [])
    e = sh.record("admin", "")
    with pytest.raises(Exception) as x:
        sh.undo(e["id"], "admin")
    assert "Shared Folder" in str(x.value.detail)
    assert json.loads((st / "shares.json").read_text()) == []


def test_firewall_undo_refused_if_it_would_lock_you_out(st):
    put(st, "firewall.json", {"enabled": True, "default": "deny", "rules": []})
    sh.record("system", "")
    put(st, "firewall.json", {"enabled": False, "rules": []})
    e = sh.record("admin", "")
    with pytest.raises(Exception) as x:
        sh.undo(e["id"], "admin", client_ip="192.0.2.10", port=5001)
    assert "block you" in str(x.value.detail)
    assert json.loads((st / "firewall.json").read_text())["enabled"] is False


def test_prune_drops_old_entries_and_unused_copies(st, monkeypatch):
    monkeypatch.setattr(sh, "KEEP_ENTRIES", 3)
    put(st, "ups.json", {"n": 0})
    sh.record("system", "")
    for i in range(1, 7):
        put(st, "ups.json", {"n": i})
        sh.record("admin", "")
    assert len(sh.entries()) == 3
    assert len(os.listdir(sh.BLOBS)) == 4          # the 3 entries' before/after copies (n=3..6)


def test_middleware_records_user_and_api(st):
    put(st, "ups.json", {"enabled": False})
    auth.SESSIONS["tok-test"] = {"user": "chris", "exp": 9e12}
    app = FastAPI()
    app.include_router(sh.router)
    app.dependency_overrides[auth.require_admin] = lambda: {"user": "chris", "admin": True}

    @app.put("/api/ups")
    def change():
        put(st, "ups.json", {"enabled": True})
        return {"ok": True}

    @app.middleware("http")
    async def mw(request: Request, call_next):
        if not sh.wanted(request.method, request.url.path):
            return await call_next(request)
        rid, answered = id(request), False
        try:
            sh.before_request(rid)
            resp = await call_next(request)
            sh.after_request(request, resp.status_code, rid)
            answered = True
            return resp
        finally:
            if not answered:
                sh.done(rid)

    c = TestClient(app)
    sh.record("system", "")
    try:
        assert c.put("/api/ups", headers={"Authorization": "Bearer tok-test"}).status_code == 200
    finally:
        auth.SESSIONS.pop("tok-test", None)
    lst = c.get("/api/settings-history").json()["entries"]
    assert lst[0]["user"] == "chris" and lst[0]["via"] == "PUT /api/ups" and lst[0]["areas"] == ["UPS"]
    assert c.get("/api/settings-history?area=Firewall").json()["entries"] == []
    d = c.get(f"/api/settings-history/{lst[0]['id']}").json()
    assert d["changes"][0]["rows"] == [{"field": "enabled", "before": False, "after": True}]
    assert c.post(f"/api/settings-history/{lst[0]['id']}/undo", json={}).json()["ok"]
    assert json.loads((st / "ups.json").read_text()) == {"enabled": False}
    assert not sh.wanted("POST", "/api/files/upload") and not sh.wanted("GET", "/api/ups")


def test_settings_json_named_by_page(st):
    put(st, "settings.json", {"setup_done": True, "tls_profile": "intermediate", "assistant": {"enabled": True}})
    sh.record("system", "")
    put(st, "settings.json", {"setup_done": True, "tls_profile": "modern", "assistant": {"enabled": False}})
    e = sh.record("admin", "")
    assert sh.change_areas(e["changes"][0]) == ["Assistant", "Security"]
    assert sh.describe(e)["areas"] == ["Assistant", "Security"]


def test_new_file_has_no_empty_value_row():
    rows = sh.diff(None, b'{"enabled": true}')
    assert rows == [{"field": "enabled", "before": None, "after": True}]


def test_revert_only_what_the_change_did():
    before = {"ntp": "pool", "pw": {"min": 8, "upper": False}, "tls": "modern"}
    after = {"ntp": "time.example", "pw": {"min": 8, "upper": False}, "tls": "modern"}
    later = {"ntp": "time.example", "pw": {"min": 12, "upper": True}, "tls": "strict", "new": 1}
    assert sh.revert(before, after, later) == ({**later, "ntp": "pool"}, False)    # (the later policy stays)
    assert sh.revert({"a": 1}, {"a": 2}, {"a": 3}) == ({"a": 1}, True)           # (same field changed again: replaced)
    assert sh.revert({"a": 1}, {"a": 1, "b": 2}, {"a": 5, "b": 2}) == ({"a": 5}, False)    # (added: removed again)
    assert sh.revert([1], [1, 2], [1, 2, 3]) == ([1], True)                       # (lists as a whole)


def test_undo_keeps_unrelated_later_changes(st):
    put(st, "settings.json", {"ntp": "pool", "enforce_2fa": False})
    sh.record("system", "")
    put(st, "settings.json", {"ntp": "time.example", "enforce_2fa": False})
    e = sh.record("admin", "")
    put(st, "settings.json", {"ntp": "time.example", "enforce_2fa": True})     # (a stricter policy, later)
    sh.record("admin", "")
    r = sh.undo(e["id"], "admin")
    assert json.loads((st / "settings.json").read_text()) == {"ntp": "pool", "enforce_2fa": True}
    assert r["later_changes_overwritten"] == []


def test_torn_log_line_hides_nothing_else(st):
    put(st, "ups.json", {"a": 1})
    sh.record("system", "")
    put(st, "ups.json", {"a": 2})
    sh.record("admin", "")
    assert len(sh.entries()) == 1
    with open(sh.LOG, "a") as f:
        f.write('{"id": "torn", "ti\n')
    put(st, "ups.json", {"a": 3})
    sh.record("admin", "")
    assert len(sh.entries()) == 2                    # (before the fix: none at all)


class Req:
    def __init__(self, user, path):
        auth.SESSIONS[f"tok-{user}"] = {"user": user, "exp": 9e12}
        self.headers = {"authorization": f"Bearer tok-{user}"}
        self.method, self.url = "PUT", type("U", (), {"path": path})()


def test_overlapping_requests_named_together(st):
    put(st, "ups.json", {"enabled": False})
    sh.record("system", "")
    a, b = Req("anna", "/api/ups"), Req("ben", "/api/snmp")
    try:
        sh.before_request(1)
        sh.before_request(2)
        put(st, "ups.json", {"enabled": True})
        sh.after_request(a, 200, 1)
        assert sh.entries() == []                    # (ben's request is still running: can't tell whose is whose)
        put(st, "notify.json", [{"name": "x"}])
        sh.after_request(b, 200, 2)
    finally:
        for u in ("anna", "ben"):
            auth.SESSIONS.pop(f"tok-{u}", None)
    (e,) = sh.entries()
    assert e["user"] == "anna, ben" and e["via"] == "PUT /api/ups; PUT /api/snmp"
    assert {c["file"] for c in e["changes"]} == {"ups.json", "notify.json"}
    sh.before_request(3)
    put(st, "ups.json", {"enabled": False})
    sh.done(3)                                       # (a request that never answered still lets the queue go)
    assert sh._ACTIVE == {} and len(sh.entries()) == 1


def test_stale_request_does_not_block_recording(st, monkeypatch):
    put(st, "ups.json", {"enabled": False})
    sh.record("system", "")
    sh._ACTIVE[99] = 0.0                              # (a request that vanished long ago)
    put(st, "ups.json", {"enabled": True})
    sh.after_request(Req("anna", "/api/ups"), 200, 5)
    auth.SESSIONS.pop("tok-anna", None)
    assert sh.entries()[0]["user"] == "anna" and 99 not in sh._ACTIVE


def test_undo_reapplies_services(st, monkeypatch):
    from cynthology import privileges, settings, snmp, tasks
    calls = []
    monkeypatch.setattr(sh, "DEV", False)
    monkeypatch.setattr(sh, "run", lambda cmd, **k: calls.append(" ".join(cmd)))
    monkeypatch.setattr(privileges, "apply", lambda: calls.append("privileges"))
    monkeypatch.setattr(settings, "get", lambda k, d=None: json.loads((st / "settings.json").read_text()).get(k, d))
    monkeypatch.setattr(snmp, "apply", lambda s, old: calls.append(("snmp", s["enabled"], old.get("enabled"))))
    monkeypatch.setattr(tasks, "load", lambda: json.loads((st / "tasks/tasks.json").read_text()))
    monkeypatch.setattr(tasks, "remove_units", lambda t: calls.append(("rm", t["id"])))
    from cynthology import fileservices
    monkeypatch.setattr(fileservices, "load", lambda: json.loads((st / "fileservices.json").read_text()))
    put(st, "privileges.json", {"ssh": ["admin"]})
    put(st, "settings.json", {"snmp": {"enabled": False}})
    put(st, "tasks/tasks.json", [{"id": "t1"}])
    put(st, "fileservices.json", {"rsync": {"enabled": False}, "webdav": {"enabled": True}})
    sh.record("system", "")
    put(st, "privileges.json", {"ssh": ["admin", "anna"]})
    put(st, "settings.json", {"snmp": {"enabled": True, "community": "lab1"}})
    put(st, "tasks/tasks.json", [{"id": "t1"}, {"id": "t2"}])
    put(st, "fileservices.json", {"rsync": {"enabled": True}, "webdav": {"enabled": True}})
    e = sh.record("admin", "PUT /api/x")
    r = sh.undo(e["id"], "admin")
    assert "privileges" in calls and ("snmp", False, True) in calls and ("rm", "t2") in calls
    assert "systemctl disable --now rsync" in calls and not any("webdav" in str(c) for c in calls)
    assert "SNMP applied" in r["report"]


def test_one_failing_service_does_not_stop_the_rest(st, monkeypatch):
    from cynthology import firewall, privileges
    monkeypatch.setattr(firewall, "_load_rules", lambda text: (_ for _ in ()).throw(RuntimeError("nft missing")))
    seen = []
    monkeypatch.setattr(privileges, "apply", lambda: seen.append(1))
    put(st, "firewall.json", {"enabled": False, "rules": []})
    put(st, "privileges.json", {"ssh": []})
    sh.record("system", "")
    put(st, "firewall.json", {"enabled": False, "rules": [], "x": 1})
    put(st, "privileges.json", {"ssh": ["anna"]})
    e = sh.record("admin", "")
    r = sh.undo(e["id"], "admin")
    assert seen and any("firewall: nft missing" in x for x in r["report"])


def test_undo_never_brings_back_a_replaced_wall_link(st, monkeypatch):
    from cynthology import wall
    monkeypatch.setattr(wall, "start", lambda: None)
    put(st, "wall.json", {"enabled": True, "token": "old-link", "title": "A"})
    sh.record("system", "")
    put(st, "wall.json", {"enabled": True, "token": "new-link", "title": "B"})     # (link replaced: old screens stop)
    e = sh.record("admin", "POST /api/wall/new-link")
    sh.undo(e["id"], "admin")
    cfg = json.loads((st / "wall.json").read_text())
    assert cfg["title"] == "A" and cfg["token"] == "new-link"
