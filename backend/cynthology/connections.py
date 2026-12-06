"""Who is connected to the NAS right now - by device - and a quick "does this look normal" check.

Sources: Samba (smbstatus -j: the client's computer name and address), SSH and NFS (established TCP
connections), web sessions seen in the last 5 minutes, WireGuard peers with a recent handshake.
Devices are named after what the client calls itself (SMB), else reverse DNS, else the address.

A device seen for the first time (remembered for 60 days in <state>/devices.json) is "new" - but only once the
list is a few days old, so the first days after an update don't flag everything. An address outside private
ranges is "outside" (Tailscale's 100.64.0.0/10 counts as private).
Used by the wall display and sent once a minute to a log server (Log Center > Send logs).
"""
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time

from .util import DEV, STATE_DIR

DEVICES = os.path.join(STATE_DIR, "devices.json")
KEEP = 60 * 86400
MAX_DEVICES = 2000                       # (remembered devices; the least recently seen go first)
MAX_DNS = 4096
DNS_BUDGET = 2.0                         # s: all name lookups of one look together (unknown names show as addresses)
LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "100.64.0.0/10",   # (100.64/10: Tailscale)
    "::1/128", "fe80::/10", "fc00::/7")]
SETTLE = 3 * 86400                       # (the list must be this old before anything counts as "new")
_lock = threading.Lock()
_dns: dict[str, tuple[float, str]] = {}
_saved = [0.0]


def is_local(ip: str) -> bool:
    """On the local network (private ranges, loopback, link-local) or Tailscale - an explicit list: Python's
    "not global" would also let in internet-reachable ranges like Teredo and 6to4."""
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return any(a in n for n in LOCAL_NETS if n.version == a.version)


def is_outside(ip: str) -> bool:
    try:
        ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    return not is_local(ip)


def _name(ip: str, deadline: float | None = None) -> str:
    """Reverse DNS, cached for an hour, with a short time limit (a lookup must not hold up the page)."""
    hit = _dns.get(ip)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    wait = 1.0 if deadline is None else min(1.0, deadline - time.time())
    if wait <= 0:
        return ""
    out: list[str] = []

    def look():
        try:
            out.append(socket.gethostbyaddr(ip)[0].split(".")[0])
        except (OSError, UnicodeError):
            pass
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(wait)
    if not out and t.is_alive():
        return ""                               # (not answered yet: try again next time, don't remember "no name")
    name = out[0] if out else ""
    if len(_dns) >= MAX_DNS:
        for k in list(_dns)[:MAX_DNS // 4]:     # (oldest first: dicts keep insertion order)
            _dns.pop(k, None)
    _dns[ip] = (time.time(), name)
    return name


def _ip_of(hostport: str) -> str:
    """'ipv4:192.168.1.5:50422' / 'ipv6:[fe80::1]:445' / '192.168.1.5' -> the address."""
    h = re.sub(r"^ipv[46]:", "", hostport or "")
    m = re.match(r"^\[([^\]]+)\]", h)
    if m:
        return m.group(1)
    if h.count(":") == 1:
        return h.split(":")[0]
    return h


def parse_smbstatus(out: str) -> list[dict]:
    """smbstatus -j -> [{ip, device, user, protocol, since}] (pure; unit tested)."""
    try:
        data = json.loads(out or "{}")
    except ValueError:
        return []
    rows = []
    for s in (data.get("sessions") or {}).values():
        ip = _ip_of(s.get("hostname") or s.get("remote_machine") or "")
        machine = s.get("remote_machine") or ""
        device = machine if machine and machine != ip and not re.fullmatch(r"[\d.:a-fA-F]+", machine) else ""
        rows.append({"ip": ip, "device": device, "user": s.get("username") or "", "protocol": "SMB",
                     "detail": s.get("session_dialect") or ""})
    return rows


def parse_ss(out: str, protocol: str) -> list[dict]:
    """`ss -tnH state established ...` lines -> peers (pure; unit tested)."""
    rows = []
    for ln in (out or "").splitlines():
        parts = ln.split()
        if len(parts) >= 4:
            rows.append({"ip": _ip_of(parts[-1]), "device": "", "user": "", "protocol": protocol, "detail": ""})
    return rows


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _wireguard() -> list[dict]:
    rows, now = [], time.time()
    for ln in _run(["wg", "show", "all", "dump"]).splitlines():
        p = ln.split("\t")
        if len(p) >= 9 and p[6].isdigit() and now - int(p[6]) < 180 and p[4] not in ("(none)", ""):
            rows.append({"ip": _ip_of(p[4]), "device": "", "user": "", "protocol": "VPN", "detail": ""})
    return rows


def _web() -> list[dict]:
    from . import auth
    now = time.time()
    return [{"ip": s.get("ip", ""), "device": "", "user": s.get("user", ""), "protocol": "Web", "detail": ""}
            for s in list(auth.SESSIONS.values()) if now - (s.get("seen") or 0) < 300 and s.get("exp", 0) > now]


def raw() -> list[dict]:
    if DEV:
        return [{"ip": "192.168.1.23", "device": "OFFICE-PC", "user": "alice", "protocol": "SMB", "detail": "SMB3_11"},
                {"ip": "192.168.1.40", "device": "", "user": "bob", "protocol": "Web", "detail": ""}]
    rows = parse_smbstatus(_run(["smbstatus", "-j", "-b"]))
    rows += parse_ss(_run(["ss", "-tnH", "state", "established", "( sport = :22 )"]), "SSH")
    rows += parse_ss(_run(["ss", "-tnH", "state", "established", "( sport = :2049 )"]), "NFS")
    rows += _wireguard()
    try:
        rows += _web()
    except Exception:  # noqa: BLE001 - (outside the web service there are no sessions to read)
        pass
    return rows


def _load() -> dict:
    try:
        with open(DEVICES) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def current(now: float | None = None, remember: bool = True) -> dict:
    """{"devices": [{device, ip, protocols, users, new, outside, since}], "counts": {...}, "flags": [...]}"""
    now = now or time.time()
    by: dict[str, dict] = {}
    for r in raw():
        if not r["ip"] or r["ip"] in ("127.0.0.1", "::1"):
            continue
        key = r["ip"]
        d = by.setdefault(key, {"ip": r["ip"], "device": "", "protocols": [], "users": [], "outside": is_outside(r["ip"])})
        d["device"] = d["device"] or r["device"]
        if r["protocol"] not in d["protocols"]:
            d["protocols"].append(r["protocol"])
        if r["user"] and r["user"] not in d["users"]:
            d["users"].append(r["user"])
    deadline = time.time() + DNS_BUDGET
    for d in by.values():                       # (names looked up outside the lock, all within a time budget)
        d["device"] = d["device"] or _name(d["ip"], deadline) or d["ip"]
    with _lock:
        known = _load()
        settled = known.get("_since", now) <= now - SETTLE
        added = "_since" not in known
        known.setdefault("_since", now)
        for d in by.values():
            k = d["device"].lower()
            added = added or k not in known
            rec = known.get(k)
            d["new"] = settled and (rec is None or now - rec.get("first", now) < 86400)
            d["since"] = int((rec or {}).get("first", now))
            known[k] = {"first": (rec or {}).get("first", now), "last": now, "ip": d["ip"]}
        if remember and (added or now - _saved[0] >= 60):          # (at most once a minute, unless someone new)
            _saved[0] = now
            for k in [k for k, v in known.items() if k != "_since" and now - v.get("last", 0) > KEEP]:
                known.pop(k, None)
            devs = sorted((k for k in known if k != "_since"), key=lambda k: known[k].get("last", 0))
            for k in devs[:max(0, len(devs) - MAX_DEVICES)]:
                known.pop(k, None)
            tmp = DEVICES + ".tmp"
            try:
                with open(tmp, "w") as f:
                    json.dump(known, f)
                os.replace(tmp, DEVICES)
            except OSError:
                pass
    devs = sorted(by.values(), key=lambda d: (not d["outside"], not d["new"], d["device"].lower()))
    counts = {"total": len(devs), "smb": 0, "web": 0, "other": 0}
    for d in devs:
        for p in d["protocols"]:
            counts["smb" if p == "SMB" else "web" if p == "Web" else "other"] += 1
    flags = []
    if any(d["outside"] for d in devs):
        flags.append({"level": "warning", "text": "connected from outside your network: " + ", ".join(d["device"] for d in devs if d["outside"])})
    if any(d["new"] for d in devs):
        flags.append({"level": "info", "text": "new device: " + ", ".join(d["device"] for d in devs if d["new"])})
    return {"devices": devs, "counts": counts, "flags": flags}
