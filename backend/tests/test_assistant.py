import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import assistant as a  # noqa: E402

USER = {"user": "alice", "admin": False}


def test_pick_model():
    assert a.pick_model(["llama3.1:8b", "qwen2.5:7b"], "llama3.1:8b") == "llama3.1:8b"
    assert a.pick_model(["mistral:7b", "qwen2.5:14b"], "gone:1b") == "qwen2.5:14b"
    assert a.pick_model(["phi3:mini"], "") == "phi3:mini"
    assert a.pick_model([], "x") == ""


def test_tools_respect_permissions(monkeypatch):
    from cynthology import files
    def resolve(user, path, write=False):
        raise HTTPException(403, "you don't have permission for this folder")
    monkeypatch.setattr(files, "resolve", resolve)
    assert a.run_tool(USER, "read_file", {"path": "Finance/salaries.xlsx"}) == {"error": "you don't have permission for this folder"}
    assert a.run_tool(USER, "list_folder", {"path": "Finance"})["error"]
    assert "unknown tool" in a.run_tool(USER, "delete_everything", {})["error"]


def test_chat_loop_runs_tools(monkeypatch):
    """The model asks for a tool, gets its result, then answers; the tool runs as the signed-in user."""
    monkeypatch.setattr(a, "models", lambda: ["qwen2.5:7b"])
    monkeypatch.setattr(a, "config", lambda: {"enabled": True, "model": "", "everyone": True})
    seen = {}
    monkeypatch.setattr(a, "run_tool", lambda user, name, args: seen.update(user=user["user"], name=name, args=args) or {"results": [{"path": "Docs/lease.pdf"}]})
    replies = iter([
        {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "search_files", "arguments": {"query": "lease"}}}]}},
        {"message": {"role": "assistant", "content": "Your lease is in Docs/lease.pdf."}},
    ])
    sent = []
    monkeypatch.setattr(a, "_ollama", lambda path, body=None, timeout=15: sent.append(body) or next(replies))
    out = a.chat(a.Chat(messages=[a.Msg(role="user", content="where is my lease?")]), USER)
    assert out["reply"] == "Your lease is in Docs/lease.pdf." and out["used"][0]["tool"] == "search_files"
    assert seen == {"user": "alice", "name": "search_files", "args": {"query": "lease"}}
    assert sent[1]["messages"][-1]["role"] == "tool" and "lease.pdf" in sent[1]["messages"][-1]["content"]
    assert sent[0]["messages"][0]["role"] == "system" and "can't change settings" in sent[0]["messages"][0]["content"]


def test_chat_off_and_no_model(monkeypatch):
    monkeypatch.setattr(a, "config", lambda: {"enabled": False, "model": "", "everyone": True})
    with pytest.raises(HTTPException) as e:
        a.chat(a.Chat(messages=[a.Msg(role="user", content="hi")]), USER)
    assert e.value.status_code == 403
    monkeypatch.setattr(a, "config", lambda: {"enabled": True, "model": "", "everyone": False})
    with pytest.raises(HTTPException):
        a.chat(a.Chat(messages=[a.Msg(role="user", content="hi")]), USER)            # (admins only)
    monkeypatch.setattr(a, "config", lambda: {"enabled": True, "model": "", "everyone": True})
    monkeypatch.setattr(a, "models", lambda: [])
    with pytest.raises(HTTPException) as e:
        a.chat(a.Chat(messages=[a.Msg(role="user", content="hi")]), USER)
    assert "Open WebUI" in e.value.detail


def test_status_tool_hides_admin_details(monkeypatch):
    from cynthology import health, storage
    monkeypatch.setattr(storage, "pools", lambda _=None: [{"label": "VOLUME1", "raid": "shr", "status": "healthy", "used": 1e12, "total": 4e12}])
    monkeypatch.setattr(health, "collect", lambda: {"x": {"level": "warning", "title": "t", "detail": "d"}})
    monkeypatch.setattr(storage, "list_disks", lambda: [])
    r = a._tool_status(USER)
    assert r["storage_pools"][0]["name"] == "VOLUME1" and "health_problems" not in r
    assert "health_problems" in a._tool_status({"user": "admin", "admin": True})
