"""Agent OS: one page for everything AI on the NAS.

- the AI apps (installed or not), the models in Ollama, and the skills an agent (Hermes) has learnt - the ring
- what the agents leave behind: new files in the shared folders "agent" (Hermes) and "automation" (n8n), and
  the pictures and videos made with Have fun - the "artifacts" inside the globe
- how busy the graphics card has been: a sample every 30 s (busy %, memory, which models were loaded), kept
  8 days in <state>/agentos.db, so "minutes the AI was thinking, per model" can be counted
- Home Assistant: with a long-lived access token from it (Profile > Security), the lights and switches it lets
  us see can be switched here, and a plain-words request goes to its Assist ("turn off the kitchen light").
  Home Assistant runs on the NAS's own network (host network), so it is reached at 127.0.0.1:8123.
"""
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import apps, assistant, hardware, photofun, shares as shares_mod, spk
from .auth import require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/agentos", tags=["agentos"])
DB = os.path.join(STATE_DIR, "agentos.db")
CONF = os.path.join(STATE_DIR, "agentos.json")
HA = os.environ.get("CYN_HA", "http://127.0.0.1:8123")
STEP = 30
KEEP = 8 * 86400
# the AI apps, in ring order: (catalog id, short name, what it is)
AI_APPS = [("openwebui", "Chat", "Open WebUI + Ollama: chat with the local AI"), ("hermes", "Hermes", "An agent that works in the folder \"agent\""),
           ("n8n", "Automations", "n8n: automations with AI blocks"),
           ("perplexica", "Search", "Perplexica: AI web search with sources"), ("openhands", "Coder", "OpenHands: writes and runs code in \"projects\""), ("homeassistant", "Home", "Home Assistant: the smart home"),
           ("comfyui", "Images", "ComfyUI: pictures and Have fun"), ("whisper", "Listen", "Speech to text"),
           ("kokoro", "Voice", "Text to speech"), ("paperless", "Documents", "Paperless-ngx: reads and files scans"),
           ("immich", "Photos AI", "Immich: photo search by what's in them"), ("frigate", "Cameras AI", "Frigate: spots people and cars")]
ARTIFACT_SHARES = [("agent", "Hermes"), ("automation", "n8n"), ("projects", "OpenHands")]
DOMAINS = ("light", "switch", "fan", "cover", "lock", "climate", "media_player", "scene", "script", "input_boolean")
_lock = threading.Lock()
_started = False


# ---------- usage sampling ----------

def connect(path: str = DB) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS gpu (ts INTEGER PRIMARY KEY, busy REAL, vram REAL, vram_total REAL, models TEXT)")
    return db


def _ollama(path: str, timeout: float = 3) -> dict:
    try:
        with urllib.request.urlopen(assistant.OLLAMA + path, timeout=timeout) as r:
            return json.load(r)
    except (urllib.error.URLError, OSError, ValueError):
        return {}


def loaded_models() -> list[dict]:
    if DEV:
        return [{"name": "qwen3:8b", "vram": 6_100_000_000, "size": 6_400_000_000}]
    return [{"name": m.get("name", ""), "vram": m.get("size_vram", 0), "size": m.get("size", 0)} for m in _ollama("/api/ps").get("models", [])]


def installed_models() -> list[dict]:
    if DEV:
        return [{"name": n, "size": s} for n, s in (("qwen3:8b", 5.2e9), ("qwen2.5:14b", 9e9), ("hermes-agent:latest", 5.2e9), ("minicpm-v:latest", 5.5e9))]
    return [{"name": m.get("name", ""), "size": m.get("size", 0)} for m in _ollama("/api/tags").get("models", [])]


def sample(db: sqlite3.Connection, now: int) -> None:
    cards = hardware.nvidia_live()
    models = [m["name"] for m in loaded_models()]
    if not cards and not models:
        return
    busy = max((c["busy"] or 0 for c in cards), default=None)
    db.execute("INSERT OR REPLACE INTO gpu VALUES (?, ?, ?, ?, ?)",
               (now, busy, sum(c["mem_used"] or 0 for c in cards), sum(c["mem_total"] or 0 for c in cards), json.dumps(models)))
    db.execute("DELETE FROM gpu WHERE ts < ?", (now - KEEP,))


def _loop() -> None:
    while True:
        try:
            with _lock:
                db = connect()
                with db:
                    sample(db, int(time.time()))
                db.close()
        except Exception as e:  # noqa: BLE001  (a dashboard must never take the web interface down)
            print("agentos:", e)
        time.sleep(STEP - (time.time() % STEP))


def start() -> None:
    global _started
    if _started or os.environ.get("CYN_NO_METRICS"):
        return
    _started = True
    threading.Thread(target=_loop, name="agentos", daemon=True).start()


def usage(db: sqlite3.Connection, now: int) -> dict:
    """The last 24 h in 15-minute steps (busy %, memory), and per model the minutes it was loaded while the card
    was working (over 10 % busy) - today and over 7 days. (A loaded model that isn't asked anything costs nothing.)"""
    step = 900
    start = (now - 86400) // step * step
    rows = db.execute("SELECT ts / ? * ? AS b, AVG(busy), AVG(vram), MAX(vram_total) FROM gpu WHERE ts >= ? GROUP BY b",
                      (step, step, start)).fetchall()
    have = {r[0]: r[1:] for r in rows}
    t = list(range(start, now // step * step + 1, step))
    day0 = now - (now % 86400)
    today, week, picture = {}, {}, [0.0, 0.0]
    for ts, busy, models in db.execute("SELECT ts, busy, models FROM gpu WHERE ts >= ?", (now - 7 * 86400,)):
        if (busy or 0) <= 10:
            continue
        ms = json.loads(models or "[]")
        if not ms:                                         # (busy without a language model: pictures, video, transcoding)
            picture[1] += STEP / 60
            if ts >= day0:
                picture[0] += STEP / 60
            continue
        for m in ms:
            week[m] = week.get(m, 0) + STEP / 60 / len(ms)
            if ts >= day0:
                today[m] = today.get(m, 0) + STEP / 60 / len(ms)
    by_model = sorted(({"model": m, "week": round(w, 1), "today": round(today.get(m, 0), 1)} for m, w in week.items()),
                      key=lambda x: -x["week"])
    return {"t": t, "step": step, "busy": [None if b not in have or have[b][0] is None else round(have[b][0], 1) for b in t],
            "vram": [None if b not in have else round(have[b][1] or 0) for b in t],
            "vram_total": max((v[2] or 0 for v in have.values()), default=0),
            "by_model": by_model, "other_minutes": {"today": round(picture[0], 1), "week": round(picture[1], 1)},
            "thinking_today": round(sum(today.values()), 1)}


# ---------- what's there ----------

def _share_dirs() -> dict[str, str]:
    return {s["name"]: s["path"] for s in shares_mod.load() if s.get("name") and s.get("path")}


def recent_files(root: str, share: str, source: str, limit: int = 40, depth: int = 4) -> list[dict]:
    """The newest files under a shared folder (hidden ones and symlinks skipped), newest first. (pure; tested)"""
    found = []

    def walk(d: str, rel: str, level: int):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            if e.name.startswith(".") or e.name in ("#recycle", "@eaDir"):
                continue
            try:
                if e.is_symlink():
                    continue
                if e.is_dir():
                    if level < depth:
                        walk(e.path, f"{rel}/{e.name}", level + 1)
                    continue
                st = e.stat()
            except OSError:
                continue
            found.append({"name": e.name, "path": f"/{share}{rel}/{e.name}", "size": st.st_size, "mtime": int(st.st_mtime), "source": source})
    walk(root, "", 1)
    found.sort(key=lambda f: -f["mtime"])
    return found[:limit]


def artifacts() -> list[dict]:
    out = []
    dirs = _share_dirs()
    for share, source in ARTIFACT_SHARES:
        if share in dirs and os.path.isdir(dirs[share]):
            out += recent_files(dirs[share], share, source)
    for j in list(photofun._jobs.values()):
        if j.get("state") == "done" and j.get("result") and j.get("kind") != "test":
            out.append({"name": os.path.basename(j["result"].rstrip("/")), "path": j["result"], "size": None,
                        "mtime": int(j.get("finished") or j.get("added") or 0), "source": "Have fun", "prompt": j.get("prompt")})
    if DEV and not out:
        now = int(time.time())
        out = [{"name": n, "path": f"/agent/{n}", "size": 2048 * (i + 1), "mtime": now - i * 1700, "source": s}
               for i, (n, s) in enumerate([("weekly-report.md", "Hermes"), ("invoices-sorted.csv", "n8n"), ("garden-plan.md", "Hermes"),
                                           ("Christmas 1994 - modern camera.png", "Have fun"), ("price-watch.json", "n8n"),
                                           ("notes/meeting-summary.md", "Hermes"), ("scans/receipt-0412.txt", "n8n")])]
    out.sort(key=lambda f: -f["mtime"])
    return out[:60]


def hermes_skills() -> list[str]:
    """The skills Hermes has (its data folder's skills/<name>/SKILL.md)."""
    if DEV:
        return ["web-research", "summarize-pdf", "plan-a-trip", "tidy-folder"]
    d = os.path.join(apps._app_dir("hermes"), "data", "skills")
    names = []
    try:
        for root, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            if "SKILL.md" in fs:
                names.append(os.path.basename(root))
            if len(names) >= 40:
                break
    except OSError:
        pass
    return sorted(names)


# the same app installed from a package source (DSM-style .spk) instead of as a container
PACKAGES = {"homeassistant": ("homeassistant", "home assistant"), "immich": ("immich",), "paperless": ("paperless", "paperless-ngx"),
            "ollama": ("ollama",)}


def package_for(app_id: str, pkgs: list[dict]) -> dict | None:
    """The installed package that is this app, by package name or display name. (pure; tested)"""
    want = PACKAGES.get(app_id, ())
    for p in pkgs:
        names = (p.get("package", "").lower(), (p.get("dname") or "").lower())
        if any(n == w or n.startswith(w + " ") for n in names for w in want):
            return p
    return None


def _from_packages(ring: list[dict]) -> None:
    try:
        pkgs = spk.installed_list()
    except Exception:  # noqa: BLE001  (a broken package folder must not blank the dashboard)
        return
    for a in ring:
        if a["installed"]:
            continue
        p = package_for(a["id"], pkgs)
        if p:
            u = p.get("url") or {}
            a.update(installed=True, running=bool(p.get("running")), via="package", port=u.get("port") or a["port"],
                     scheme=u.get("protocol") or a.get("scheme"), path=u.get("path") or a.get("path"))


@router.get("")
def overview(_=Depends(require_admin)):
    status = apps._compose_status()
    cat = apps.catalog()
    ring = []
    for app_id, short, what in AI_APPS:
        meta = cat.get(app_id)
        if not meta:
            continue
        v = apps._app_view(meta, status)
        ring.append({"kind": "app", "id": app_id, "name": short, "full": meta["name"], "what": what, "installed": v["installed"],
                     "running": v["running"], "port": v["port"], "scheme": v.get("scheme"), "path": v.get("path")})
    _from_packages(ring)
    with _lock:
        db = connect()
        try:
            use = usage(db, int(time.time()))
        finally:
            db.close()
    jobs = [photofun._public(j) for j in list(photofun._jobs.values()) if j.get("kind") != "test"]
    conf = _conf()
    return {"apps": ring, "models": installed_models(), "loaded": loaded_models(), "skills": hermes_skills(),
            "cards": hardware.nvidia_live(), "usage": use, "artifacts": artifacts(),
            "jobs": sorted(jobs, key=lambda j: -(j.get("added") or 0))[:8],
            "ha": {"linked": bool(conf.get("ha_token")), "installed": any(a["id"] == "homeassistant" and a["installed"] for a in ring)}}


# ---------- Home Assistant ----------

def _conf() -> dict:
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _ha(method: str, path: str, body: dict | None = None, timeout: float = 15):
    token = _conf().get("ha_token")
    if not token:
        raise HTTPException(409, "Link Home Assistant first (a long-lived access token from it).")
    req = urllib.request.Request(HA + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise HTTPException(409, "Home Assistant didn't accept the token - make a new one (Profile > Security) and link again.")
        raise HTTPException(502, f"Home Assistant answered {e.code}")
    except (urllib.error.URLError, OSError, ValueError):
        raise HTTPException(502, "Home Assistant isn't answering - is it running?")


class Token(BaseModel):
    token: str = Field("", max_length=600, pattern=r"^[A-Za-z0-9._\-]*$")


@router.put("/ha")
def link_ha(body: Token, _=Depends(require_admin)):
    conf = _conf()
    if not body.token:
        conf.pop("ha_token", None)
        write_json(CONF, conf)
        return {"linked": False}
    old = conf.get("ha_token")
    conf["ha_token"] = body.token
    write_json(CONF, conf)
    if not DEV:
        try:
            _ha("GET", "/api/")
        except HTTPException:
            if old:
                conf["ha_token"] = old
            else:
                conf.pop("ha_token", None)
            write_json(CONF, conf)
            raise
    return {"linked": True}


def pick_entities(states: list[dict], limit: int = 40) -> list[dict]:
    """The things worth a switch on the dashboard: lights, switches, locks, covers... (not hidden ones). (pure; tested)"""
    out = []
    for s in states:
        eid = s.get("entity_id", "")
        dom = eid.split(".", 1)[0]
        if dom not in DOMAINS or s.get("attributes", {}).get("hidden") or s.get("state") in ("unavailable",):
            continue
        out.append({"id": eid, "domain": dom, "name": s.get("attributes", {}).get("friendly_name") or eid, "state": s.get("state")})
    order = {d: i for i, d in enumerate(DOMAINS)}
    out.sort(key=lambda e: (order[e["domain"]], e["name"].lower()))
    return out[:limit]


DEV_HA = [{"entity_id": "light.kitchen", "state": "on", "attributes": {"friendly_name": "Kitchen light"}},
          {"entity_id": "light.porch", "state": "off", "attributes": {"friendly_name": "Porch light"}},
          {"entity_id": "switch.garage_heater", "state": "off", "attributes": {"friendly_name": "Garage heater"}},
          {"entity_id": "lock.back_door", "state": "locked", "attributes": {"friendly_name": "Back door"}},
          {"entity_id": "climate.living_room", "state": "heat", "attributes": {"friendly_name": "Living room"}}]


@router.get("/ha")
def ha_states(_=Depends(require_admin)):
    if DEV and _conf().get("ha_token"):
        return {"entities": pick_entities(DEV_HA)}
    return {"entities": pick_entities(_ha("GET", "/api/states"))}


class Toggle(BaseModel):
    entity_id: str = Field(pattern=r"^[a-z_]+\.[a-z0-9_]+$", max_length=120)


@router.post("/ha/toggle")
def ha_toggle(body: Toggle, _=Depends(require_admin)):
    dom = body.entity_id.split(".", 1)[0]
    if dom not in DOMAINS:
        raise HTTPException(400, "That can't be switched from here.")
    if DEV:
        return {"ok": True}
    if dom == "lock":
        st = _ha("GET", f"/api/states/{body.entity_id}").get("state")
        service = "lock/unlock" if st == "locked" else "lock/lock"
    elif dom in ("scene", "script"):
        service = f"{dom}/turn_on"
    elif dom == "cover":
        service = "cover/toggle"
    else:
        service = "homeassistant/toggle"
    _ha("POST", f"/api/services/{service}", {"entity_id": body.entity_id})
    return {"ok": True}


class Ask(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@router.post("/ha/ask")
def ha_ask(body: Ask, _=Depends(require_admin)):
    if DEV:
        return {"speech": f"(dev) Done: {body.text}"}
    r = _ha("POST", "/api/conversation/process", {"text": body.text}, timeout=90)
    speech = (((r.get("response") or {}).get("speech") or {}).get("plain") or {}).get("speech") or ""
    return {"speech": speech or "Done."}
