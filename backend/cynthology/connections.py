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
SETTLE = 3 * 86400                       # (the list must be this old before anything counts as "new")
_lock = threading.Lock()
_dns: dict[str, tuple[float, str]] = {}


def is_outside(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global                          # (private, loopback, link-local, Tailscale's 100.64/10: not outside)


def _name(ip: str) -> str:
    """Reverse DNS, cached for an hour, with a short time limit (a lookup must not hold up the page)."""
    hit = _dns.get(ip)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    out: list[str] = []

    def look():
        try:
            out.append(socket.gethostbyaddr(ip)[0].split(".")[0])
        except (OSError, UnicodeError):
            pass
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(1.0)
    name = out[0] if out else ""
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
    with _lock:
        known = _load()
        settled = known.get("_since", now) <= now - SETTLE
        known.setdefault("_since", now)
        for d in by.values():
            d["device"] = d["device"] or _name(d["ip"]) or d["ip"]
            k = d["device"].lower()
            rec = known.get(k)
            d["new"] = settled and (rec is None or now - rec.get("first", now) < 86400)
            d["since"] = int((rec or {}).get("first", now))
            known[k] = {"first": (rec or {}).get("first", now), "last": now, "ip": d["ip"]}
        if remember:
            for k in [k for k, v in known.items() if k != "_since" and now - v.get("last", 0) > KEEP]:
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
