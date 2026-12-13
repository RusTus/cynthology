"""VPN Client: the NAS's own internet traffic through a VPN provider (IPVanish, NordVPN, PIA, Surfshark,
the free VPN Gate servers, or your own .ovpn / WireGuard file).

Two modes:
  all       everything the NAS sends to the internet goes through the tunnel. Connections that come IN from
            the internet (router port forwards, DDNS: Photos, Drive, the web interface) are answered the normal
            way - they are marked when they arrive and their replies leave through the normal gateway (fwmark
            0x1977 -> routing table 1977), so remote access keeps working.
  selected  only chosen apps: packages (by the system account they run as, e.g. sc-qbittorrent), Docker
            containers (by their addresses, refreshed every minute) and source addresses (an extra IP of the
            NAS). Their packets are marked 0x1978 and routed by table 1978, whose only route is the tunnel.
            Everything else - DDNS, web pages, updates - goes out normally.

Kill switch: in "selected" mode the chosen apps can never leave any other way (always on: before the tunnel
is up, table 1978 has an unreachable route, and a filter drops their packets on any other interface). In
"all" mode it is optional: when on, nothing but the tunnel, the LAN and the VPN server itself may be reached.
While a VPN client is on, global IPv6 is blocked for what goes through it (providers' tunnels are IPv4).

Configuration files are written only from parsed, allowed directives: an uploaded .ovpn can't run commands
(up/down/plugin... are dropped), a WireGuard file can't either (PostUp & co. are refused). Credentials are kept
root-only (0600) and never sent back to the browser.
"""
import base64
import csv
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import time
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, STATE_DIR, run, write_atomic

router = APIRouter(prefix="/api/vpnclient", tags=["vpnclient"])
CFG = os.path.join(STATE_DIR, "vpnclient.json")
CACHE = os.path.join(STATE_DIR, "vpnproviders")
ETC = os.path.join(STATE_DIR, "vpnclient-etc") if DEV else "/etc/cairnstone/vpnclient"
UNIT = "cyn-vpnclient"
UNIT_FILE = os.path.join(STATE_DIR, f"{UNIT}.service") if DEV else f"/etc/systemd/system/{UNIT}.service"
REFRESH_UNIT = "cyn-vpnclient-refresh"
DEV_NAME = "cynvpn"
MARK_IN, TABLE_IN = 0x1977, 1977          # replies to connections from the internet: the normal way
MARK_VPN, TABLE_VPN = 0x1978, 1978        # chosen apps: the tunnel only
PRIVATE4 = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
            "224.0.0.0/4", "255.255.255.255/32"]
LOCAL6 = ["::1/128", "fe80::/10", "fc00::/7", "ff00::/8"]

# ---------- providers ----------
# Each publishes its OpenVPN configurations openly; they are downloaded when chosen (never bundled here),
# so they stay current. "parse" turns a file name into (country code, place, server label).
COUNTRIES = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AL": "Albania", "AR": "Argentina", "AT": "Austria", "AU": "Australia",
    "BA": "Bosnia and Herzegovina", "BE": "Belgium", "BG": "Bulgaria", "BR": "Brazil", "CA": "Canada", "CH": "Switzerland",
    "CL": "Chile", "CO": "Colombia", "CR": "Costa Rica", "CY": "Cyprus", "CZ": "Czechia", "DE": "Germany", "DK": "Denmark",
    "DZ": "Algeria", "EC": "Ecuador", "EE": "Estonia", "EG": "Egypt", "ES": "Spain", "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GE": "Georgia", "GR": "Greece", "HK": "Hong Kong", "HR": "Croatia", "HU": "Hungary",
    "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IN": "India", "IS": "Iceland", "IT": "Italy", "JP": "Japan",
    "KR": "South Korea", "KZ": "Kazakhstan", "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia", "MA": "Morocco",
    "MD": "Moldova", "MK": "North Macedonia", "MT": "Malta", "MX": "Mexico", "MY": "Malaysia", "NG": "Nigeria",
    "NL": "Netherlands", "NO": "Norway", "NZ": "New Zealand", "PA": "Panama", "PE": "Peru", "PH": "Philippines",
    "PK": "Pakistan", "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RS": "Serbia", "RU": "Russia", "SA": "Saudi Arabia",
    "SE": "Sweden", "SG": "Singapore", "SI": "Slovenia", "SK": "Slovakia", "TH": "Thailand", "TR": "Turkey", "TW": "Taiwan",
    "UA": "Ukraine", "UK": "United Kingdom", "US": "United States", "VN": "Vietnam", "ZA": "South Africa",
}


def _ipvanish(name: str):
    m = re.fullmatch(r"ipvanish-([A-Z]{2})-(.+)-([a-z]{3}-[a-z]\d+)\.ovpn", name)
    return (m.group(1), m.group(2).replace("-", " ").replace("   ", " - "), m.group(3)) if m else None


def _nord(name: str):
    m = re.fullmatch(r"ovpn_(udp|tcp)/([a-z]{2})(\d+)\.nordvpn\.com\.(udp|tcp)_2\.6\.ovpn", name)
    return (m.group(2).upper(), m.group(1).upper(), f"{m.group(2)}{m.group(3)}") if m else None


def _pia(name: str):
    m = re.fullmatch(r"([a-z0-9_]+)\.ovpn", name)
    return ("", m.group(1).replace("_", " ").title(), m.group(1)) if m else None


def _surfshark(name: str):
    m = re.fullmatch(r"([a-z]{2})-([a-z0-9-]+)\.prod\.surfshark\.com_(udp|tcp)\.ovpn", name)
    return (m.group(1).upper(), f"{m.group(2)} ({m.group(3).upper()})", name[:-5]) if m else None


PROVIDERS = {
    "ipvanish": {"name": "IPVanish", "url": "https://configs.ipvanish.com/configs/configs.zip", "parse": _ipvanish,
                 "login": "your IPVanish email address and password"},
    "nordvpn": {"name": "NordVPN", "url": "https://downloads.nordcdn.com/configs/archives/servers/ovpn.zip", "parse": _nord,
                "login": "the service credentials from your Nord account (Manual setup), not your email login"},
    "pia": {"name": "Private Internet Access", "url": "https://www.privateinternetaccess.com/openvpn/openvpn.zip", "parse": _pia,
            "login": "your PIA user name (p1234567) and password"},
    "surfshark": {"name": "Surfshark", "url": "https://my.surfshark.com/vpn/api/v1/server/configurations", "parse": _surfshark,
                  "login": "the service credentials from your Surfshark account (Manual setup)"},
    "vpngate": {"name": "VPN Gate (free)", "url": "https://www.vpngate.net/api/iphone/", "free": True,
                "login": "nothing - free volunteer servers (University of Tsukuba research project)"},
}


def _cache(pid: str) -> str:
    return os.path.join(CACHE, pid + (".csv" if pid == "vpngate" else ".zip"))


def fetch_provider(pid: str, max_age: int = 7 * 86400) -> str:
    """The provider's file list, downloaded over HTTPS (certificates verified) and kept for a week."""
    path = _cache(pid)
    fresh = os.path.exists(path) and time.time() - os.path.getmtime(path) < (3600 if pid == "vpngate" else max_age)
    if fresh:
        return path
    import urllib.error
    import urllib.request
    os.makedirs(CACHE, mode=0o700, exist_ok=True)
    try:                                    # (urllib checks the certificate - the provider's real site only)
        req = urllib.request.Request(PROVIDERS[pid]["url"], headers={"User-Agent": "Cairnstone-NAS"})
        with urllib.request.urlopen(req, timeout=120) as r, open(path + ".part", "wb") as f:
            total = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > 200 << 20:
                    raise HTTPException(502, "the provider's file list is unexpectedly large")
                f.write(chunk)
        os.replace(path + ".part", path)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        if os.path.exists(path):
            return path                       # (a week-old list still works)
        raise HTTPException(502, f"couldn't download {PROVIDERS[pid]['name']}'s server list: {getattr(e, 'reason', e)}")
    return path


def vpngate_rows(text: str) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("*") and not ln.startswith("#")]
    out = []
    for r in csv.reader(io.StringIO("\n".join(lines))):
        if len(r) < 15 or not r[14]:
            continue
        try:
            out.append({"host": r[0], "ip": r[1], "score": int(r[2] or 0), "ping": int(r[3] or 0) if r[3].isdigit() else 0,
                        "speed": int(r[4] or 0), "country": r[6].upper(), "logs": r[11], "operator": r[12][:80], "config": r[14]})
        except ValueError:
            continue
    return out


def servers(pid: str) -> list[dict]:
    """[{id, country, country_name, place, label}] for a provider."""
    path = fetch_provider(pid)
    out = []
    if pid == "vpngate":
        for r in vpngate_rows(open(path, encoding="utf-8", errors="replace").read()):
            out.append({"id": r["host"], "country": r["country"], "place": r["operator"],
                        "label": f"{r['host']} - {r['speed'] // 1_000_000} Mbit/s, logs kept {r['logs']}"})
    else:
        parse = PROVIDERS[pid]["parse"]
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                p = parse(n)
                if p:
                    out.append({"id": n, "country": p[0], "place": p[1], "label": p[2]})
    for s in out:
        s["country_name"] = COUNTRIES.get(s["country"], s["country"] or s["place"])
    return sorted(out, key=lambda s: (s["country_name"], s["place"], s["label"]))


def provider_config(pid: str, server_id: str) -> str:
    """The .ovpn text for one server of a provider (with the CA file put inline where it is separate)."""
    path = fetch_provider(pid)
    if pid == "vpngate":
        for r in vpngate_rows(open(path, encoding="utf-8", errors="replace").read()):
            if r["host"] == server_id:
                return base64.b64decode(r["config"]).decode("utf-8", "replace")
        raise HTTPException(404, "that VPN Gate server is no longer listed - choose another")
    with zipfile.ZipFile(path) as z:
        if server_id not in z.namelist() or not PROVIDERS[pid]["parse"](server_id):
            raise HTTPException(404, "no such server")
        text = z.read(server_id).decode("utf-8", "replace")
        m = re.search(r"^ca\s+(\S+)\s*$", text, re.M)
        if m and not m.group(1).startswith("["):
            ca = next((n for n in z.namelist() if os.path.basename(n) == os.path.basename(m.group(1))), None)
            if not ca:
                raise HTTPException(502, "the provider's CA certificate is missing from its download")
            text = text.replace(m.group(0), "<ca>\n" + z.read(ca).decode().strip() + "\n</ca>")
    return text


# ---------- making configurations safe ----------
# Only these directives are kept from an .ovpn file (anything else - up/down scripts, plugins, management,
# log files, user/group changes - is dropped and listed back to the user).
OVPN_ALLOWED = {
    "client", "dev", "dev-type", "proto", "remote", "remote-random", "remote-random-hostname", "resolv-retry", "nobind",
    "persist-key", "persist-tun", "persist-remote-ip", "remote-cert-tls", "ns-cert-type", "verify-x509-name", "cipher",
    "data-ciphers", "data-ciphers-fallback", "ncp-ciphers", "auth", "keysize", "comp-lzo", "compress", "allow-compression",
    "verb", "mute", "mute-replay-warnings", "fast-io", "tun-mtu", "tun-mtu-extra", "mssfix", "fragment", "sndbuf", "rcvbuf",
    "reneg-sec", "keepalive", "ping", "ping-restart", "ping-timer-rem", "explicit-exit-notify", "tls-client", "tls-version-min",
    "tls-version-max", "tls-cipher", "tls-ciphersuites", "tls-groups", "key-direction", "float", "port", "connect-retry",
    "connect-retry-max", "connect-timeout", "server-poll-timeout", "hand-window", "pull", "route-delay", "topology",
    "auth-retry", "push-peer-info", "disable-occ", "auth-nocache", "tun-ipv6", "setenv", "pull-filter", "redirect-gateway",
    "route", "block-outside-dns", "ignore-unknown-option", "inactive", "tran-window", "replay-window", "remote-cert-ku",
    "remote-cert-eku", "x509-track", "auth-user-pass",
}
OVPN_INLINE = {"ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2", "crl-verify", "extra-certs"}
OVPN_SETENV_OK = {"CLIENT_CERT", "UV_", "FORWARD_COMPATIBLE"}


def sanitize_ovpn(text: str) -> tuple[str, list[str], list[tuple[str, int, str]]]:
    """(the config to use, dropped directives, [(remote host, port, proto)]) (pure; unit tested).
    Device, credentials and routing are set by Cairnstone afterwards."""
    keep, dropped, remotes = [], [], []
    port, proto = 1194, "udp"
    lines = text.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i].strip()
        i += 1
        if not raw or raw[0] in "#;":
            continue
        m = re.fullmatch(r"<([a-z0-9-]+)>", raw)
        if m:
            tag, block = m.group(1), []
            while i < len(lines) and lines[i].strip() != f"</{tag}>":
                block.append(lines[i].rstrip())
                i += 1
            i += 1
            if tag in OVPN_INLINE and all(not b.strip().startswith("<") for b in block):
                keep.append(f"<{tag}>\n" + "\n".join(block).strip() + f"\n</{tag}>")
            else:
                dropped.append(f"<{tag}>")
            continue
        parts = raw.split()
        d = parts[0].lower().lstrip("-")
        if d not in OVPN_ALLOWED and d not in OVPN_INLINE:
            dropped.append(d)
            continue
        if d in OVPN_INLINE:
            if len(parts) > 1 and parts[1] == "[inline]":
                keep.append(raw)
            else:                               # (a file path on someone else's machine: useless and unsafe here)
                dropped.append(f"{d} (file)")
            continue
        if d in ("auth-user-pass", "dev", "dev-type"):
            continue                            # (set by Cairnstone)
        if d == "setenv" and not (len(parts) > 1 and any(parts[1].startswith(p) for p in OVPN_SETENV_OK)):
            dropped.append(raw[:60])
            continue
        if d == "proto" and len(parts) > 1:
            proto = parts[1].lower()
            if proto.startswith("tcp"):
                proto = "tcp"
            elif proto.startswith("udp"):
                proto = "udp"
        if d == "port" and len(parts) > 1 and parts[1].isdigit():
            port = int(parts[1])
        if d == "remote" and len(parts) > 1:
            if not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", parts[1]):
                dropped.append("remote (bad host)")
                continue
            p = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
            remotes.append((parts[1], p, parts[3].lower()[:3] if len(parts) > 3 else None))
        if any(c in raw for c in "`$\\") and d not in ("tls-cipher", "verify-x509-name", "pull-filter"):
            dropped.append(raw[:60])
            continue
        # options OpenVPN 2.6 (Debian 13) no longer accepts - older provider files still have them
        if d == "keysize":
            continue                            # (only meant something for old variable-key ciphers)
        if d == "ncp-ciphers":
            parts[0] = "data-ciphers"
        if d == "ns-cert-type":
            parts = ["remote-cert-tls", *parts[1:]]
        keep.append(" ".join(parts))
    # a provider still on a CBC cipher (IPVanish: AES-256-CBC) can't negotiate one: 2.6 only offers the
    # GCM/ChaCha ones unless the old one is named as the fallback
    names = {k.split()[0] for k in keep if not k.startswith("<")}
    cipher = next((k.split()[1] for k in keep if k.startswith("cipher ") and len(k.split()) > 1), "")
    if cipher and "data-ciphers-fallback" not in names:
        keep.append(f"data-ciphers-fallback {cipher}")
        if "data-ciphers" not in names:
            keep.append(f"data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305:{cipher}")
    if not remotes:
        raise HTTPException(400, "the configuration has no 'remote' server")
    if re.search(r"^dev\s+tap", text, re.M | re.I):
        raise HTTPException(400, "TAP (layer 2) VPNs aren't supported - only TUN, which every provider uses")
    remotes = [(h, p or port, (pr or proto)) for h, p, pr in remotes]
    return "\n".join(keep) + "\n", dropped, remotes


WG_ALLOWED = {"interface": {"privatekey", "address", "mtu", "listenport"},
              "peer": {"publickey", "presharedkey", "allowedips", "endpoint", "persistentkeepalive"}}


def sanitize_wg(text: str) -> tuple[str, list[str], list[tuple[str, int, str]]]:
    """A WireGuard config with only safe keys (no PostUp/PreUp... commands, DNS is left out) (pure; unit tested)."""
    out, dropped, remotes, section = [], [], [], None
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            section = m.group(1).lower()
            if section not in WG_ALLOWED:
                raise HTTPException(400, f"unknown section [{m.group(1)}]")
            out.append(f"\n[{m.group(1).capitalize()}]")
            continue
        if "=" not in line or section is None:
            raise HTTPException(400, "that doesn't look like a WireGuard configuration")
        k, v = (x.strip() for x in line.split("=", 1))
        if k.lower() in ("preup", "postup", "predown", "postdown"):
            raise HTTPException(400, f"{k} runs commands on the NAS - remove it from the file")
        if k.lower() not in WG_ALLOWED[section]:
            dropped.append(k)
            continue
        if not re.fullmatch(r"[A-Za-z0-9+/=.:,\[\] -]{1,400}", v):
            raise HTTPException(400, f"bad value for {k}")
        if k.lower() == "endpoint":
            h, _, p = v.rpartition(":")
            remotes.append((h.strip("[]"), int(p) if p.isdigit() else 51820, "udp"))
        out.append(f"{k} = {v}")
    if not remotes or "[Interface]" not in "\n".join(out):
        raise HTTPException(400, "the configuration needs an [Interface] and a [Peer] with an Endpoint")
    return "\n".join(out).strip() + "\n", dropped, remotes


# ---------- saved settings ----------

def load() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"enabled": False, "source": "provider", "provider": "ipvanish", "server": "", "country": "", "username": "",
            "password": "", "custom": "", "custom_kind": "", "mode": "all", "killswitch": False,
            "apps": {"packages": [], "containers": [], "sources": []}, **c}


def save(c: dict) -> None:
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    fd = os.open(CFG + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # (the VPN password: root only)
    with os.fdopen(fd, "w") as f:
        json.dump(c, f, indent=1)
    os.replace(CFG + ".new", CFG)


def _view(c: dict) -> dict:
    v = {k: c[k] for k in ("enabled", "source", "provider", "server", "country", "username", "custom_kind", "mode", "killswitch", "apps")}
    v["has_password"] = bool(c.get("password"))
    v["has_custom"] = bool(c.get("custom"))
    return v


# ---------- the rules (pure; unit tested) ----------

def nft_rules(c: dict, uplink: str, uids: list[int], sources: list[str], endpoints: list[str], dns: list[str]) -> str:
    lan = ", ".join(PRIVATE4)
    lines = ["table inet cynvpn", "delete table inet cynvpn", "table inet cynvpn {",
             f"  set lan4 {{ type ipv4_addr; flags interval; elements = {{ {lan} }} }}",
             f"  set local6 {{ type ipv6_addr; flags interval; elements = {{ {', '.join(LOCAL6)} }} }}",
             "  set vpnsrc { type ipv4_addr; flags interval; }" if not sources else
             f"  set vpnsrc {{ type ipv4_addr; flags interval; elements = {{ {', '.join(sources)} }} }}",
             "  chain vpn_pre {", "    type filter hook prerouting priority mangle; policy accept;"]
    if c["mode"] == "all":
        # connections that arrive from the internet: replies go back the way they came (port forwards keep working)
        lines.append(f'    iifname "{uplink}" ip saddr != @lan4 ct state new ct mark set {MARK_IN:#x}')
        lines.append(f"    ct mark {MARK_IN:#x} meta mark set {MARK_IN:#x}")
    else:
        lines.append(f"    ip saddr @vpnsrc ip daddr != @lan4 meta mark set {MARK_VPN:#x}")      # (containers, other sources)
    lines += ["  }", "  chain vpn_out {", "    type route hook output priority mangle; policy accept;"]
    if c["mode"] == "all":
        lines.append(f"    ct mark {MARK_IN:#x} meta mark set {MARK_IN:#x}")
    else:
        if uids:
            lines.append(f"    meta skuid {{ {', '.join(map(str, uids))} }} ip daddr != @lan4 meta mark set {MARK_VPN:#x}")
        lines.append(f"    ip saddr @vpnsrc ip daddr != @lan4 meta mark set {MARK_VPN:#x}")
    lines += ["  }", "  chain vpn_post {", "    type nat hook postrouting priority srcnat; policy accept;",
              f'    oifname "{DEV_NAME}" masquerade', "  }",
              "  chain vpn_guard {", "    type filter hook output priority filter; policy accept;", '    oifname "lo" accept',
              f'    oifname "{DEV_NAME}" accept']
    if c["mode"] == "all":
        lines.append(f"    ct mark {MARK_IN:#x} accept")
        lines.append("    meta nfproto ipv6 ip6 daddr != @local6 drop")             # (no IPv6 around the IPv4 tunnel)
        if c.get("killswitch"):
            lines.append("    ip daddr @lan4 accept")
            if endpoints:
                lines.append(f"    ip daddr {{ {', '.join(endpoints)} }} accept")
            if dns:
                lines.append(f"    ip daddr {{ {', '.join(dns)} }} meta l4proto {{ udp, tcp }} th dport 53 accept")
            lines.append("    udp dport 67 accept")
            lines.append("    drop")
    else:
        lines.append(f"    meta mark {MARK_VPN:#x} drop")                            # (chosen apps: the tunnel or nothing)
        if uids:
            lines.append(f"    meta skuid {{ {', '.join(map(str, uids))} }} meta nfproto ipv6 ip6 daddr != @local6 drop")
    lines += ["  }", "  chain vpn_forward {", "    type filter hook forward priority filter; policy accept;",
              f'    oifname "{DEV_NAME}" accept']
    if c["mode"] == "all":
        lines.append(f"    ct mark {MARK_IN:#x} accept")
        if c.get("killswitch"):
            lines.append(f'    oifname "{uplink}" ip daddr != @lan4 drop')
    else:
        lines.append(f"    meta mark {MARK_VPN:#x} drop")
    lines += ["  }", "}"]
    return "\n".join(lines) + "\n"


def ovpn_final(base: str, c: dict) -> str:
    """The sanitized provider config + what Cairnstone sets (pure; unit tested)."""
    extra = [f"dev {DEV_NAME}", "dev-type tun", f"auth-user-pass {ETC}/auth", "auth-retry nointeract",
             "script-security 2", "route-up /usr/lib/cairnstone/vpnclient-up", "route-pre-down /usr/lib/cairnstone/vpnclient-down",
             'pull-filter ignore "dhcp-option"', 'pull-filter ignore "block-outside-dns"', "connect-retry 5 60"]
    if c["mode"] == "selected":
        extra += ["route-nopull", 'pull-filter ignore "redirect-gateway"']
    else:
        extra += ["redirect-gateway def1"]
    return base + "\n# --- set by Cairnstone (VPN Client) ---\n" + "\n".join(extra) + "\n"


def wg_final(base: str, c: dict) -> str:
    """WireGuard: the whole Internet as allowed IPs; the routes themselves are made by Cairnstone (Table = off)
    in selected mode, by wg-quick in 'all' mode (pure; unit tested)."""
    lines = base.splitlines()
    out = []
    for ln in lines:
        out.append(ln)
        if ln.strip() == "[Interface]" and c["mode"] == "selected":
            out.append("Table = off")
    return "\n".join(out) + "\n"


# ---------- applying ----------

def _uplink() -> tuple[str, str]:
    """(device, gateway) of the normal default route (not the tunnel)."""
    if DEV:
        return "eth0", "192.168.1.1"
    try:
        for r in json.loads(subprocess.run(["ip", "-j", "-4", "route", "show", "table", "main"], capture_output=True, text=True).stdout or "[]"):
            if r.get("dst") == "default" and r.get("dev") != DEV_NAME and r.get("gateway"):
                return r["dev"], r["gateway"]
    except ValueError:
        pass
    try:
        st = json.load(open(os.path.join(ETC, "uplink.json")))      # (the tunnel took the default route: remembered)
        return st["dev"], st["gw"]
    except (OSError, ValueError, KeyError):
        return "", ""


def _package_uids(names: list[str]) -> list[int]:
    import pwd
    from . import spk
    out = []
    for n in names:
        users = [f"sc-{n.lower()}"]
        try:
            priv = spk._privilege(n) if hasattr(spk, "_privilege") else {}
            if priv.get("username"):
                users.insert(0, priv["username"])
        except Exception:  # noqa: BLE001
            pass
        for u in users:
            try:
                out.append(pwd.getpwnam(u).pw_uid)
                break
            except KeyError:
                continue
    return sorted(set(out))


def _container_ips(names: list[str]) -> list[str]:
    if not names or DEV:
        return []
    r = subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", *names],
                       capture_output=True, text=True)
    return [ip for ip in r.stdout.split() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip)]


def _resolve(hosts: list[str]) -> list[str]:
    out = []
    for h in hosts:
        try:
            ipaddress.IPv4Address(h)
            out.append(h)
            continue
        except ValueError:
            pass
        try:
            out += sorted({a[4][0] for a in socket.getaddrinfo(h, None, socket.AF_INET)})
        except OSError:
            pass
    return sorted(set(out))


def _nameservers() -> list[str]:
    try:
        return [x for x in re.findall(r"^nameserver\s+(\d+\.\d+\.\d+\.\d+)", open("/etc/resolv.conf").read(), re.M)
                if not ipaddress.IPv4Address(x).is_private][:4]
    except OSError:
        return []


def net_up() -> None:
    """Before the tunnel starts (ExecStartPre): policy routing + filter rules."""
    c = load()
    dev, gw = _uplink()
    if not dev:
        raise SystemExit("no default route: the NAS has no internet connection")
    os.makedirs(ETC, mode=0o700, exist_ok=True)
    write_atomic(os.path.join(ETC, "uplink.json"), json.dumps({"dev": dev, "gw": gw}))
    try:
        remotes = json.load(open(os.path.join(ETC, "remotes.json")))
    except (OSError, ValueError):
        remotes = []
    apps = c.get("apps") or {}
    sources = [s for s in apps.get("sources", [])] + _container_ips(apps.get("containers", []))
    rules = nft_rules(c, dev, _package_uids(apps.get("packages", [])), sources, _resolve([r[0] for r in remotes]), _nameservers())
    for cmd in (["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=2"], ["sysctl", "-qw", f"net.ipv4.conf.{dev}.rp_filter=2"]):
        run(cmd, check=False)
    subprocess.run(["nft", "-f", "-"], input=rules, text=True, check=True, capture_output=True)
    for t, m in ((TABLE_IN, MARK_IN), (TABLE_VPN, MARK_VPN)):
        run(["ip", "rule", "del", "priority", str(t)], check=False)
        run(["ip", "route", "flush", "table", str(t)], check=False)
    if c["mode"] == "all":
        run(["ip", "route", "replace", "default", "via", gw, "dev", dev, "table", str(TABLE_IN)])
        run(["ip", "rule", "add", "fwmark", hex(MARK_IN), "lookup", str(TABLE_IN), "priority", str(TABLE_IN)])
    else:
        run(["ip", "route", "replace", "unreachable", "default", "metric", "4000", "table", str(TABLE_VPN)])
        run(["ip", "rule", "add", "fwmark", hex(MARK_VPN), "lookup", str(TABLE_VPN), "priority", str(TABLE_VPN)])


def tun_up() -> None:
    """The tunnel is up (OpenVPN route-up / after wg-quick): the chosen apps' route goes through it."""
    c = load()
    if c["mode"] == "selected":
        run(["ip", "route", "replace", "default", "dev", DEV_NAME, "table", str(TABLE_VPN)])
    run(["sysctl", "-qw", f"net.ipv4.conf.{DEV_NAME}.rp_filter=2"], check=False)


def tun_down() -> None:
    run(["ip", "route", "del", "default", "dev", DEV_NAME, "table", str(TABLE_VPN)], check=False)


def net_down() -> None:
    """After the tunnel stopped (ExecStopPost) - and when the VPN client is switched off."""
    for t in (TABLE_IN, TABLE_VPN):
        run(["ip", "rule", "del", "priority", str(t)], check=False)
        run(["ip", "route", "flush", "table", str(t)], check=False)
    c = load()
    if c.get("enabled") and (c["mode"] == "selected" or c.get("killswitch")):
        return       # (still switched on: the kill switch stays in force while the tunnel is down)
    run(["nft", "delete", "table", "inet", "cynvpn"], check=False)


def refresh() -> None:
    """Every minute: containers get new addresses when they restart - keep the set current."""
    c = load()
    if not c.get("enabled") or c["mode"] != "selected":
        return
    ips = list(c["apps"].get("sources", [])) + _container_ips(c["apps"].get("containers", []))
    script = "flush set inet cynvpn vpnsrc\n" + (f"add element inet cynvpn vpnsrc {{ {', '.join(ips)} }}\n" if ips else "")
    subprocess.run(["nft", "-f", "-"], input=script, text=True, capture_output=True)


def unit_text(kind: str) -> str:
    base = ("[Unit]\nDescription=Cairnstone VPN client\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\n"
            "Environment=CYN_STATE=/var/lib/cairnstone\nWorkingDirectory=/opt/cairnstone/backend\n"
            "ExecStartPre=/usr/bin/python3 -m cairnstone.vpnclient net-up\n")
    if kind == "wg":
        base += (f"Type=oneshot\nRemainAfterExit=yes\nExecStart=/usr/bin/wg-quick up {ETC}/{DEV_NAME}.conf\n"
                 "ExecStartPost=/usr/bin/python3 -m cairnstone.vpnclient tun-up\n"
                 f"ExecStop=/usr/bin/wg-quick down {ETC}/{DEV_NAME}.conf\n")
    else:
        base += (f"Type=notify\nExecStart=/usr/sbin/openvpn --suppress-timestamps --config {ETC}/client.ovpn\n"
                 "Restart=always\nRestartSec=15\n")
    return base + "ExecStopPost=/usr/bin/python3 -m cairnstone.vpnclient net-down\n\n[Install]\nWantedBy=multi-user.target\n"


def refresh_units() -> str:
    return ("[Unit]\nDescription=Cairnstone VPN client: refresh container addresses\n\n[Service]\nType=oneshot\n"
            "Environment=CYN_STATE=/var/lib/cairnstone\nWorkingDirectory=/opt/cairnstone/backend\n"
            "ExecStart=/usr/bin/python3 -m cairnstone.vpnclient refresh\n")


def _install_openvpn() -> None:
    import shutil
    if DEV or shutil.which("openvpn"):
        return
    run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "openvpn"])
    run(["systemctl", "disable", "--now", "openvpn.service"], check=False)      # (Debian's own unit: not used)


def apply(c: dict) -> None:
    """Write the configuration and (re)start or stop the tunnel."""
    os.makedirs(ETC, mode=0o700, exist_ok=True)
    if not c["enabled"]:
        if not DEV:
            run(["systemctl", "disable", "--now", f"{UNIT}.service", f"{REFRESH_UNIT}.timer"], check=False)
        c_off = {**c, "enabled": False}
        save(c_off)
        if not DEV:
            net_down()
        return
    kind = "wg" if c["source"] == "custom" and c.get("custom_kind") == "wg" else "ovpn"
    if kind == "wg":
        conf, _, remotes = sanitize_wg(c["custom"])
        path = os.path.join(ETC, f"{DEV_NAME}.conf")
        fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(wg_final(conf, c))
        os.replace(path + ".new", path)
    else:
        server = c["server"]
        if server.startswith("auto:"):                 # (any server in the country: a different one each time it applies)
            import random
            pool = [x["id"] for x in servers(c["provider"]) if x["country"] == server[5:] or (not x["country"] and x["place"] == server[5:])]
            if not pool:
                raise HTTPException(400, "no servers in that country any more - choose another")
            server = random.choice(pool)
        text = c["custom"] if c["source"] == "custom" else provider_config(c["provider"], server)
        conf, _, remotes = sanitize_ovpn(text)
        _install_openvpn()
        for name, body in (("client.ovpn", ovpn_final(conf, c)), ("auth", f"{c['username']}\n{c['password']}\n")):
            fd = os.open(os.path.join(ETC, name + ".new"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(body)
            os.replace(os.path.join(ETC, name + ".new"), os.path.join(ETC, name))
    write_atomic(os.path.join(ETC, "remotes.json"), json.dumps(remotes))
    write_atomic(UNIT_FILE, unit_text(kind))
    if DEV:
        return
    write_atomic(f"/etc/systemd/system/{REFRESH_UNIT}.service", refresh_units())
    write_atomic(f"/etc/systemd/system/{REFRESH_UNIT}.timer",
                 "[Unit]\nDescription=Cairnstone VPN client: refresh container addresses\n\n[Timer]\nOnBootSec=2min\n"
                 "OnUnitActiveSec=1min\n\n[Install]\nWantedBy=timers.target\n")
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", f"{UNIT}.service"], check=False)
    run(["systemctl", "restart", f"{UNIT}.service"], check=False)
    if c["mode"] == "selected" and c["apps"].get("containers"):
        run(["systemctl", "enable", "--now", f"{REFRESH_UNIT}.timer"], check=False)
    else:
        run(["systemctl", "disable", "--now", f"{REFRESH_UNIT}.timer"], check=False)


def status() -> dict:
    if DEV:
        return {"running": False, "connected": False, "since": None, "address": None, "log": []}
    active = subprocess.run(["systemctl", "is-active", f"{UNIT}.service"], capture_output=True, text=True).stdout.strip()
    addr = None
    try:
        for a in json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "dev", DEV_NAME], capture_output=True, text=True).stdout or "[]"):
            for i in a.get("addr_info", []):
                addr = i.get("local")
    except ValueError:
        pass
    since = subprocess.run(["systemctl", "show", "-p", "ActiveEnterTimestampMonotonic", "--value", f"{UNIT}.service"],
                           capture_output=True, text=True).stdout.strip()
    try:
        since = int(time.time() - (time.monotonic() - int(since) / 1e6)) if since and since != "0" else None
    except ValueError:
        since = None
    log = subprocess.run(["journalctl", "-u", f"{UNIT}.service", "-n", "12", "--no-pager", "-o", "cat"],
                         capture_output=True, text=True).stdout.splitlines()
    return {"running": active in ("active", "activating"), "connected": bool(addr), "since": since if addr else None,
            "address": addr, "log": [ln[:300] for ln in log if "password" not in ln.lower()]}


# ---------- API ----------

@router.get("")
def get_client(_=Depends(require_admin)):
    from . import spk
    c = load()
    pkgs = []
    try:
        pkgs = [{"name": p["package"], "label": p["dname"]} for p in spk.installed_list() if not p.get("standin")]
    except Exception:  # noqa: BLE001
        pass
    containers = []
    if not DEV:
        r = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Networks}}"], capture_output=True, text=True)
        for ln in r.stdout.splitlines():
            n, _, nets = ln.partition("\t")
            containers.append({"name": n, "host_network": nets == "host"})
    return {**_view(c), "status": status(), "packages": pkgs, "containers": containers,
            "providers": [{"id": k, "name": v["name"], "login": v["login"], "free": bool(v.get("free"))} for k, v in PROVIDERS.items()]}


@router.get("/servers/{pid}")
def get_servers(pid: str, _=Depends(require_admin)):
    if pid not in PROVIDERS:
        raise HTTPException(404, "unknown provider")
    return servers(pid)


class ClientSettings(BaseModel):
    enabled: bool
    source: str = "provider"             # provider | custom
    provider: str = "ipvanish"
    server: str = ""
    country: str = ""
    username: str = ""
    password: str | None = None          # None = keep the saved one
    custom: str | None = None            # .ovpn or WireGuard text (None = keep)
    mode: str = "all"                    # all | selected
    killswitch: bool = False
    packages: list[str] = []
    containers: list[str] = []
    sources: list[str] = []


@router.put("")
def put_client(body: ClientSettings, request: Request, _=Depends(require_admin)):
    c = load()
    if body.source not in ("provider", "custom") or body.mode not in ("all", "selected"):
        raise HTTPException(400, "bad source or mode")
    if body.source == "provider" and body.provider not in PROVIDERS:
        raise HTTPException(400, "unknown provider")
    if len(body.username) > 200 or (body.password and len(body.password) > 200) or any(
            ch in (body.username + (body.password or "")) for ch in "\n\r\0"):
        raise HTTPException(400, "user name and password: one line each, up to 200 characters")
    for s in body.sources:
        try:
            ipaddress.IPv4Network(s, strict=False)
        except ValueError:
            raise HTTPException(400, f"{s}: an address or network, e.g. 10.1.1.240")
    for n in body.containers + body.packages:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", n):
            raise HTTPException(400, f"bad name {n!r}")
    c.update(enabled=body.enabled, source=body.source, provider=body.provider, server=body.server, country=body.country,
             username=body.username.strip(), mode=body.mode, killswitch=body.killswitch,
             apps={"packages": body.packages, "containers": body.containers, "sources": body.sources})
    if body.password is not None:
        c["password"] = body.password
    if body.custom is not None:
        text = body.custom.strip()
        if len(text) > 200_000:
            raise HTTPException(400, "that file is too large for a VPN configuration")
        c["custom_kind"] = "wg" if re.search(r"^\s*\[Interface\]", text, re.M) else "ovpn"
        (sanitize_wg if c["custom_kind"] == "wg" else sanitize_ovpn)(text)        # (refuses a bad file now)
        c["custom"] = text
    if body.enabled:
        if body.mode == "selected" and not (body.packages or body.containers or body.sources):
            raise HTTPException(400, "choose at least one app, container or address to send through the VPN")
        if body.source == "provider" and not body.server:
            raise HTTPException(400, "choose a server")
        if body.source == "custom" and not c.get("custom"):
            raise HTTPException(400, "upload a configuration file first")
        needs_login = body.source == "provider" and not PROVIDERS[body.provider].get("free")
        if needs_login and not (c["username"] and c.get("password")):
            raise HTTPException(400, f"enter {PROVIDERS[body.provider]['login']}")
    save(c)
    apply(c)
    return {**_view(c), "status": status()}


@router.get("/check")
def check_ip(_=Depends(require_admin)):
    """The address the internet sees through the tunnel (asks an outside service, through the tunnel only)."""
    if DEV:
        return {"ip": "203.0.113.7"}
    r = subprocess.run(["curl", "-s", "-m", "12", "--interface", DEV_NAME, "https://api.ipify.org"], capture_output=True, text=True)
    ip = r.stdout.strip()
    if r.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F.:]{3,45}", ip):
        raise HTTPException(502, "no answer through the tunnel - is it connected?")
    return {"ip": ip}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"net-up": net_up, "net-down": net_down, "tun-up": tun_up, "tun-down": tun_down, "refresh": refresh}.get(
        cmd, lambda: sys.exit("usage: python3 -m cairnstone.vpnclient net-up|net-down|tun-up|tun-down|refresh"))()


@router.get("/badge")
def badge(_=Depends(require_admin)):
    """What the desktop shows: is the VPN on, connected, and for the whole NAS or which apps (cheap: no logs)."""
    c = load()
    if not c["enabled"]:
        return {"enabled": False}
    st = {"connected": DEV, "addr": "10.0.0.2" if DEV else ""}
    if not DEV:
        try:
            for a in json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "dev", DEV_NAME],
                                               capture_output=True, text=True).stdout or "[]"):
                for i in a.get("addr_info", []):
                    st.update(connected=True, addr=i.get("local", ""))
        except ValueError:
            pass
    # the address the internet sees: asked through the tunnel, at most every 5 minutes or when the tunnel changes
    ip = ""
    if st["connected"]:
        if _BADGE_IP["addr"] == st["addr"] and time.time() - _BADGE_IP["t"] < 300:
            ip = _BADGE_IP["ip"]
        else:
            try:
                ip = _tunnel_ip()
            except HTTPException:
                ip = ""
            _BADGE_IP.update(addr=st["addr"], t=time.time(), ip=ip)
    server, kind = "", "WireGuard" if c["source"] == "custom" and c.get("custom_kind") == "wg" else "OpenVPN"
    try:
        with open(os.path.join(ETC, "remotes.json")) as f:
            r = json.load(f)[0]
        server = str(r[0])
        kind += f" · {str(r[2]).upper()}" if len(r) > 2 and r[2] else ""
    except (OSError, ValueError, IndexError, KeyError, TypeError):
        server = "nl-ams.example.net" if DEV else ""
    apps = c.get("apps") or {}
    names = []
    if c["mode"] == "selected":
        labels = {}
        try:
            from . import spk
            labels = {p["package"]: p["dname"] for p in spk.installed_list()}
        except Exception:  # noqa: BLE001
            pass
        names = [labels.get(p, p) for p in apps.get("packages", [])] + list(apps.get("containers", []))
        names += [f"{len(apps['sources'])} device(s)"] if apps.get("sources") else []
    via = "custom" if c["source"] == "custom" else PROVIDERS.get(c["provider"], {}).get("name", c["provider"])
    return {"enabled": True, "connected": st["connected"], "mode": c["mode"], "apps": names, "via": via,
            "where": c.get("country") or "", "killswitch": bool(c.get("killswitch")), "public_ip": ip,
            "server": server, "kind": kind}


_BADGE_IP = {"addr": None, "t": 0.0, "ip": ""}


def _tunnel_ip() -> str:
    return check_ip(None)["ip"]
