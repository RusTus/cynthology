"""Talk with the Assistant: the browser records what you say, the Speech to text app (Whisper) writes it down, the
Assistant answers, and the Voice app (Kokoro) reads the answer out - all on this NAS. Nothing is kept: the recording
is passed straight to Whisper and the spoken answer straight back to the browser.

Without the Voice app the browser reads answers with a voice of its own computer (only ones it has locally - see
assistant.js), so the Voice app is optional; without the Speech to text app there is no talking, only typing.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import assistant
from .auth import current_user
from .capture import ASR_URL

router = APIRouter(prefix="/api/assistant/voice", tags=["assistant"])
KOKORO = os.environ.get("CYN_KOKORO", "http://127.0.0.1:8880")
MAX_AUDIO = 15 << 20                  # (about 15 minutes of compressed speech - one turn is seconds)
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # (on this NAS: never via a proxy)
# Kokoro's voices start with a letter for their language (af_heart: American English, ff_siwis: French)
KOKORO_LANG = {"en": "ab", "es": "e", "fr": "f", "hi": "h", "it": "i", "ja": "j", "pt": "p", "zh": "z"}
_voices: dict = {"at": 0.0, "list": []}


def _get(url: str, timeout: float = 3) -> bytes:
    with _opener.open(url, timeout=timeout) as r:
        return r.read(2_000_000)


def _up(url: str) -> bool:
    try:
        _get(url)
        return True
    except urllib.error.HTTPError:
        return True                    # (it answered)
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


def voices() -> list[str]:
    if time.time() - _voices["at"] < 60:
        return _voices["list"]
    try:
        v = [x["id"] if isinstance(x, dict) else str(x) for x in json.loads(_get(KOKORO + "/v1/audio/voices")).get("voices", [])]
    except (urllib.error.URLError, OSError, ValueError, TimeoutError, KeyError):
        v = []
    _voices.update(at=time.time(), list=sorted(v))
    return _voices["list"]


def voice_for(lang: str, wanted: str, available: list[str]) -> str:
    """The voice to read an answer in `lang` with (pure; unit tested): the chosen one if it speaks that language,
    else the first that does ("" if none: the browser reads it instead)."""
    prefixes = KOKORO_LANG.get((lang or "en")[:2].lower(), "")
    if not prefixes:
        return ""
    if wanted in available and wanted[:1] in prefixes:
        return wanted
    for pref in ("af_heart", "bf_emma"):
        if pref in available and pref[:1] in prefixes:
            return pref
    return next((v for v in available if v[:1] in prefixes), "")


def speakable(text: str) -> str:
    """An answer as it should be read out (pure; unit tested): no markdown marks, paths and links shortened."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\*\*|__|`|^#+\s*|^\s*[-*]\s+", "", text, flags=re.M)
    text = re.sub(r"https?://\S+", "the link on the screen", text)
    text = re.sub(r"(?:/[\w .()'-]+){3,}/([\w .()'-]+)", r"\1", text)            # /volume1/Docs/Tax/2025/x.pdf -> x.pdf
    return re.sub(r"[ \t]+", " ", text).strip()[:3000]


def _allowed(user: dict) -> None:
    c = assistant.config()
    if not c["enabled"] or not (c["everyone"] or user.get("admin")):
        raise HTTPException(403, "the assistant is switched off (Control Panel > Assistant)")


@router.get("")
def voice_status(user=Depends(current_user)):
    _allowed(user)
    v = voices()
    return {"hear": _up(ASR_URL + "/docs"), "speak": bool(v), "voices": v}


@router.post("/hear")
async def hear(request: Request, language: str = "", user=Depends(current_user)):
    """What was said (the recording goes to Whisper and nowhere else)."""
    _allowed(user)
    body = await request.body()
    if not body:
        raise HTTPException(400, "nothing was recorded")
    if len(body) > MAX_AUDIO:
        raise HTTPException(413, "that recording is too long")
    q = "/asr?encode=true&task=transcribe&output=json&vad_filter=true"
    if re.fullmatch(r"[a-z]{2,3}", language or ""):
        q += f"&language={language}"
    boundary = uuid.uuid4().hex
    data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"speech.webm\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + body + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(ASR_URL + q, data=data, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        import anyio
        raw = await anyio.to_thread.run_sync(lambda: _opener.open(req, timeout=300).read(2_000_000))
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise HTTPException(502, f"the Speech to text app didn't answer ({getattr(e, 'reason', e)}) - is it installed and running?")
    try:
        j = json.loads(raw)
        text, lang = (j.get("text") or "").strip(), (j.get("language") or "").lower()
    except ValueError:
        text, lang = raw.decode("utf-8", "replace").strip(), ""
    return {"text": text, "language": lang}


class Say(BaseModel):
    text: str = Field(..., min_length=1, max_length=20_000)
    language: str = Field("en", pattern=r"^[a-zA-Z-]{0,10}$")
    voice: str = Field("", max_length=60, pattern=r"^[a-z0-9_]*$")
    speed: float = Field(1.0, ge=0.5, le=2.0)


@router.post("/say")
def say(body: Say, user=Depends(current_user)):
    """The answer read out (mp3), by the Voice app on this NAS. 409: no voice for that language here."""
    _allowed(user)
    v = voice_for(body.language, body.voice, voices())
    if not v:
        raise HTTPException(409, "no voice on this NAS for that language")
    text = speakable(body.text)
    if not text:
        raise HTTPException(400, "nothing to say")
    req = urllib.request.Request(KOKORO + "/v1/audio/speech", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"model": "kokoro", "input": text, "voice": v, "response_format": "mp3",
                                                  "speed": body.speed}).encode())
    try:
        with _opener.open(req, timeout=300) as r:
            audio = r.read(50_000_000)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise HTTPException(502, f"the Voice app didn't answer ({getattr(e, 'reason', e)})")
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store", "X-Voice": v})
