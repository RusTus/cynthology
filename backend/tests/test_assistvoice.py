import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import assistant, assistvoice as av  # noqa: E402
from cairnstone.auth import current_user  # noqa: E402

VOICES = ["af_heart", "am_michael", "bf_emma", "ef_dora", "ff_siwis"]


def test_which_voice():
    assert av.voice_for("en", "", VOICES) == "af_heart"
    assert av.voice_for("en", "bf_emma", VOICES) == "bf_emma"
    assert av.voice_for("fr", "bf_emma", VOICES) == "ff_siwis"           # (an English voice can't read French)
    assert av.voice_for("es", "", VOICES) == "ef_dora"
    assert av.voice_for("de", "", VOICES) == ""                           # no German voice: the browser reads it
    assert av.voice_for("", "", VOICES) == "af_heart" and av.voice_for("en", "", []) == ""


def test_what_is_read_out():
    s = av.speakable("**Storage** is fine.\n- Pool `volume1`: 40% used\nSee /volume1/Documents/Tax/2025/return.pdf or https://example.org/x")
    assert s == "Storage is fine.\nPool volume1: 40% used\nSee return.pdf or the link on the screen"
    assert av.speakable("```\ncode\n```") == ""


class Fake:
    def __init__(self):
        self.got = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, body, ctype="application/json"):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/docs":
                    return self._send(200, b"<html>", "text/html")
                if self.path == "/v1/audio/voices":
                    return self._send(200, {"voices": [{"id": v} for v in VOICES]})
                self._send(404, {})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.got.append((self.path, body))
                if self.path.startswith("/asr"):
                    return self._send(200, {"text": " Is my storage healthy? ", "language": "en", "segments": []})
                if self.path == "/v1/audio/speech":
                    return self._send(200, b"ID3 mp3 bytes", "audio/mpeg")
                self._send(404, {})

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


@pytest.fixture
def api(monkeypatch):
    f = Fake()
    monkeypatch.setattr(av, "ASR_URL", f.url)
    monkeypatch.setattr(av, "KOKORO", f.url)
    monkeypatch.setattr(av, "_voices", {"at": 0.0, "list": []})
    monkeypatch.setattr(assistant, "config", lambda: {"enabled": True, "model": "", "everyone": True})
    app = FastAPI()
    app.include_router(av.router)
    app.dependency_overrides[current_user] = lambda: {"user": "alice", "admin": False}
    yield TestClient(app), f
    f.srv.shutdown()


def test_hear_and_say(api):
    c, f = api
    st = c.get("/api/assistant/voice").json()
    assert st["hear"] and st["speak"] and "af_heart" in st["voices"]
    r = c.post("/api/assistant/voice/hear?language=en", content=b"\x1aE\xdf\xa3 webm audio")
    assert r.json() == {"text": "Is my storage healthy?", "language": "en"}
    path, body = f.got[-1]
    assert path.startswith("/asr?") and "language=en" in path and "output=json" in path and b"webm audio" in body
    assert c.post("/api/assistant/voice/hear?language=../x", content=b"x").status_code == 200
    assert "language=" not in f.got[-1][0]
    assert c.post("/api/assistant/voice/hear", content=b"").status_code == 400
    r = c.post("/api/assistant/voice/say", json={"text": "**All** good.", "language": "en", "voice": "bf_emma"})
    assert r.status_code == 200 and r.content == b"ID3 mp3 bytes" and r.headers["x-voice"] == "bf_emma"
    sent = json.loads(f.got[-1][1])
    assert sent["input"] == "All good." and sent["voice"] == "bf_emma" and sent["response_format"] == "mp3"
    assert c.post("/api/assistant/voice/say", json={"text": "Hallo", "language": "de"}).status_code == 409
    assert c.post("/api/assistant/voice/say", json={"text": "x", "voice": "../etc"}).status_code == 422


def test_nothing_installed_or_switched_off(api, monkeypatch):
    c, _f = api
    monkeypatch.setattr(av, "ASR_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(av, "KOKORO", "http://127.0.0.1:9")
    st = c.get("/api/assistant/voice").json()
    assert not st["hear"] and not st["speak"]
    assert c.post("/api/assistant/voice/hear", content=b"x").status_code == 502
    monkeypatch.setattr(assistant, "config", lambda: {"enabled": False, "model": "", "everyone": True})
    assert c.get("/api/assistant/voice").status_code == 403
