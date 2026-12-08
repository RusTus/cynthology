"""Settings history: every change to the NAS's settings is recorded - who, when, through which page, and what
exactly changed (field by field) - and most can be undone with one click.

How: the settings live in small files in the state folder (firewall.json, notify.json, ...). Around each changing
request (POST/PUT/PATCH/DELETE to /api/) the files are compared with the last recorded copy; a difference becomes
an entry with the old and new copy kept (content-addressed, root only, like the files themselves). Changes made
outside the web interface (the command line, a background job) are picked up the same way and shown as "system".

Undo writes the old copies back and makes the services follow (the same re-apply steps a configuration restore
uses). The undo is itself an entry, so it can be undone too. Shared folders and network settings are shown but are
changed back on their own pages: those touch disks and the network itself, where a blind file restore isn't safe.
"""
import hashlib
import json
import os
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_atomic

router = APIRouter(prefix="/api/settings-history", tags=["settings-history"])
DIR = os.path.join(STATE_DIR, "settings-history")
BLOBS = os.path.join(DIR, "blobs")
INDEX = os.path.join(DIR, "index.json")          # file -> hash of the last recorded copy
LOG = os.path.join(DIR, "log.jsonl")             # one entry per line, oldest first
KEEP_ENTRIES = 1000
KEEP_DAYS = 400
MAX_FILE = 2_000_000

# file (relative to the state folder) -> the page it belongs to
AREAS = {
    "settings.json": "General settings", "notify.json": "Notifications", "smtp.json": "Notifications (email)",
    "ddns.json": "External Access (DDNS)", "fileservices.json": "File Services", "vpn.json": "VPN Server",
    "vpnclient.json": "VPN Client", "ups.json": "UPS", "webstation.json": "Web Station", "firewall.json": "Firewall",
    "package-sources.json": "Package sources", "usb.json": "External devices", "tasks/tasks.json": "Task Scheduler",
    "gitserver.json": "Git Server", "m365/tenant.json": "Microsoft 365 Backup", "vmware/config.json": "VMware Backup",
    "pbs/config.json": "Proxmox Backup Server", "shares.json": "Shared Folders", "network.json": "Network",
    "auto-update.json": "Update", "directory.json": "Domain/LDAP", "hardware.json": "Hardware & Power",
    "privileges.json": "Application Privileges", "remote.json": "Remote access", "san.json": "SAN Manager",
    "search.json": "Indexing Service", "photos.json": "Photos", "dav.json": "Calendar & Contacts", "ncsync.json": "Sync",
    "vm-protection.json": "Virtual Machines (protection)", "pkgweb.json": "Package Center", "profiles.json": "Profiles",
    "mariadb10.json": "MariaDB", "libvirt-guests": "Virtual Machines (settings)", "shield.json": "Ransomware Shield",
    "protection-exempt.json": "Protection overview", "logforward.json": "Log Center (send logs)", "wall.json": "Wall display",
    "livetv.json": "Live TV",
}
DIRS = {"backup": "Backup", "repl": "Replication", "vault": "Backup Vault", "antivirus": "Antivirus", "mail": "Mail Server",
        "surveillance": "Surveillance", "cloudsync": "Cloud Sync", "pcbackup": "Active Backup for PCs", "downloads": "Download Station"}
# shown, but changed back on their own page
NO_UNDO = {"shares.json": "shared folders are created and removed on disk - change them back in Control Panel > Shared Folder",
           "network.json": "network changes need the network's own safety check - change them back in Control Panel > Network"}
SECRET = re.compile(r"pass|secret|token|psk|private|community|apikey|api_key|credential|otp|seed|webhook|(^|_)key$|(^|_)url$", re.I)

_LOCK = threading.RLock()


def watched() -> list[str]:
    out = [f for f in AREAS if os.path.isfile(os.path.join(STATE_DIR, f))]
    for d in DIRS:
        base = os.path.join(STATE_DIR, d)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for name in sorted(os.listdir(base)):
            p = os.path.join(base, name)
            if name.endswith(".json") and not name.startswith(".") and os.path.isfile(p) and not os.path.islink(p) \
                    and not _volatile(name):
                out.append(f"{d}/{name}")
    return out


def _volatile(name: str) -> bool:
    """Files in the watched folders that are run state, not settings."""
    return bool(re.search(r"status|state|progress|last|history|cache|result|log|job|run|seen|stats", name))


def area(rel: str) -> str:
    return AREAS.get(rel) or DIRS.get(rel.split("/")[0], rel)


# settings.json holds many pages' settings: name the page from the keys that changed
SETTING_KEYS = {"index_window": "Indexing Service", "tls_profile": "Security", "idle_logout_minutes": "Security",
                "enforce_": "Security", "assistant": "Assistant", "portal": "Login Portal", "https_redirect": "Login Portal",
                "http_port": "Login Portal", "https_port": "Login Portal", "snmp": "SNMP", "password_policy": "Users & Groups",
                "ntp_server": "General", "default_lang": "General", "auto_update": "Update", "pkg_auto_update": "Package Center",
                "scrub_schedule": "Storage Manager", "smart_tests": "Storage Manager", "digest": "Notifications", "smb_fast_sync": "File Services"}


def change_areas(c: dict) -> list[str]:
    if c["file"] != "settings.json":
        return [area(c["file"])]
    try:
        a = json.loads(blob(c["before"]) or b"{}")
        b = json.loads(blob(c["after"]) or b"{}")
    except ValueError:
        return [area(c["file"])]
    keys = [k for k in set(a) | set(b) if a.get(k) != b.get(k)]
    out = {next((v for p, v in SETTING_KEYS.items() if k == p or (p.endswith("_") and k.startswith(p))), "General settings")
           for k in keys}
    return sorted(out) or [area(c["file"])]


def _write_bytes(path: str, data: bytes) -> None:
    """Atomic replace; an existing file keeps its owner and mode, a new one is root-only."""
    tmp = f"{path}.{os.urandom(6).hex()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            st = os.stat(path)
            os.fchown(fd, st.st_uid, st.st_gid)
            os.fchmod(fd, st.st_mode & 0o7777)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _store(data: bytes) -> str:
    h = _hash(data)
    p = os.path.join(BLOBS, h)
    if not os.path.exists(p):
        os.makedirs(BLOBS, mode=0o700, exist_ok=True)
        _write_bytes(p, data)
    return h


def blob(h: str | None) -> bytes | None:
    if not h:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", h):
        return None
    try:
        with open(os.path.join(BLOBS, h), "rb") as f:
            return f.read()
    except OSError:
        return None


def _index() -> dict:
    try:
        with open(INDEX) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _read(rel: str) -> bytes | None:
    p = os.path.join(STATE_DIR, rel)
    try:
        if os.path.islink(p) or os.path.getsize(p) > MAX_FILE:
            return None
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def entries() -> list[dict]:
    out = []
    try:
        with open(LOG) as f:
            for x in f:
                try:
                    if x.strip():
                        out.append(json.loads(x))
                except ValueError:        # (a line torn by a full disk or power loss: the rest still counts)
                    continue
    except OSError:
        pass
    return out


def _append(entry: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(entry) + "\n")


def record(user: str, via: str, note: str = "") -> dict | None:
    """Compare the settings files with the last recorded copies; record what changed. The first call only takes
    the starting point."""
    with _LOCK:
        idx = _index()
        first = not idx
        now = {}
        for rel in watched():
            data = _read(rel)
            if data is not None:
                now[rel] = data
        changes = []
        for rel in sorted(set(idx) | set(now)):
            new = now.get(rel)
            newh = _hash(new) if new is not None else None
            if idx.get(rel) == newh:
                continue
            if new is not None:
                _store(new)
            changes.append({"file": rel, "before": idx.get(rel), "after": newh})
        if not changes:
            return None
        os.makedirs(DIR, mode=0o700, exist_ok=True)
        _write_bytes(INDEX, json.dumps({r: _hash(d) for r, d in now.items()}).encode())
        if first:
            return None
        entry = {"id": f"{int(time.time() * 1000):x}{os.urandom(2).hex()}", "time": int(time.time()), "user": user,
                 "via": via, "note": note, "changes": changes}
        _append(entry)
        _prune()
        return entry


def _prune() -> None:
    es = entries()
    cut = time.time() - KEEP_DAYS * 86400
    keep = [e for e in es if e["time"] >= cut][-KEEP_ENTRIES:]
    if len(keep) == len(es):
        return
    _write_bytes(LOG, "".join(json.dumps(e) + "\n" for e in keep).encode())
    used = set(_index().values()) | {h for e in keep for c in e["changes"] for h in (c["before"], c["after"]) if h}
    for name in os.listdir(BLOBS):
        if name not in used:
            try:
                os.remove(os.path.join(BLOBS, name))
            except OSError:
                pass


# ---------- what changed ----------

def _flat(v, prefix: str = "", out: dict | None = None) -> dict:
    out = {} if out is None else out
    if isinstance(v, dict) and v:
        for k, x in v.items():
            _flat(x, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(v, list) and v and any(isinstance(x, (dict, list)) for x in v):
        for i, x in enumerate(v):
            key = (x.get("name") or x.get("id")) if isinstance(x, dict) else None
            _flat(x, f"{prefix}[{key if isinstance(key, str) and key else i}]", out)
    else:
        out[prefix] = v
    return out


def _show(path: str, v):
    if v is None:
        return None
    leaf = path.rsplit(".", 1)[-1]
    if SECRET.search(leaf) and v not in ("", None, [], {}) and not isinstance(v, bool):
        return "••••••"
    return v


def diff(before: bytes | None, after: bytes | None) -> list[dict]:
    """Field by field: [{field, before, after}] - secrets shown as dots (pure; unit tested)."""
    try:
        a = json.loads(before) if before else {}
        b = json.loads(after) if after else {}
    except ValueError:
        return [{"field": "(file)", "before": "previous version" if before else None, "after": "new version" if after else None}]
    fa, fb = _flat(a), _flat(b)
    for f in (fa, fb):                     # (a file that didn't exist yet: nothing, not an empty "value")
        if f.get("") in ({}, []):
            f.pop("")
    out = []
    for k in sorted(set(fa) | set(fb)):
        if fa.get(k, ...) != fb.get(k, ...):
            out.append({"field": k or "(value)", "before": _show(k, fa.get(k)), "after": _show(k, fb.get(k))})
    return out


def describe(e: dict) -> dict:
    ch = []
    for c in e["changes"]:
        rows = diff(blob(c["before"]), blob(c["after"]))
        ch.append({"file": c["file"], "area": ", ".join(change_areas(c)), "rows": rows[:200], "more": max(0, len(rows) - 200),
                   "created": c["before"] is None, "removed": c["after"] is None, "no_undo": NO_UNDO.get(c["file"], "")})
    return {k: e[k] for k in ("id", "time", "user", "via", "note")} | {"changes": ch,
                                                                         "areas": sorted({a for c in e["changes"] for a in change_areas(c)})}


# ---------- undo ----------

_MISSING = object()


def revert(before, after, current):
    """(value, replaced): `current` with what the change from `before` to `after` did taken back - only the
    fields it changed; fields changed later by others stay as they are now (pure; unit tested). A field this
    change set and that was changed again since is put back too (replaced = True): undo means "as before"."""
    if before == after:
        return current, False
    if isinstance(before, dict) and isinstance(after, dict) and isinstance(current, dict):
        out, replaced = dict(current), False
        for k in list(before) + [k for k in after if k not in before]:
            b, a, c = before.get(k, _MISSING), after.get(k, _MISSING), current.get(k, _MISSING)
            if b == a:
                continue
            if isinstance(b, dict) and isinstance(a, dict) and isinstance(c, dict):
                v, r = revert(b, a, c)
            else:
                v, r = b, c != a
            if v is _MISSING:
                out.pop(k, None)
            else:
                out[k] = v
            replaced = replaced or r
        return out, replaced
    return before, current != after                 # (lists, values: as a whole)


def undo_bytes(before: bytes | None, after: bytes | None, current: bytes | None, unchanged: bool) -> tuple[bytes | None, bool]:
    """What to write back for one file, and whether later changes to the same settings were replaced."""
    if unchanged or before is None or after is None or current is None:
        return before, not unchanged
    try:
        b, a, c = json.loads(before), json.loads(after), json.loads(current)
    except ValueError:
        return before, True
    v, replaced = revert(b, a, c)
    if v == b:
        return before, replaced
    return json.dumps(v, indent=1).encode(), replaced


def _read_current(rel: str) -> bytes | None:
    try:
        with open(os.path.join(STATE_DIR, rel), "rb") as f:
            return f.read()
    except OSError:
        return None


def _write_back(rel: str, data: bytes | None) -> None:
    p = os.path.join(STATE_DIR, rel)
    if data is None:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    _write_bytes(p, data)


def _json(data: bytes | None):
    try:
        return json.loads(data) if data else None
    except ValueError:
        return None


def _reapply(files: list[str], report: list[str], prior: dict | None = None) -> None:
    """Make the services follow the settings an undo has just put back. prior: file -> its bytes before the undo."""
    from . import configbackup
    prior = prior or {}

    def step(label, fn):
        try:
            fn()
            return True
        except Exception as e:  # noqa: BLE001  (one service failing must not stop the others)
            report.append(f"{label}: {getattr(e, 'detail', e)}")
            return False
    if "firewall.json" in files:
        from . import firewall

        def fw():
            cfg = firewall.load()
            text = firewall.render(cfg) if firewall.needed(cfg) else None
            firewall._load_rules(text)
            if text is None and os.path.exists(firewall.NFT):
                os.remove(firewall.NFT)
            elif text:
                write_atomic(firewall.NFT, text)
        if step("firewall", fw):
            report.append("firewall rules applied")
    if "vpnclient.json" in files:
        from . import vpnclient
        if step("VPN client", lambda: vpnclient.apply(vpnclient.load())):
            report.append("VPN client applied")
    if "hardware.json" in files and not DEV:
        from . import hardware
        for label, fn in (("drive hibernation", hardware.apply_hibernation), ("power schedule", hardware.apply_schedule),
                          ("Wake-on-LAN", hardware.apply_wol)):
            step(label, lambda fn=fn: fn(hardware.load()))
    if "wall.json" in files:
        from . import wall
        if step("wall display", wall.start):
            report.append("wall display " + ("restarted" if wall.load()["enabled"] else "stopped"))
    if "logforward.json" in files:
        from . import logfwd
        if step("log forwarding", lambda: logfwd._service(logfwd.load()["enabled"])):
            report.append("log forwarding " + ("restarted" if logfwd.load()["enabled"] else "stopped"))
    if "privileges.json" in files:
        from . import privileges
        if step("application privileges", privileges.apply):
            report.append("application privileges applied (Samba, SSH)")
    if "fileservices.json" in files or "settings.json" in files:
        from . import shares
        step("Samba/NFS shares", lambda: shares.write_configs(shares.load()))
    if "fileservices.json" in files and not DEV:
        from . import fileservices
        fs = fileservices.load()
        if not fs.get("rsync", {}).get("enabled"):
            step("rsync server", lambda: run(["systemctl", "disable", "--now", "rsync"], check=False))
        if not fs.get("webdav", {}).get("enabled"):
            step("WebDAV", lambda: run(["systemctl", "disable", "--now", "cairnstone-webdav"], check=False))
    if "settings.json" in files:
        from . import settings, snmp
        old = (_json(prior.get("settings.json")) or {}).get("snmp") or {}
        new = settings.get("snmp") or {}
        if old != new:
            full = {"enabled": False, "v2c": True, "community": "", "v3": False, "user": "", "auth_pw": "", "priv_pw": "",
                    "networks": [], "location": "", "contact": "", **new}
            if step("SNMP", lambda: snmp.apply(full, old)):
                report.append("SNMP applied")
    if "tasks/tasks.json" in files and not DEV:
        from . import tasks
        now = {t.get("id") for t in tasks.load()}
        gone = [t for t in (_json(prior.get("tasks/tasks.json")) or []) if isinstance(t, dict) and t.get("id") not in now]
        for t in gone:
            step(f"task {t.get('name') or t.get('id')}", lambda t=t: tasks.remove_units(t))
    configbackup._reapply(report)
    for f, page in (("directory.json", "Domain/LDAP"), ("san.json", "SAN Manager"), ("remote.json", "Remote access")):
        if f in files:
            report.append(f"{page}: the setting is back - open {page} and save once to apply it to the running service")
    if "settings.json" in files:
        report.append("web ports and HTTPS redirect take effect after the web interface restarts")


def _keep_wall_link(data: bytes, current: bytes | None) -> bytes:
    """Undo never brings back a wall display link that was replaced: the current link stays."""
    try:
        cfg = json.loads(data)
        now = json.loads(current) if current else {}
    except ValueError:
        return data
    if not isinstance(cfg, dict):
        return data
    cfg["token"] = (now.get("token") if isinstance(now, dict) else "") or ""
    return json.dumps(cfg, indent=1).encode()


def undo(entry_id: str, user: str, client_ip: str = "", port: int = 0, files: list[str] | None = None) -> dict:
    """Put the settings back as they were before this entry (all of its files, or the chosen ones)."""
    e = next((x for x in entries() if x["id"] == entry_id), None)
    if not e:
        raise HTTPException(404, "no such change")
    record("system", "")          # (anything not yet recorded gets its own entry first)
    cur = _index()
    todo = [c for c in e["changes"] if (files is None or c["file"] in files) and c["file"] not in NO_UNDO]
    if not todo:
        raise HTTPException(400, "nothing here can be undone from this page - " +
                            "; ".join(NO_UNDO[c["file"]] for c in e["changes"] if c["file"] in NO_UNDO))
    for c in todo:
        if c["before"] and blob(c["before"]) is None:
            raise HTTPException(409, f"the earlier copy of {c['file']} is no longer kept")
    if any(c["file"] == "firewall.json" for c in todo) and client_ip:
        from . import firewall
        old = blob(next(c["before"] for c in todo if c["file"] == "firewall.json"))
        try:
            cfg = json.loads(old) if old else firewall.Config().model_dump()
        except ValueError:
            cfg = {}
        if cfg and not firewall._allowed(cfg, client_ip, port or 5001):
            raise HTTPException(400, f"the earlier firewall rules would block you ({client_ip}) - change them in Control Panel > Security > Firewall")
    changed_since = []
    prior = {c["file"]: _read_current(c["file"]) for c in todo}
    for c in todo:
        data, replaced = undo_bytes(blob(c["before"]), blob(c["after"]), _read_current(c["file"]),
                                    cur.get(c["file"]) == c["after"])
        if c["file"] == "wall.json" and data:
            data = _keep_wall_link(data, prior[c["file"]])
        _write_back(c["file"], data)
        if replaced:
            changed_since.append(c["file"])
    report: list[str] = []
    _reapply([c["file"] for c in todo], report, prior)
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e["time"]))
    entry = record(user, "undo", f"undid the change of {when} by {e['user']}")
    return {"ok": True, "report": report, "entry": entry["id"] if entry else None,
            "later_changes_overwritten": [area(f) for f in changed_since]}


# ---------- recording around requests (main.py) ----------

SKIP = ("/api/auth/", "/api/files", "/api/dav", "/api/assistant/chat", "/api/assistant/actions/", "/api/assistant/undo/", "/api/settings-history/", "/api/ncsync",
        "/api/photos/upload", "/api/pcbackup/agent", "/api/office/internal/")


def wanted(method: str, path: str) -> bool:
    return method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/api/") and not path.startswith(SKIP)


def who(request: Request) -> str:
    from .auth import SESSIONS
    tok = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    s = SESSIONS.get(tok) if tok else None
    return s["user"] if s else "system"


_ACTIVE: dict[int, float] = {}     # changing requests in progress -> when they started
_PENDING: list[tuple[str, str, str]] = []     # (user, via, note) of finished requests not yet recorded
STALE = 900                         # (a request older than this is taken to have gone away)


def _busy(now: float) -> int:
    for k in [k for k, t in _ACTIVE.items() if now - t > STALE]:
        _ACTIVE.pop(k, None)
    return len(_ACTIVE)


def before_request(rid: int | None = None) -> None:
    """A changing request starts. If none is running, changes made meanwhile outside the web interface are
    recorded first (as "system")."""
    with _LOCK:
        now = time.time()
        if not _busy(now):
            try:
                record("system", "")
            except Exception:  # noqa: BLE001
                pass
        if rid is not None:
            _ACTIVE[rid] = now


def after_request(request: Request, status: int, rid: int | None = None) -> None:
    """A changing request ends. While others overlap it, whose change is whose can't be told apart, so the
    recording waits until the last of them is done and names them all."""
    try:
        user, via, note = who(request), f"{request.method} {request.url.path}", ""
        if status < 400:
            from .assistactions import note_for
            note = note_for(request.headers)
    except Exception:  # noqa: BLE001
        user, via, note = "system", "", ""
    with _LOCK:
        _ACTIVE.pop(rid, None)
        if status < 400:
            _PENDING.append((user, via, note))
        _flush()


def _flush() -> None:
    with _LOCK:
        if _busy(time.time()) or not _PENDING:
            return
        done_, _PENDING[:] = list(_PENDING), []
        try:
            users = list(dict.fromkeys(u for u, _, _ in done_))
            vias = list(dict.fromkeys(v for _, v, _ in done_ if v))
            notes = [n for _, _, n in done_ if n]
            record(", ".join(users), "; ".join(vias), notes[0] if len(done_) == 1 and notes else "; ".join(notes))
        except Exception:  # noqa: BLE001  (history must never break a settings change)
            pass


def done(rid: int | None = None) -> None:
    """The request went away without an answer (error or cancelled)."""
    with _LOCK:
        _ACTIVE.pop(rid, None)
        _flush()


# ---------- API ----------

@router.get("")
def list_entries(area_: str = Query("", alias="area"), user: str = "", limit: int = 200, _=Depends(require_admin)):
    record("system", "")
    out = []
    for e in reversed(entries()):
        d = {k: e[k] for k in ("id", "time", "user", "via", "note")}
        d["areas"] = sorted({a for c in e["changes"] for a in change_areas(c)})
        d["count"] = len(e["changes"])
        d["undoable"] = any(c["file"] not in NO_UNDO for c in e["changes"])
        if (area_ and area_ not in d["areas"]) or (user and user not in d["user"].split(", ")):
            continue
        out.append(d)
        if len(out) >= min(limit, 1000):
            break
    return {"entries": out, "areas": sorted((set(AREAS.values()) | set(DIRS.values()) | set(SETTING_KEYS.values())) - {"General settings"})}


@router.get("/{entry_id}")
def get_entry(entry_id: str, _=Depends(require_admin)):
    e = next((x for x in entries() if x["id"] == entry_id), None)
    if not e:
        raise HTTPException(404, "no such change")
    return describe(e)


class Undo(BaseModel):
    files: list[str] | None = None


@router.post("/{entry_id}/undo")
def undo_entry(entry_id: str, request: Request, body: Undo | None = None, user=Depends(require_admin)):
    port = (request.scope.get("server") or (None, None))[1] or 0
    return undo(entry_id, user["user"], request.client.host if request.client else "", port,
                body.files if body else None)
