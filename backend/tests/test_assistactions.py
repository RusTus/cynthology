"""Assistant suggestions: checked, shown, carried out only on Confirm as the admin's own request, recorded in
Settings History (with who suggested it) and undoable."""
import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import assistactions as aa, assistant as a, auth, configbackup, settingshistory as sh, shares  # noqa: E402

ADMIN = {"user": "chris", "admin": True}
USER = {"user": "alice", "admin": False}


@pytest.fixture
def st(tmp_path, monkeypatch):
    d = tmp_path / "state"
    d.mkdir()
    h = d / "settings-history"
    for k, v in {"STATE_DIR": d, "DIR": h, "BLOBS": h / "blobs", "INDEX": h / "index.json", "LOG": h / "log.jsonl"}.items():
        monkeypatch.setattr(sh, k, str(v))
    monkeypatch.setattr(configbackup, "_reapply", lambda report: report.append("reapplied"))
    monkeypatch.setattr(shares, "load", lambda: [{"name": "Photos", "snap_schedule": "off"}, {"name": "Vault", "encrypted": True}])
    aa._PROPOSALS.clear()
    return d


def test_previews_are_checked(st):
    p = aa.propose(ADMIN, "snapshot_schedule", {"share": "Photos", "schedule": "daily", "lock_days": 7}, "no snapshots yet")
    assert p["title"] == "Snapshots for Photos" and p["undo"]
    assert p["changes"] == [{"what": "Snapshots of Photos", "from": "off", "to": "daily, keep 30, locked 7 days"}]
    assert "inverse" not in p                                       # (kept here, not sent to the browser)
    assert aa.plan({"action": "snapshot_schedule", "params": {"share": "Photos"}})[0]["inverse"] == \
        [("PUT", "/api/snapshots/Photos", {"schedule": "off", "keep": 0, "lock_days": 0})]
    for bad in ({"share": "Nope"}, {"share": "Vault"}, {"share": "Photos", "schedule": "yearly"}, {"share": "Photos", "lock_days": 999}):
        with pytest.raises(HTTPException):
            aa.propose(ADMIN, "snapshot_schedule", bad)
    with pytest.raises(HTTPException) as e:
        aa.propose(ADMIN, "format_disks", {})
    assert "unknown action" in e.value.detail
    with pytest.raises(HTTPException) as e:
        aa.propose(USER, "snapshot_schedule", {"share": "Photos"})
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        aa.propose(ADMIN, "drive_sleep", {"minutes": 3})           # (wears drives out)
    shares.load = lambda: [{"name": "Photos", "snap_schedule": "daily", "snap_keep": 30, "snap_lock_days": 0}]
    with pytest.raises(HTTPException) as e:
        aa.propose(ADMIN, "snapshot_schedule", {"share": "Photos", "schedule": "daily"})
    assert "already" in e.value.detail                              # (no suggestion that changes nothing)


def test_proposal_single_use_and_own(st):
    p = aa.propose(ADMIN, "https_redirect", {})
    with pytest.raises(HTTPException):
        aa.take(p["id"], {"user": "someone-else", "admin": True})
    assert aa.take(p["id"], ADMIN)["action"] == "https_redirect"
    with pytest.raises(HTTPException):
        aa.take(p["id"], ADMIN)                                     # (used up)


def test_chat_offers_suggestions_to_admins_only(st, monkeypatch):
    monkeypatch.setattr(a, "models", lambda: ["qwen2.5:7b"])
    monkeypatch.setattr(a, "config", lambda: {"enabled": True, "model": "", "everyone": True})
    sent = []

    def fake(path, body=None, timeout=15):
        sent.append(body)
        if len(sent) == 1:
            return {"message": {"content": "", "tool_calls": [{"function": {"name": "propose_action", "arguments": json.dumps(
                {"action": "snapshot_schedule", "params": {"share": "Photos", "schedule": "daily"}, "why": "Photos has no snapshots"})}}]}}
        return {"message": {"content": "I've suggested daily snapshots for Photos."}}
    monkeypatch.setattr(a, "_ollama", fake)
    out = a.chat(a.Chat(messages=[a.Msg(role="user", content="am I protected?")]), ADMIN)
    assert [t["function"]["name"] for t in sent[0]["tools"]][-1] == "propose_action"
    assert "Confirm" in sent[0]["messages"][0]["content"]
    assert out["proposals"][0]["title"] == "Snapshots for Photos" and out["proposals"][0]["why"] == "Photos has no snapshots"
    assert "nothing has happened yet" in sent[1]["messages"][-1]["content"]
    sent.clear()
    out = a.chat(a.Chat(messages=[a.Msg(role="user", content="am I protected?")]), USER)
    assert "propose_action" not in [t["function"]["name"] for t in sent[0]["tools"]]
    assert "can't change settings" in sent[0]["messages"][0]["content"]
    # (a user's model asking for it anyway gets refused)
    assert "error" in a._propose(USER, {"action": "https_redirect"}, [])


def test_confirm_runs_as_the_admin_and_is_undoable(st, monkeypatch):
    (st / "ups.json").write_text(json.dumps({"enabled": False}))
    auth.SESSIONS["tok-aa"] = {"user": "chris", "exp": 9e12}
    app = FastAPI()
    app.include_router(sh.router)
    app.include_router(a.router)
    app.dependency_overrides[auth.require_admin] = lambda: ADMIN
    calls = []

    @app.put("/api/ups")
    def change(request: Request):
        calls.append(request.headers.get("authorization"))
        (st / "ups.json").write_text(json.dumps({"enabled": True}))
        return {"ok": True}

    @app.middleware("http")
    async def mw(request: Request, call_next):
        if not sh.wanted(request.method, request.url.path):
            return await call_next(request)
        sh.before_request()
        try:
            resp = await call_next(request)
            sh.after_request(request, resp.status_code)
            return resp
        finally:
            sh.done()

    state = {"on": False}

    def ups(p):
        if state["on"]:
            raise HTTPException(400, "the UPS is already on")
        return {"title": "Turn on the UPS", "changes": [{"what": "UPS", "from": "off", "to": "on"}], "undo": True}, [("PUT", "/api/ups", {})]
    monkeypatch.setitem(aa.ACTIONS, "ups_on", (ups, "test"))
    c = TestClient(app)
    sh.record("system", "")
    try:
        p = aa.propose(ADMIN, "ups_on", {})
        r = c.post(f"/api/assistant/actions/{p['id']}", headers={"Authorization": "Bearer tok-aa"})
        assert r.status_code == 200, r.text
        assert calls == ["Bearer tok-aa"]                           # (as the admin's own request)
        e = sh.entries()[-1]
        assert e["id"] == r.json()["history"] and e["user"] == "chris" and e["note"] == "suggested by the Assistant"
        assert e["via"] == "PUT /api/ups"
        assert c.post(f"/api/assistant/actions/{p['id']}", headers={"Authorization": "Bearer tok-aa"}).status_code == 404
        assert c.post(f"/api/assistant/undo/{r.json()['undo']}").json()["ok"]
        assert json.loads((st / "ups.json").read_text()) == {"enabled": False}
        # re-checked at Confirm: what was true when suggested may not be any more
        p = aa.propose(ADMIN, "ups_on", {})
        state["on"] = True
        r = c.post(f"/api/assistant/actions/{p['id']}", headers={"Authorization": "Bearer tok-aa"})
        assert r.status_code == 400 and "already on" in r.json()["detail"]
    finally:
        auth.SESSIONS.pop("tok-aa", None)
    assert aa.note_for({"x-cyn-assistant": "guess"}) == ""          # (only this process can label a change)
