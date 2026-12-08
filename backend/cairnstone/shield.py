"""Ransomware shield: notice a computer scrambling the files of a shared folder, stop it, and get the files back.

Every minute the shield asks Btrfs which files of each watched shared folder were written since the last look
(`btrfs subvolume find-new` - cheap, no scanning) and compares each written file with its copy in the shield's
latest snapshot:
  - rewritten: the file was a recognisable document/picture/archive (or plain text) and is now random-looking
    bytes without its file-type header - what encryption does;
  - renamed: a file disappeared and the same name plus a new extension appeared, random-looking (photo.jpg ->
    photo.jpg.locked);
  - ransom note: a "how to decrypt your files" note appeared.
New files (a big copy into the folder), backups, videos, VM disks... don't count: only existing files turning
into noise do. When enough of them pile up in one look (sensitivity), the shield acts:
  1. the last snapshot from before - the clean copy - is locked for 14 days (nothing can delete it);
  2. the computer writing is cut off: its SMB connections are closed and its address (and account) refused on
     every shared folder; when it can't be told which computer it is, the folder is made read-only instead;
  3. administrators are alerted (Notifications);
  4. Control Panel > Security > Ransomware Shield shows what happened, with one click to put the folder back
     as it was in the clean snapshot (a snapshot of the damaged state is kept too) and one to release the block.

The shield keeps its own rolling snapshots (every 15 minutes while the folder changes, the last 3 hours) - they
are ordinary read-only Btrfs snapshots, also visible as Windows "Previous Versions", but don't count against the
folder's own snapshot schedule and retention.
"""
import collections
import contextlib
import datetime
import fcntl
import json
import math
import os
import re
import subprocess
import sys
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_json

router = APIRouter(prefix="/api/shield", tags=["shield"])
CFG = os.path.join(STATE_DIR, "shield.json")
STATE = os.path.join(STATE_DIR, "shield-state.json")            # run state: generations, the shield's snapshots
INCIDENTS = os.path.join(STATE_DIR, "shield-incidents.json")
DEFAULTS = {"enabled": False, "shares": [], "sensitivity": "normal", "snap_minutes": 15, "keep_hours": 3,
            "cut_off": True, "read_only": True, "trusted": []}
THRESHOLD = {"high": 10, "normal": 25, "low": 60}
LOCK_DAYS = 14
SUSPECT_WINDOW = 3600            # s: files that looked scrambled count together this long
MAX_SUSPECT = 5000
SAMPLE = 64 * 1024
MAX_LOOK = 4000                 # written files examined per folder per look (a random sample beyond that)

NOTE_RE = re.compile(r"(decrypt|recover|restore|ransom|readme.*(lock|crypt|files)|how.?to.?(get|back|open)|your.?files|"
                     r"!+.*(read|info)|_readme|help_?decrypt|unlock)", re.I)
NOTE_EXT = (".txt", ".html", ".htm", ".hta", ".url", ".rtf")
# file-type headers (offset, bytes)
MAGIC = [(0, b"%PDF"), (0, b"PK\x03\x04"), (0, b"\xff\xd8\xff"), (0, b"\x89PNG"), (0, b"GIF8"), (0, b"\xd0\xcf\x11\xe0"),
         (0, b"ID3"), (4, b"ftyp"), (0, b"RIFF"), (0, b"7z\xbc\xaf"), (0, b"Rar!"), (0, b"\x1f\x8b"), (0, b"BM"),
         (0, b"II*\x00"), (0, b"MM\x00*"), (0, b"\x1aE\xdf\xa3"), (0, b"OggS"), (0, b"fLaC"), (0, b"SQLite format 3"),
         (0, b"{\\rtf"), (0, b"<?xml"), (0, b"\xef\xbb\xbf"), (0, b"8BPS"), (0, b"wOF"), (0, b"\x00\x00\x01\x00"),
         (0, b"\x28\xb5\x2f\xfd"), (0, b"\xfd7zXZ\x00"), (0, b"BZh"), (0, b"\x04\x22\x4d\x18")]   # (zstd, xz, bzip2, lz4: rotated logs)


# ---------- what a file looks like (pure; unit tested) ----------

def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in collections.Counter(data).values())


def has_magic(data: bytes) -> bool:
    return any(data[o:o + len(m)] == m for o, m in MAGIC)


def is_text(data: bytes) -> bool:
    if not data:
        return True
    try:
        data[:4096].decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < len(data[:4096]) - 4:          # (a character cut at the end of the sample is fine)
            return False
    return sum(b < 9 or 13 < b < 32 for b in data[:4096]) < len(data[:4096]) * 0.02


def looks_known(data: bytes) -> bool:
    """A document/picture/archive/text we recognise (before)."""
    return has_magic(data) or is_text(data) or entropy(data) < 6.0


def looks_scrambled(data: bytes) -> bool:
    """Random-looking bytes with no file-type header (after). Tiny files can't be told."""
    return len(data) >= 512 and not has_magic(data) and not is_text(data) and entropy(data) > 7.2


def is_note(name: str) -> bool:
    return name.lower().endswith(NOTE_EXT) and bool(NOTE_RE.search(name))


def classify(rel: str, new: bytes | None, old: bytes | None, old_names: set[str]) -> str | None:
    """'rewritten' | 'renamed' | 'note' | None for one written file (old: its copy in the snapshot, None if it
    wasn't there; old_names: names in the same folder in the snapshot that are gone now)."""
    name = rel.rsplit("/", 1)[-1]
    if old is None and is_note(name):
        return "note"
    if new is None or not looks_scrambled(new):
        return None
    if old is not None:
        return "rewritten" if looks_known(old) else None
    stem = name
    while "." in stem[1:]:
        stem = stem.rsplit(".", 1)[0]
        if stem in old_names:
            return "renamed"
    # (also "photo.jpg" -> "photo.jpg.[id].[mail].locked" style, and "x.docx" -> "x.docx_encrypted")
    if any(name.startswith(o) and len(name) > len(o) and name[len(o)] in "._-[( " for o in old_names):
        return "renamed"
    return None


def verdict(counts: dict, threshold: int) -> bool:
    bad = counts.get("rewritten", 0) + counts.get("renamed", 0)
    return bad >= threshold or (counts.get("note", 0) > 0 and bad >= max(3, threshold // 5))


# ---------- config and state ----------

def load() -> dict:
    try:
        return {**DEFAULTS, **json.load(open(CFG))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def _state() -> dict:
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    write_json(STATE, st, indent=1)


def incidents() -> list[dict]:
    try:
        return json.load(open(INCIDENTS))
    except (OSError, ValueError):
        return []


def _save_incidents(x: list[dict]) -> None:
    closed = [i for i in x if i.get("status") != "open"]
    drop = {id(i) for i in closed[:-200]}                   # (open incidents are kept: they hold blocks)
    write_json(INCIDENTS, [i for i in x if id(i) not in drop], indent=1)


@contextlib.contextmanager
def _incidents_locked():
    """Read-modify-write of the incidents file: the minute check (its own process) and the web interface's
    Release / Restore / Dismiss mustn't overwrite each other."""
    os.makedirs(os.path.dirname(INCIDENTS) or ".", exist_ok=True)
    with open(INCIDENTS + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        x = incidents()
        yield x
        _save_incidents(x)


def _update_incident(iid: str, fn) -> dict:
    with _incidents_locked() as all_inc:
        inc = next((i for i in all_inc if i["id"] == iid), None)
        if not inc:
            raise HTTPException(404, "no such incident")
        fn(inc)
        return dict(inc)


def blocked() -> dict:
    """What open incidents block right now: {"ips": [...], "users": [...], "read_only": [share names]}."""
    out = {"ips": set(), "users": set(), "read_only": set()}
    for i in incidents():
        if i.get("status") == "open":
            out["ips"].update(i.get("blocked_ips", []))
            out["users"].update(i.get("blocked_users", []))
            if i.get("read_only"):
                out["read_only"].add(i["share"])
    return {k: sorted(v) for k, v in out.items()}


def smb_lines(share: str, hosts_allow: list[str]) -> tuple[list[str], bool, list[str]]:
    """(extra smb.conf lines for a share, read-only?, accounts refused) while an incident is open (shares.smb_block)."""
    b = blocked()
    lines = []
    if b["ips"]:
        if hosts_allow:     # (hosts allow wins over hosts deny in Samba: carve the address out of it instead)
            lines.append("   hosts allow = " + " ".join(hosts_allow) + " EXCEPT " + " ".join(b["ips"]))
        else:
            lines.append("   hosts deny = " + " ".join(b["ips"]))
    return lines, share in b["read_only"], b["users"]


def watched_shares(cfg: dict | None = None) -> list[dict]:
    from . import shares as shares_mod
    cfg = cfg or load()
    out = []
    from . import snapshots
    for s in shares_mod.load():
        if s.get("usb") or s.get("encrypted") or s.get("homes") or s.get("converting") or not os.path.isdir(s["path"]):
            continue
        if cfg["shares"] and s["name"] not in cfg["shares"]:
            continue
        try:
            if not snapshots.supported(s):     # (not a Btrfs subvolume, e.g. on an ext4 volume: no clean copy to go back to)
                continue
        except Exception:  # noqa: BLE001
            continue
        out.append(s)
    return out


# ---------- what was written ----------

FIND_NEW_RE = re.compile(r"^inode \d+ file offset \d+ len \d+ disk start \d+ offset \d+ gen \d+ flags \S+ (.+)$")


def parse_find_new(text: str) -> tuple[list[str], int | None]:
    """(written paths, new generation) from `btrfs subvolume find-new` (pure; unit tested)."""
    paths, gen = [], None
    seen = set()
    for line in text.splitlines():
        m = FIND_NEW_RE.match(line)
        if m:
            p = m.group(1)
            if p not in seen:
                seen.add(p)
                paths.append(p)
        elif line.startswith("transid marker was "):
            try:
                gen = int(line.split()[-1])
            except ValueError:
                pass
    return paths, gen


def _skip(rel: str) -> bool:
    top = rel.split("/", 1)[0]
    return top in (".snapshots", "#recycle", "@eaDir") or "/@eaDir/" in rel or "/.snapshots/" in rel


def written_since(share: dict, gen: int | None, since: float) -> tuple[list[str], int | None]:
    """Files written in the folder since the last look, and the generation to remember."""
    if DEV:                         # (no Btrfs: modification times)
        out = []
        for d, dirs, files in os.walk(share["path"]):
            dirs[:] = [x for x in dirs if x not in (".snapshots", "#recycle", "@eaDir")]
            for f in files:
                p = os.path.join(d, f)
                try:
                    if os.lstat(p).st_mtime > since:
                        out.append(os.path.relpath(p, share["path"]))
                except OSError:
                    pass
        return out, None
    if gen is None:
        r = subprocess.run(["btrfs", "subvolume", "find-new", share["path"], "99999999999"], capture_output=True, text=True)
        return [], parse_find_new(r.stdout)[1]
    try:
        p = subprocess.Popen(["btrfs", "subvolume", "find-new", share["path"], str(gen)], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, errors="surrogateescape")
        lines, last = [], ""
        for line in p.stdout:                      # (a huge copy: only the first 200k lines, then the marker)
            if len(lines) < 200_000:
                lines.append(line)
            last = line
        p.wait(timeout=600)
        paths, newgen = parse_find_new("".join(lines) + last)
        return [x for x in paths if not _skip(x)], newgen
    except (OSError, subprocess.SubprocessError):
        return [], gen


def _head(root: str, rel: str) -> bytes | None:
    """The first 64 KB of a file under root - opened without following links."""
    from . import safepath
    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    try:
        pfd = safepath._walk(root, parts[:-1])
    except Exception:  # noqa: BLE001
        return None
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=pfd)
    except OSError:
        return None
    finally:
        os.close(pfd)
    try:
        import stat
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, SAMPLE)
    except OSError:
        return None
    finally:
        os.close(fd)


def _listdir(root: str, rel_dir: str) -> set[str]:
    from . import safepath
    try:
        fd = safepath._walk(root, [p for p in rel_dir.split("/") if p])
    except Exception:  # noqa: BLE001
        return set()
    try:
        return set(os.listdir(fd))
    except OSError:
        return set()
    finally:
        os.close(fd)


def examine(live: str, snap: str | None, paths: list[str], kinds: dict | None = None) -> tuple[dict, list[dict]]:
    """Classify written files against the snapshot: (counts, examples); `kinds` gets path -> kind."""
    import random
    if len(paths) > MAX_LOOK:
        paths = random.sample(paths, MAX_LOOK)
    counts = collections.Counter()
    examples = []
    gone_cache: dict[str, set[str]] = {}
    for rel in paths:
        d = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if snap and d not in gone_cache:
            gone_cache[d] = _listdir(snap, d) - _listdir(live, d)
        new = _head(live, rel)
        old = _head(snap, rel) if snap else None
        kind = classify(rel, new, old, gone_cache.get(d, set()))
        if kind:
            counts[kind] += 1
            if kinds is not None:
                kinds[rel] = kind
            if len(examples) < 30:
                examples.append({"path": rel, "kind": kind})
    if len(paths) == MAX_LOOK:
        counts["sampled"] = 1
    return dict(counts), examples


# ---------- the shield's own snapshots ----------

def shield_snaps(share: str) -> list[str]:
    return sorted(_state().get("snaps", {}).get(share, []))


def _snap_root(share: dict, name: str) -> str:
    from . import snapshots
    if DEV:
        return os.path.join(share["path"], snapshots.SNAPDIR, name)
    return os.path.join(os.path.realpath(share["path"]), snapshots.SNAPDIR, name)


def _take(share: dict, st: dict) -> str:
    from . import snapshots
    name = snapshots.take({**share, "snap_lock_days": 0})        # (the shield's rolling ones aren't locked)
    st.setdefault("snaps", {}).setdefault(share["name"], []).append(name)
    return name


def _prune(share: dict, st: dict, keep_hours: int, keep: set[str]) -> None:
    from . import snapshots
    mine = sorted(st.get("snaps", {}).get(share["name"], []))
    cut = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=keep_hours)
    existing = set(snapshots.list_snaps(share, shield=True))
    left = []
    for i, n in enumerate(mine):
        if n not in existing:
            continue
        last = i == len(mine) - 1
        if not last and n not in keep and snapshots.snap_time(n) < cut and not snapshots.lock_until(share, n):
            try:
                snapshots.delete(share, n)
                continue
            except Exception:  # noqa: BLE001
                pass
        left.append(n)
    st.setdefault("snaps", {})[share["name"]] = left


# ---------- who is writing ----------

def smb_writers(status: dict, share_path: str, paths: list[str]) -> list[dict]:
    """From `smbstatus -j`: the connections that have files of this folder open for writing (best guess: those
    holding the written files; else any writer in the folder; else everyone connected to it). Pure; unit tested."""
    sessions = status.get("sessions") or {}
    by_pid = {}
    for s in sessions.values():
        pid = str((s.get("server_id") or {}).get("pid", ""))
        if pid:
            by_pid[pid] = {"pid": pid, "user": s.get("username", ""), "ip": s.get("remote_machine", ""),
                           "machine": s.get("hostname", "")}
    share_path = share_path.rstrip("/")
    wanted = {share_path + "/" + p for p in paths}
    holding, writing = set(), set()
    for key, f in (status.get("open_files") or {}).items():
        sp = (f.get("service_path") or "").rstrip("/")
        if sp != share_path:
            continue
        full = key if key.startswith("/") else sp + "/" + (f.get("filename") or "")
        for o in (f.get("opens") or {}).values():
            am = o.get("access_mask") or {}
            if not (am.get("WRITE_DATA") or am.get("APPEND_DATA") or "W" in str(am.get("text", ""))):
                continue
            pid = str((o.get("server_id") or {}).get("pid", ""))
            writing.add(pid)
            if full in wanted:
                holding.add(pid)
    pids = holding or writing
    if not pids:
        pids = {str((t.get("server_id") or {}).get("pid", "")) for t in (status.get("tcons") or {}).values()
                if (t.get("service_path") or t.get("path") or "").rstrip("/") == share_path or t.get("service") and
                t.get("service") == os.path.basename(share_path)}
    return [by_pid[p] for p in sorted(pids) if p in by_pid]


def _smbstatus() -> dict:
    if DEV:
        return {}
    try:                 # (Samba missing or stalled: still record and report the incident)
        r = subprocess.run(["smbstatus", "-j"], capture_output=True, text=True, timeout=30)
        return json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


# ---------- acting ----------

def _alert(title: str, detail: str) -> None:
    try:
        from . import notify
        notify.notify("critical", title, detail, event="ransomware")
    except Exception as e:  # noqa: BLE001
        print("alert:", e, file=sys.stderr)


def _rewrite_smb() -> None:
    from . import shares as shares_mod
    shares_mod.write_configs(shares_mod.load())


def act(share: dict, snap: str | None, counts: dict, examples: list[dict], paths: list[str], cfg: dict) -> dict:
    from . import snapshots
    inc = {"id": f"{int(time.time())}-{os.urandom(2).hex()}", "time": int(time.time()), "share": share["name"],
           "counts": counts, "examples": examples, "written": len(paths), "snapshot": snap, "status": "open",
           "writers": [], "blocked_ips": [], "blocked_users": [], "read_only": False, "actions": []}
    if snap:
        try:
            snapshots._set_lock(share, snap, LOCK_DAYS)
            inc["actions"].append(f"locked the clean snapshot of {snapshots.snap_time(snap).astimezone():%H:%M} for {LOCK_DAYS} days")
        except Exception as e:  # noqa: BLE001
            inc["actions"].append(f"couldn't lock the snapshot: {e}")
    writers = smb_writers(_smbstatus(), share["path"], paths) if cfg["cut_off"] else []
    trusted = set(cfg.get("trusted") or [])
    writers = [w for w in writers if w["ip"] not in trusted]
    inc["writers"] = writers
    if cfg["cut_off"] and writers:
        inc["blocked_ips"] = sorted({w["ip"] for w in writers if w["ip"]})
        inc["blocked_users"] = sorted({w["user"] for w in writers if w["user"] and w["user"] != "root"})
    elif cfg["read_only"]:
        inc["read_only"] = True
    with _incidents_locked() as all_inc:
        all_inc.append(inc)
    try:
        if inc["blocked_ips"] or inc["blocked_users"] or inc["read_only"]:
            _rewrite_smb()             # (refuses the address/account, or makes the folder read-only)
        for w in writers:
            if not DEV and w.get("pid", "").isdigit():
                subprocess.run(["kill", w["pid"]], capture_output=True)     # (that computer's SMB connection)
        if inc["blocked_ips"]:
            inc["actions"].append("cut off " + ", ".join(f"{w['ip']} ({w['user']})" for w in writers))
        if inc["read_only"]:
            inc["actions"].append(f"made {share['name']} read-only (the computer writing couldn't be told)")
    except Exception as e:  # noqa: BLE001
        inc["actions"].append(f"couldn't cut off the writer: {e}")
    try:
        _update_incident(inc["id"], lambda i: i.update(actions=inc["actions"]))   # (status: as it is now)
    except HTTPException:
        pass
    who = ", ".join(f"{w['ip']} ({w['user']})" for w in writers) or "an unknown computer"
    bad = counts.get("rewritten", 0) + counts.get("renamed", 0)
    _alert(f"Possible ransomware on {share['name']}",
           f"{bad} files in {share['name']} were turned into scrambled data in the last minute, by {who}. "
           + " ".join(a[0].upper() + a[1:] + "." for a in inc["actions"])
           + " Open Control Panel > Security > Ransomware Shield to put the files back.")
    return inc


def check(now: float | None = None) -> list[dict]:
    """One look at every watched folder (the cairnstone-shield timer, every minute)."""
    cfg = load()
    if not cfg["enabled"]:
        return []
    now = now or time.time()
    st = _state()
    out = []
    open_shares = {i["share"] for i in incidents() if i.get("status") == "open"}
    try:
        for share in watched_shares(cfg):
            try:
                inc = _check_one(share, st, cfg, now, open_shares)
                if inc:
                    out.append(inc)
            except Exception as e:  # noqa: BLE001  (one folder's trouble mustn't stop the others, or lose the state)
                print(f"shield: {share['name']}: {e}")
    finally:
        _save_state(st)                        # (snapshots taken are recorded as the shield's own, whatever happened)
    return out


def _check_one(share: dict, st: dict, cfg: dict, now: float, open_shares: set) -> dict | None:
    """One look at one folder; an incident, if this look found one."""
    name = share["name"]
    ss = st.setdefault("shares", {}).setdefault(name, {})
    snaps = [n for n in st.get("snaps", {}).get(name, [])]
    paths, gen = written_since(share, ss.get("gen"), ss.get("seen", now))
    first = "seen" not in ss
    ss["seen"], ss["gen"] = now, gen if gen is not None else ss.get("gen")
    if first or not snaps:
        if not snaps:
            _take(share, st)
            ss["snap_at"] = now
        return None
    base = snaps[-1]
    kinds: dict = {}
    counts, examples = examine(share["path"], _snap_root(share, base), paths, kinds) if paths else ({}, [])
    # what looked wrong stays counted for a while: ransomware going slowly (a few files a minute) adds up
    sus = {p: v for p, v in (ss.get("suspect") or {}).items() if now - v[0] < SUSPECT_WINDOW}
    for p, k in kinds.items():
        sus[p] = [sus.get(p, [now])[0], k]
    if len(sus) > MAX_SUSPECT:
        sus = dict(sorted(sus.items(), key=lambda x: x[1][0])[-MAX_SUSPECT:])
    ss["suspect"] = sus
    total = collections.Counter(k for _, k in sus.values())
    if name not in open_shares and verdict(dict(total), THRESHOLD.get(cfg["sensitivity"], 25)):
        ss["suspect"] = {}
        ex = [{"path": p, "kind": k} for p, (_, k) in list(sus.items())[-30:]]
        return act(share, base, dict(total), ex or examples, list(sus) or paths, cfg)
    # a new clean snapshot when due - never while anything suspicious is pending (it would become the baseline)
    ss["dirty"] = ss.get("dirty", False) or bool(paths)
    bad = sum(1 for _, k in sus.values() if k in ("rewritten", "renamed", "note"))
    if not bad and ss["dirty"] and now - ss.get("snap_at", 0) >= cfg["snap_minutes"] * 60 and name not in open_shares:
        _take(share, st)
        ss["snap_at"], ss["dirty"] = now, False
    keep = {i["snapshot"] for i in incidents() if i["share"] == name and i.get("status") == "open"}
    _prune(share, st, cfg["keep_hours"], keep)
    return None


# ---------- API ----------

class Config(BaseModel):
    enabled: bool = False
    shares: list[str] = []
    sensitivity: str = Field("normal", pattern="^(high|normal|low)$")
    snap_minutes: int = Field(15, ge=5, le=120)
    keep_hours: int = Field(3, ge=1, le=48)
    cut_off: bool = True
    read_only: bool = True
    trusted: list[str] = []


@router.get("")
def get_shield(_=Depends(require_admin)):
    from . import shares as shares_mod, snapshots
    cfg = load()
    st = _state()
    eligible = [s["name"] for s in watched_shares({**cfg, "shares": []})]
    shares_info = []
    for s in shares_mod.load():
        if s.get("usb") or s.get("homes"):
            continue
        why = "encrypted folders can't be watched yet" if s.get("encrypted") else ""
        if not why and not DEV and os.path.isdir(s["path"]) and not snapshots.supported(s):
            why = "needs a Btrfs volume"
        sn = st.get("snaps", {}).get(s["name"], [])
        shares_info.append({"name": s["name"], "watched": cfg["enabled"] and s["name"] in eligible and not why and
                            (not cfg["shares"] or s["name"] in cfg["shares"]), "why_not": why,
                            "last_snapshot": int(snapshots.snap_time(sn[-1]).timestamp()) if sn else None,
                            "last_look": st.get("shares", {}).get(s["name"], {}).get("seen")})
    return {**cfg, "shares_info": shares_info, "incidents": list(reversed(incidents()))[:50], "blocked": blocked(),
            "thresholds": THRESHOLD}


@router.put("")
def put_shield(body: Config, _=Depends(require_admin)):
    import ipaddress
    for t in body.trusted:
        try:
            ipaddress.ip_address(t)
        except ValueError:
            raise HTTPException(400, f"{t} isn't an IP address")
    write_json(CFG, body.model_dump(), indent=1)
    if body.enabled and not DEV:
        run(["systemctl", "enable", "--now", "cairnstone-shield.timer"], check=False)
    return {"ok": True}


def _incident(iid: str) -> tuple[list[dict], dict]:
    all_inc = incidents()
    inc = next((i for i in all_inc if i["id"] == iid), None)
    if not inc:
        raise HTTPException(404, "no such incident")
    return all_inc, inc


@router.post("/incidents/{iid}/release")
def release(iid: str, _=Depends(require_admin)):
    """Lift the block / read-only of this incident (after cleaning the computer, or a false alarm)."""
    _update_incident(iid, lambda i: i.update(status="resolved", resolved_at=int(time.time())))
    _rewrite_smb()
    return {"ok": True}


@router.post("/incidents/{iid}/restore")
def restore(iid: str, _=Depends(require_admin)):
    """Put the whole shared folder back as it was in the clean snapshot (the damaged state is snapshotted first,
    so nothing is lost). The block stays until released."""
    from . import snapshots
    _, inc = _incident(iid)
    if not inc.get("snapshot"):
        raise HTTPException(409, "there is no clean snapshot for this incident")
    r = snapshots.revert(inc["share"], inc["snapshot"])          # (slow: outside the lock)
    note = f"put {inc['share']} back to {snapshots.snap_time(inc['snapshot']).astimezone():%Y-%m-%d %H:%M}"
    _update_incident(iid, lambda i: (i.update(restored_at=int(time.time())), i.setdefault("actions", []).append(note)))
    return {"ok": True, **(r if isinstance(r, dict) else {})}


@router.post("/incidents/{iid}/dismiss")
def dismiss(iid: str, _=Depends(require_admin)):
    """A false alarm: release, and mark it so."""
    _update_incident(iid, lambda i: i.update(status="false_alarm", resolved_at=int(time.time())))
    _rewrite_smb()
    return {"ok": True}


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        for i in check():
            print(f"incident on {i['share']}: {i['counts']}")
