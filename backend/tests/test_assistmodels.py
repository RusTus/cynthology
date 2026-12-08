"""The AI model list: rated for this machine's card and memory, download with progress, delete - against a fake Ollama."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cynthology import assistant, assistmodels
from cynthology.auth import require_admin


def test_rating_for_a_12gb_card_and_46gb_of_memory():
    r = {n: assistmodels.rate(need, act, 12, 46) for n, _, need, act, *_ in assistmodels.LIBRARY}
    assert r["qwen2.5:14b"] == r["qwen2.5:7b"] == "card"
    assert r["qwen3:30b-a3b"] == r["gpt-oss:20b"] == "split"       # mixture of experts: still quick
    assert r["qwen3:32b"] == r["gemma3:27b"] == "slow"
    assert r["llama3.3:70b"] == "no"


def test_rating_without_a_card_and_with_a_big_card():
    no_card = {n: assistmodels.rate(need, act, 0, 16) for n, _, need, act, *_ in assistmodels.LIBRARY}
    assert no_card["qwen2.5:3b"] == no_card["qwen2.5:7b"] == "slow" and no_card["qwen2.5:14b"] == "no"
    big = {n: assistmodels.rate(need, act, 24, 64) for n, _, need, act, *_ in assistmodels.LIBRARY}
    assert big["qwen3:32b"] == big["qwen3:30b-a3b"] == "card"


def test_every_model_has_a_use_a_maker_and_tasks_point_at_listed_models():
    for n, *_ in assistmodels.LIBRARY:
        assert assistmodels.USES[n] and assistmodels.maker(n), n
    assert all(m in assistmodels.NAMES for _, ms in assistmodels.TASKS for m in ms)
    assert "ChatGPT" in assistmodels.maker("gpt-oss:20b") and "Gemini" in assistmodels.maker("gemma3:12b")


@pytest.fixture
def fake(monkeypatch):
    models = {"qwen2.5:7b": 4_700_000_000, "llava:7b": 4_700_000_000}
    seen = []

    class H(BaseHTTPRequestHandler):
        def _json(self, body):
            b = json.dumps(body).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            self._json({"models": [{"name": n, "size": z} for n, z in models.items()]} if self.path == "/api/tags" else {"version": "1"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            self.send_response(200); self.end_headers()
            for done in (0, 500, 1000):
                self.wfile.write((json.dumps({"status": "pulling", "total": 1000, "completed": done}) + "\n").encode())
            models[body["model"]] = 1000
            self.wfile.write(b'{"status":"success"}\n')

        def do_DELETE(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            models.pop(body["model"], None)
            self._json({})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(assistant, "OLLAMA", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setattr(assistmodels, "card_memory_gb", lambda: 12.0)
    monkeypatch.setattr(assistmodels, "_pulls", {})
    app = FastAPI()
    app.include_router(assistmodels.router)
    app.dependency_overrides[require_admin] = lambda: {"user": "admin", "admin": True}
    yield TestClient(app), models, seen
    srv.shutdown()


def test_list_download_and_delete(fake):
    c, models, seen = fake
    d = c.get("/api/assistant/library").json()
    rows = {m["name"]: m for m in d["models"]}
    assert d["card_gb"] == 12.0 and rows["qwen2.5:7b"]["installed"] and not rows["qwen2.5:14b"]["installed"]
    assert [o["name"] for o in d["others"]] == ["llava:7b"]                   # downloaded elsewhere: still listed
    assert next(x for x in d["tasks"] if "photo" in x["task"])["model"] == "gemma3:12b"

    assert c.post("/api/assistant/library/pull", json={"name": "qwen2.5:14b"}).json()["ok"]
    for _ in range(100):
        p = c.get("/api/assistant/library").json()["pulls"].get("qwen2.5:14b")
        if p and not p["running"]:
            break
        threading.Event().wait(0.05)
    assert p["finished"] and p["done"] == p["total"] == 1000 and not p["error"]
    assert seen[-1] == {"model": "qwen2.5:14b", "stream": True}
    assert c.delete("/api/assistant/library/llava:7b").json()["ok"] and "llava:7b" not in models
    assert c.delete("/api/assistant/library/nope:1b").status_code == 404


def test_pull_rejects_odd_names(fake):
    c, _, _ = fake
    assert c.post("/api/assistant/library/pull", json={"name": "../etc; rm -rf /"}).status_code == 422


def test_every_model_has_a_rating():
    from cynthology import assistmodels as am
    for m in am.LIBRARY:
        assert 1 <= am.SCORES[m[0]] <= 5, m[0]
    assert set(am.SCORES) == am.NAMES
