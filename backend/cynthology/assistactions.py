"""Assistant actions: the assistant may *propose* a change - it never makes one. A proposal is checked here,
shown in the chat as a card (what changes, from what to what), and happens only when the administrator clicks
Confirm. Then it runs as that administrator's own request through the same API the Control Panel uses (same
checks, same permissions), so Settings History records it - "suggested by the Assistant" - and one click undoes it.

Only a short, fixed list of actions exists, each picked because it is safe to suggest: protective settings
(snapshots, the ransomware shield, HTTPS, drive sleep) and harmless one-off jobs (a backup now, a fire drill, a
drive self-test, a data scrub). Nothing here deletes, formats, shares or opens anything.
"""
import json
import secrets
import threading
import time

from fastapi import HTTPException

# requests sent on the administrator's behalf carry this, so Settings History can say who suggested them
INTERNAL_KEY = secrets.token_hex(16)
TTL = 30 * 60
_PROPOSALS: dict[str, dict] = {}
_DONE: dict[str, dict] = {}              # confirmed suggestions that can be undone from the chat (until a restart)
_LOCK = threading.Lock()


def _share(name: str) -> dict:
    from . import shares
    s = next((x for x in shares.load() if x["name"] == name and not x.get("usb")), None)
    if not s:
        raise HTTPException(400, f"there is no shared folder '{name}'")
    return s


def _task(name: str) -> dict:
    from . import backup
    ts = backup.load_tasks()
    t = next((x for x in ts if x["id"] == name), None) or next((x for x in ts if x["name"].lower() == name.lower()), None)
    if not t:
        raise HTTPException(400, f"there is no backup task '{name}' (tasks: {', '.join(x['name'] for x in ts) or 'none'})")
    return t


def _snap_text(schedule: str, keep: int, lock: int) -> str:
    if schedule == "off":
        return "off"
    return f"{schedule}, keep {keep or 'all'}" + (f", locked {lock} days" if lock else "")


# ---------- the actions: check -> preview, and the request that carries them out ----------

def _snapshots(p: dict):
    s = _share(str(p.get("share", "")))
    sched = str(p.get("schedule", "daily"))
    if sched not in ("hourly", "daily", "weekly"):
        raise HTTPException(400, "schedule must be hourly, daily or weekly")
    keep = int(p.get("keep", {"hourly": 48, "daily": 30, "weekly": 12}[sched]))
    lock = int(p.get("lock_days", 0))
    if not 1 <= keep <= 1000 or not 0 <= lock <= 30:
        raise HTTPException(400, "keep 1-1000 snapshots, lock 0-30 days")
    if s.get("encrypted"):
        raise HTTPException(400, f"{s['name']} is encrypted - its snapshots are set on its own page")
    old = {"schedule": s.get("snap_schedule") or "off", "keep": int(s.get("snap_keep") or 0), "lock_days": int(s.get("snap_lock_days") or 0)}
    if old == {"schedule": sched, "keep": keep, "lock_days": lock}:
        raise HTTPException(400, f"{s['name']} already takes snapshots that way")
    before = _snap_text(old["schedule"], old["keep"], old["lock_days"])
    # (shared folders aren't undone from Settings History - the earlier policy is put back instead)
    return ({"title": f"Snapshots for {s['name']}", "changes": [{"what": f"Snapshots of {s['name']}", "from": before,
                                                                    "to": _snap_text(sched, keep, lock)}], "undo": True,
             "inverse": [("PUT", f"/api/snapshots/{s['name']}", old)]},
            [("PUT", f"/api/snapshots/{s['name']}", {"schedule": sched, "keep": keep, "lock_days": lock})])


def _shield(p: dict):
    from . import shield
    cfg = shield.load()
    want = [str(x) for x in (p.get("shares") or [])]
    for n in want:
        _share(n)
    if cfg.get("enabled") and (not cfg.get("shares") or all(n in cfg["shares"] for n in want)):
        raise HTTPException(400, "the ransomware shield already watches " + (", ".join(want) if want else "every shared folder"))
    new = {**cfg, "enabled": True,
           "shares": [] if not want else sorted(set((cfg.get("shares") or []) if cfg.get("enabled") else []) | set(want))}
    show = lambda c: ("watching " + (", ".join(c["shares"]) if c.get("shares") else "every shared folder")) if c.get("enabled") else "off"
    return ({"title": "Turn on the ransomware shield", "changes": [{"what": "Ransomware shield", "from": show(cfg), "to": show(new)}],
             "undo": True}, [("PUT", "/api/shield", new)])


def _https(p: dict):
    from . import settings
    if settings.get_all()["https_redirect"]:
        raise HTTPException(400, "HTTP is already redirected to HTTPS")
    return ({"title": "Always use HTTPS", "changes": [{"what": "Redirect HTTP to HTTPS", "from": "off", "to": "on"}], "undo": True},
            [("PUT", "/api/security", {"https_redirect": True})])


def _sleep(p: dict):
    from . import hardware
    m = int(p.get("minutes", 20))
    if not (m == 0 or 10 <= m <= 600):
        raise HTTPException(400, "drive sleep: 0 (never) or 10-600 minutes")
    cfg = hardware.load()
    if int(cfg.get("hibernate_minutes") or 0) == m:
        raise HTTPException(400, "drive sleep is already set that way")
    show = lambda v: f"after {v} minutes idle" if v else "never"
    body = {"hibernate_minutes": m, "schedule": cfg.get("schedule", []), "wol": cfg.get("wol", [])}
    return ({"title": "Let idle drives sleep" if m else "Keep drives spinning",
             "changes": [{"what": "Drive hibernation", "from": show(int(cfg.get("hibernate_minutes") or 0)), "to": show(m)}],
             "undo": True}, [("PUT", "/api/hardware", body)])


def _backup_now(p: dict):
    t = _task(str(p.get("task", "")))
    return ({"title": f"Run backup '{t['name']}' now", "changes": [{"what": "Backup", "from": "", "to": f"start '{t['name']}' now"}],
             "undo": False}, [("POST", f"/api/backup/{t['id']}/run", {})])


def _drill(p: dict):
    t = _task(str(p.get("task", "")))
    return ({"title": f"Fire drill for '{t['name']}'", "changes": [{"what": "Fire drill", "from": "",
                                                                      "to": f"restore a sample of '{t['name']}' and check it"}],
             "undo": False}, [("POST", f"/api/backup/{t['id']}/drill", {})])


def _smart(p: dict):
    from . import storage
    name = str(p.get("drive", ""))
    test = str(p.get("test", "short"))
    if test not in ("short", "long"):
        raise HTTPException(400, "test is short or long")
    d = next((x for x in storage.list_disks() if x["name"] == name), None)
    if not d:
        raise HTTPException(400, f"there is no drive '{name}' (drives: {', '.join(x['name'] for x in storage.list_disks())})")
    return ({"title": f"Self-test drive {name}", "changes": [{"what": f"{name} ({d.get('model') or 'drive'})", "from": "",
                                                               "to": f"{test} self-test ({'about 2 minutes' if test == 'short' else 'several hours'})"}],
             "undo": False}, [("POST", f"/api/storage/disks/{name}/smart-test", {"test": test})])


def _scrub(p: dict):
    from . import storage
    want = str(p.get("pool", ""))
    pools = storage.load_pools()
    pool = next((x for x in pools if str(x["id"]) == want or (x.get("label") or "").lower() == want.lower()), None)
    if not pool:
        raise HTTPException(400, f"there is no storage pool '{want}' (pools: {', '.join(x.get('label') or str(x['id']) for x in pools)})")
    label = pool.get("label") or f"pool {pool['id']}"
    return ({"title": f"Data scrub of {label}", "changes": [{"what": label, "from": "",
                                                             "to": "read every block and repair bad copies (runs in the background)"}],
             "undo": False}, [("POST", f"/api/storage/pools/{pool['id']}/scrub", {})])


ACTIONS = {
    "snapshot_schedule": (_snapshots, "Take snapshots of a shared folder on a schedule. params: share, schedule (hourly|daily|weekly), keep (number), lock_days (0-30, locked snapshots can't be deleted)"),
    "ransomware_shield": (_shield, "Turn on the ransomware shield. params: shares (list of shared folder names; empty = all)"),
    "https_redirect": (_https, "Redirect plain HTTP to HTTPS for the web interface. params: none"),
    "drive_sleep": (_sleep, "Let drives sleep when idle. params: minutes (0 = never, else 10-600)"),
    "backup_now": (_backup_now, "Start a backup task now. params: task (its name)"),
    "fire_drill": (_drill, "Restore a sample of a backup task and check it. params: task (its name)"),
    "drive_self_test": (_smart, "Start a SMART self-test of a drive. params: drive (e.g. sda), test (short|long)"),
    "data_scrub": (_scrub, "Check a storage pool's data and repair bad copies. params: pool (its name)"),
}

TOOL = {"type": "function", "function": {
    "name": "propose_action",
    "description": "Propose ONE change for the administrator to confirm with a button - it does NOT happen unless they click "
                   "Confirm. Only these actions exist:\n" + "\n".join(f"- {k}: {v[1]}" for k, v in ACTIONS.items()),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "params": {"type": "object", "description": "the action's parameters"},
        "why": {"type": "string", "description": "one sentence: why this helps"}},
        "required": ["action"]}}}


def propose(user: dict, action: str, params: dict, why: str = "") -> dict:
    """Check a proposal and keep it for the user to confirm. Raises HTTPException with a reason the model can use."""
    if not user.get("admin"):
        raise HTTPException(403, "only administrators can be offered changes")
    if action not in ACTIONS:
        raise HTTPException(400, f"unknown action - available: {', '.join(ACTIONS)}")
    try:
        preview, _req = ACTIONS[action][0](params if isinstance(params, dict) else {})
    except (TypeError, ValueError):
        raise HTTPException(400, "bad parameters")
    pid = secrets.token_urlsafe(9)
    now = time.time()
    with _LOCK:
        for k in [k for k, v in _PROPOSALS.items() if v["expires"] < now]:
            del _PROPOSALS[k]
        _PROPOSALS[pid] = {"user": user["user"], "action": action, "params": params, "expires": now + TTL}
    return {"id": pid, "action": action, "why": str(why)[:300], **{k: v for k, v in preview.items() if k != "inverse"}}


def take(pid: str, user: dict) -> dict:
    with _LOCK:
        p = _PROPOSALS.get(pid)
        if not p or p["user"] != user["user"] or p["expires"] < time.time():
            raise HTTPException(404, "this suggestion has expired - ask again")
        del _PROPOSALS[pid]                   # (single use)
    return p


# the settings file each undoable action changes: its Undo puts back only that (a Settings History entry can hold
# other changes made at the same moment, by someone else)
FILES = {"ransomware_shield": ["shield.json"], "https_redirect": ["settings.json"], "drive_sleep": ["hardware.json"]}


def remember(user: dict, title: str, inverse: list | None, history: str | None, files: list[str] | None = None) -> str | None:
    if not inverse and not history:
        return None
    uid = secrets.token_urlsafe(9)
    with _LOCK:
        _DONE[uid] = {"user": user["user"], "title": title, "inverse": inverse, "history": history, "files": files,
                      "time": time.time()}
        for k in sorted(_DONE, key=lambda k: _DONE[k]["time"])[:-200]:
            del _DONE[k]
    return uid


def take_done(uid: str, user: dict) -> dict:
    with _LOCK:
        d = _DONE.get(uid)
        if not d or d["user"] != user["user"]:
            raise HTTPException(404, "this can't be undone from here any more - use Control Panel > Settings History")
        del _DONE[uid]
    return d


def plan(p: dict) -> tuple[dict, list]:
    """Re-check against the NAS as it is now (it may have changed since the suggestion)."""
    return ACTIONS[p["action"]][0](p["params"] if isinstance(p["params"], dict) else {})


async def call(app, method: str, path: str, body: dict, auth: str) -> tuple[int, dict]:
    """One request through the whole application (middleware, authentication, checks), in-process."""
    data = json.dumps(body).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "server": ("127.0.0.1", 5001), "client": ("127.0.0.1", 0),
             "headers": [(b"host", b"localhost"), (b"content-type", b"application/json"),
                         (b"content-length", str(len(data)).encode()), (b"authorization", auth.encode()),
                         (b"x-cyn-assistant", INTERNAL_KEY.encode())]}
    sent = [False]
    out = {"status": 500, "body": b""}

    async def receive():
        if sent[0]:
            return {"type": "http.disconnect"}
        sent[0] = True
        return {"type": "http.request", "body": data, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app(scope, receive, send)
    try:
        res = json.loads(out["body"] or b"{}")
    except ValueError:
        res = {}
    return out["status"], res if isinstance(res, dict) else {"result": res}


def note_for(headers) -> str:
    got = headers.get("x-cyn-assistant", "").encode("utf-8", "surrogateescape")
    return "suggested by the Assistant" if secrets.compare_digest(got, INTERNAL_KEY.encode()) else ""

