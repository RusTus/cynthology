"""The NAS's own screen (tty1): a status page that says where to manage the NAS from, and - after an
administrator signs in - a menu for what has to work before the web interface does: the network address
(with the same automatic undo as the web page), a network test, the web interface, passwords, updates,
restart. Alt+F2 still gives a plain login.

Run by getty@tty1 (see /etc/systemd/system/getty@tty1.service.d/cairnstone-console.conf) as
/usr/lib/cairnstone/console. CYN_DEV=1: made-up data and no changes, for screenshots and tests.
"""
from __future__ import annotations

import curses
import hashlib
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import threading
import time

from .util import DEV

UI_PORT = 5001
IDLE_LOCK = 600                       # signed-in menu goes back to the status page after 10 minutes untouched
VIRTUAL = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg", "tailscale", "vnet", "macvtap")


# The NAS's own monitor is the Linux text console. With the Terminus font loaded (see load_font) it has
# ● √ ┃ ♦ and the like; without it, plain stand-ins. Terminals over SSH show the nicer ones.
def symbols(term: str, encoding: str, font: bool = False) -> dict:
    if (term.startswith("linux") and not font) or "utf" not in encoding.lower().replace("-", ""):
        return {"dot": "*", "ok": "+", "bad": "x", "ell": "...", "sep": "-", "box": None, "full": "#", "empty": "-",
                "diamond": "*", "bar": "|"}
    fancy = {"dot": "●", "ok": "√", "bad": "×", "ell": "…", "sep": "·", "box": "─│┌┐└┘", "full": "█", "empty": "░",
             "diamond": "♦", "bar": "┃"}
    if term.startswith("linux"):
        fancy["box"] = None
    return fancy


SYM = symbols(os.environ.get("TERM", "linux"), "utf-8")


# ---------- small pure helpers (unit tested) ----------

def fmt_bytes(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1000 or u == "PB":
            return f"{n:.0f} {u}" if u in ("B", "KB") or n >= 100 else f"{n:.1f} {u}"
        n /= 1000
    return ""


def fmt_uptime(sec: float) -> str:
    d, rest = divmod(int(sec), 86400)
    h, rest = divmod(rest, 3600)
    return f"{d}d {h}h" if d else f"{h}h {rest // 60}m"


def fmt_speed(mbit: int | None) -> str:
    if not mbit:
        return ""
    return f"{mbit // 1000} Gb/s" if mbit >= 1000 and mbit % 1000 == 0 else f"{mbit / 1000:.1f} Gb/s" if mbit >= 1000 else f"{mbit} Mb/s"


def fingerprint(der: bytes, short: bool = False) -> str:
    h = hashlib.sha256(der).hexdigest().upper()
    parts = [h[i:i + 2] for i in range(0, len(h), 2)]
    return ":".join(parts[:3]) + f":{SYM['ell']}:" + ":".join(parts[-3:]) if short else ":".join(parts)


def bar(frac: float, width: int) -> str:
    n = max(0, min(width, round(frac * width)))
    return SYM["full"] * n + SYM["empty"] * (width - n)


def valid_cidr(s: str) -> bool:
    try:
        i = ipaddress.ip_interface(s.strip())
        return i.version == 4 and "/" in s and 8 <= i.network.prefixlen <= 30 and not i.ip.is_loopback
    except ValueError:
        return False


def valid_ip(s: str) -> bool:
    try:
        return ipaddress.ip_address(s.strip()).version == 4
    except ValueError:
        return False


def form_errors(mode: str, addr: str, gw: str, dns: str) -> str:
    """What's wrong with the network form, or "" (pure)."""
    if mode == "dhcp":
        return ""
    if not valid_cidr(addr):
        return "Address: give it with its network size, e.g. 192.168.1.50/24"
    if gw and not valid_ip(gw):
        return "Gateway: an address like 192.168.1.1"
    if gw and ipaddress.ip_address(gw) not in ipaddress.ip_interface(addr).network:
        return "Gateway: it must be in the same network as the address"
    bad = [d for d in dns.split() if not valid_ip(d)]
    if bad:
        return f"DNS: {bad[0]} isn't an address (separate several with spaces)"
    return ""


def with_port(cfg: dict, port: str, mode: str, addr: str, gw: str, dns: str) -> dict:
    """The saved network settings with one port changed (pure)."""
    nics = []
    for n in cfg.get("nics", []):
        if n["name"] == port:
            n = {**n, "enabled": True, "ipv4": {"mode": mode, "address": addr.strip() if mode == "static" else "",
                                                 "gateway": gw.strip() if mode == "static" else ""}}
        nics.append(n)
    return {**cfg, "nics": nics, "dns": dns.split() if mode == "static" else cfg.get("dns", [])}


# ---------- what the status page shows ----------

def _sh(cmd: list[str], timeout: float = 5) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _active(unit: str) -> bool:
    return _sh(["systemctl", "is-active", unit]) == "active"


def demo() -> dict:
    return {"version": "1.21.68", "host": "FAGIN", "fqdn": "fagin.example.lan", "ip": "192.0.2.50",
            "fp": f"4F:9A:1C:{SYM['ell']}:8E:C2:71", "fp_full": fingerprint(b"demo"),
            "port": {"name": "enp3s0", "carrier": True, "speed": 1000, "addr": "192.0.2.50/24", "mode": "DHCP"},
            "ports": ["enp3s0", "enp4s0"], "gateway": "192.0.2.1", "dns": ["192.0.2.1", "1.1.1.1"],
            "services": [("Web interface", True), ("File sharing (SMB)", True), ("Snapshots", True)],
            "updates": "automatic, 3:30 AM", "uptime": fmt_uptime(3 * 86400 + 4 * 3600),
            "volumes": [("VOLUME1", 0.30, 4.1e12, 12e12), ("NVME", 0.004, 1.99e12, 2e12)],
            "drives": "6 drives, all healthy",
            "issues": [{"level": "warning", "title": "VOLUME1 will be full in about 17 days"}]}


def gather() -> dict:
    if DEV:
        return demo()
    import psutil
    from . import network
    d: dict = {"version": open("/etc/cairnstone-release").read().strip() if os.path.exists("/etc/cairnstone-release") else "dev",
               "host": socket.gethostname().upper(), "fqdn": socket.getfqdn() if "." in socket.getfqdn() else ""}
    st = network.status()
    cfg = network.current_config()
    modes = {n["name"]: n["ipv4"]["mode"] for n in cfg.get("nics", [])} | {b["name"]: b["ipv4"]["mode"] for b in cfg.get("bonds", [])}
    ifs = [i for i in st["interfaces"] if not i["name"].startswith(VIRTUAL) and not i["master"]]
    dev = _sh(["ip", "-4", "route", "show", "default"]).split(" dev ")[1].split()[0] if " dev " in _sh(["ip", "-4", "route", "show", "default"]) else ""
    main = next((i for i in ifs if i["name"] == dev), None) or next((i for i in ifs if i["ipv4"]), None) or (ifs[0] if ifs else None)
    d["ports"] = network.physical_nics()
    if main:
        d["port"] = {"name": main["name"], "carrier": main["carrier"], "speed": main["speed"], "addr": (main["ipv4"] or [""])[0],
                     "mode": {"static": "Fixed", "dhcp": "DHCP"}.get(modes.get(main["name"], "dhcp"), "")}
        d["ip"] = (main["ipv4"] or [""])[0].split("/")[0]
    else:
        d["port"], d["ip"] = None, ""
    d["gateway"], d["dns"] = st["gateway"], [x for x in st["dns"] if not x.startswith("127.")]
    try:
        from . import tls
        der = ssl.PEM_cert_to_DER_cert(open(tls.CERT).read())
        d["fp"], d["fp_full"] = fingerprint(der, short=True), fingerprint(der)
    except (OSError, ValueError, ImportError):
        d["fp"] = d["fp_full"] = ""
    d["services"] = [("Web interface", _active("cairnstone-ui")), ("File sharing (SMB)", _active("smbd"))]
    d["updates"] = "automatic" if _sh(["systemctl", "is-enabled", "cairnstone-autoupdate.timer"]) == "enabled" else "by hand"
    d["uptime"] = fmt_uptime(time.time() - psutil.boot_time())
    vols = []
    for p in psutil.disk_partitions(all=False):
        if re.fullmatch(r"/volume\w+", p.mountpoint):
            try:
                u = psutil.disk_usage(p.mountpoint)
                vols.append((p.mountpoint[1:].upper(), u.used / u.total if u.total else 0, u.free, u.total))
            except OSError:
                pass
    d["volumes"] = sorted(set(vols))
    disks = [x for x in _sh(["lsblk", "-dn", "-o", "NAME,TYPE"]).splitlines() if x.endswith(" disk") and not x.startswith(("zram", "loop"))]
    bad = {i["key"].split("-")[1] for i in HEALTH.issues if i.get("key", "").startswith("disk-") and i["key"].count("-") >= 2}
    d["drives"] = f"{len(disks)} drive{'s' * (len(disks) != 1)}" + \
        (f", {len(bad)} need{'s' * (len(bad) == 1)} attention" if bad else ", all healthy" if HEALTH.issues is not None and HEALTH.started else "")
    d["issues"] = HEALTH.issues
    return d


class Health:
    """The health checks (as the web page's System Health) take a while: kept fresh in the background."""
    def __init__(self):
        self.issues: list[dict] = []
        self.started = False

    def start(self):
        if self.started or DEV:
            return
        self.started = True

        def loop():
            while True:
                try:
                    from . import health
                    order = {"critical": 0, "warning": 1}
                    self.issues = sorted(({**v, "key": k} for k, v in health.collect().items()),
                                         key=lambda i: order.get(i.get("level"), 2))
                except Exception:  # noqa: BLE001  (the console must never die of a check)
                    pass
                time.sleep(120)
        threading.Thread(target=loop, daemon=True).start()


HEALTH = Health()


# ---------- drawing ----------
# The Cairnstone family's console look (shared with Cairnstone Web Filter): flat panels on a dark background, no
# line boxes. On the NAS's own screen the console's 16 colours are redefined to the web interface's dark palette
# (ESC ] P) and a Terminus font sized to the screen is loaded; over SSH the nearest 256 colours are used.
HEX = ["12171d", "ff7a68", "3cc98d", "f7b545", "1b222b", "2a3440", "2fb6c9", "c9d1da",
       "7d8895", "ff7a68", "3cc98d", "f7b545", "5b97cc", "a184e6", "2fb6c9", "ffffff"]
P_BG, P_RED, P_GREEN, P_AMBER, P_PANEL, P_FIELD, P_TEAL, P_TEXT = range(8)
P_DIM, P_RED_T, P_GREEN_T, P_AMBER_T, P_BLUE, P_PURPLE, P_TEAL_T, P_WHITE = range(8, 16)

# colour pairs: text roles 1-8 on the background; +10 on a panel; +30 on a field. 21-27: solid blocks.
C_TEXT, C_MUTED, C_WHITE, C_ACCENT, C_OK, C_WARN, C_BAD, C_LINK = range(1, 9)
ROLE_FG = {C_TEXT: P_TEXT, C_MUTED: P_DIM, C_WHITE: P_WHITE, C_ACCENT: P_TEAL_T, C_OK: P_GREEN_T,
           C_WARN: P_AMBER_T, C_BAD: P_RED_T, C_LINK: P_BLUE}
ON_PANEL, ON_FIELD = 10, 30
C_SEL, C_OK_B, C_WARN_B, C_BAD_B, C_FIELD, C_FIELD_DIM, C_FIELD_ACCENT = range(21, 28)
C_PANEL = C_TEXT + ON_PANEL
C_HEAD = C_PANEL                      # (the top and bottom bars are panels)
SOLID = {C_SEL: (P_BG, P_TEAL), C_OK_B: (P_BG, P_GREEN), C_WARN_B: (P_BG, P_AMBER), C_BAD_B: (P_BG, P_RED),
         C_FIELD: (P_WHITE, P_FIELD), C_FIELD_DIM: (P_DIM, P_FIELD), C_FIELD_ACCENT: (P_TEAL_T, P_FIELD)}
_PAIR_BOLD: set[int] = set()          # pairs whose bright colour needs A_BOLD (the Linux console has 8 colours)


def _x256(hexv: str) -> int:
    """The nearest xterm-256 colour (cube or grey ramp)."""
    r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    steps = [0, 95, 135, 175, 215, 255]
    ci = [min(range(6), key=lambda k, v=v: abs(steps[k] - v)) for v in (r, g, b)]
    cube = 16 + 36 * ci[0] + 6 * ci[1] + ci[2]
    cd = sum((steps[c] - v) ** 2 for c, v in zip(ci, (r, g, b)))
    gi = max(0, min(23, round(((r + g + b) / 3 - 8) / 10)))
    gv = 8 + 10 * gi
    gd = sum((gv - v) ** 2 for v in (r, g, b))
    return 232 + gi if gd < cd else cube


def palette_escape() -> str:
    """Linux console: set its 16 colours to the family palette."""
    return "".join(f"\x1b]P{i:X}{h}" for i, h in enumerate(HEX))


def init_colors(linux: bool | None = None) -> None:
    curses.start_color()
    if linux is None:
        linux = os.environ.get("TERM", "").startswith("linux")
    many = not linux and curses.COLORS >= 256

    def col(p: int) -> tuple[int, bool]:
        if many:
            return _x256(HEX[p]), False
        return p % 8, p >= 8          # (8-15 = 0-7 drawn bold)

    def pair(n: int, fg: int, bg: int) -> None:
        f, bold = col(fg)
        b, _ = col(bg)
        curses.init_pair(n, f, b)
        if bold:
            _PAIR_BOLD.add(n)

    _PAIR_BOLD.clear()
    for role, fg in ROLE_FG.items():
        pair(role, fg, P_BG)
        pair(role + ON_PANEL, fg, P_PANEL)
        pair(role + ON_FIELD, fg, P_FIELD)
    for n, (fg, bg) in SOLID.items():
        pair(n, fg, bg)


def cp(n: int) -> int:
    try:
        return curses.color_pair(n) | (curses.A_BOLD if n in _PAIR_BOLD else 0)
    except curses.error:              # (no colours: tests, dumb terminals)
        return 0


def _surface(win, y: int, x: int) -> int:
    """What a cell is painted on: 0 background, ON_PANEL, ON_FIELD."""
    try:
        n = curses.pair_number(win.inch(y, x) & curses.A_COLOR)
    except (curses.error, AttributeError, TypeError):
        return 0
    if 11 <= n <= 18:
        return ON_PANEL
    if 31 <= n <= 38 or n in (C_FIELD, C_FIELD_DIM, C_FIELD_ACCENT):
        return ON_FIELD
    return 0


def put(win, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr that never raises: clipped to the window. Text colours (C_TEXT..C_LINK, or plain/bold/dim) keep the
    panel or field they are written on; solid pairs (C_SEL...) are drawn as given."""
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w or x < 0:
        return
    text = text[: max(0, w - x - (1 if y == h - 1 else 0))]
    try:
        n = curses.pair_number(attr & curses.A_COLOR)
    except (curses.error, TypeError):
        n = 0
    if n <= 8:                                     # a text role: pick it for what is underneath
        role = n or C_TEXT
        if role == C_TEXT and attr & curses.A_BOLD and n not in _PAIR_BOLD:
            role = C_WHITE                         # (bold plain text = a value: white)
        if attr & curses.A_DIM:
            role = C_MUTED
        rest = attr & ~(curses.A_COLOR | curses.A_BOLD | curses.A_DIM)
        attr = cp(role + _surface(win, y, max(0, x))) | rest
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass


def fill(win, y: int, x: int, h: int, w: int, pair: int = C_PANEL) -> None:
    H, W = win.getmaxyx()
    for yy in range(max(0, y), min(H, y + h)):
        xx = max(0, x)
        n = min(W, x + w) - xx - (1 if yy == H - 1 and x + w >= W else 0)
        if n > 0:
            try:
                win.addstr(yy, xx, " " * n, cp(pair))
            except curses.error:
                pass


def frame(win, y: int, x: int, h: int, w: int, title: str = "", pad: int = 3) -> None:
    """A panel: a flat block a shade lighter than the background, its title in teal capitals."""
    fill(win, y, x, h, w)
    if title:
        put(win, y + 1, x + pad, title.upper(), cp(C_ACCENT))


def popup(win, y: int, x: int, h: int, w: int, title: str = "") -> None:
    """A box over a page: a margin of background around a panel with a teal edge."""
    fill(win, y - 1, x - 2, h + 2, w + 4, C_TEXT)
    frame(win, y, x, h, w, title)
    fill(win, y, x, h, 1, C_SEL)


def header(win, left: str, right: str, sub: str = "") -> None:
    h, w = win.getmaxyx()
    fill(win, 0, 0, 1, w)
    name, _, rest = left.partition(" ")
    x = 2
    put(win, 0, x, SYM["diamond"] + " ", cp(C_ACCENT))
    put(win, 0, x + 2, name, cp(C_WHITE))
    put(win, 0, x + 2 + len(name), " " + rest if rest else "", cp(C_TEXT))
    if sub:
        put(win, 0, x + 3 + len(left), f"  /  {sub}", cp(C_MUTED))
    put(win, 0, w - len(right) - 2, right, cp(C_MUTED))


def footer(win, keys: list[tuple[str, str]], right: str = "") -> None:
    h, w = win.getmaxyx()
    fill(win, h - 1, 0, 1, w)
    x = 2
    for k, what in keys:
        put(win, h - 1, x, k, cp(C_ACCENT))
        put(win, h - 1, x + len(k) + 2, what, cp(C_MUTED))
        x += len(k) + len(what) + 8
    if right:
        put(win, h - 1, w - len(right) - 2, right, cp(C_MUTED))


def dot(ok: bool | None) -> tuple[str, int]:
    return (SYM["dot"], cp(C_OK)) if ok else (SYM["dot"], cp(C_BAD)) if ok is False else (SYM["dot"], cp(C_WARN))


def badge(win, y: int, x: int, text: str, kind: int = C_OK_B) -> int:
    put(win, y, x, f" {text} ", cp(kind))
    return x + len(text) + 2


def meter(win, y: int, x: int, frac: float, width: int) -> int:
    """A usage bar drawn in colour, not characters: teal, amber from 80 %, red from 90 %, on a field."""
    n = max(0, min(width, round(frac * width)))
    if frac > 0 and n == 0:
        n = 1
    put(win, y, x, " " * n, cp(C_BAD_B if frac >= .9 else C_WARN_B if frac >= .8 else C_SEL))
    put(win, y, x + n, " " * (width - n), cp(C_FIELD))
    return C_BAD if frac >= .9 else C_WARN if frac >= .8 else C_ACCENT


def panel_rows(win, y: int, x: int, rows, label_w: int) -> None:
    for i, (k, parts) in enumerate(rows):
        put(win, y + i, x, k, cp(C_MUTED))
        xx = x + label_w
        for t, a in parts:
            if isinstance(a, tuple):               # (a badge)
                xx = badge(win, y + i, xx, t, a[0])
                continue
            put(win, y + i, xx, t, a)
            xx += len(t)


def draw_status(win, d: dict) -> None:
    win.erase()
    H, W = win.getmaxyx()
    fill(win, 0, 0, H, W, C_TEXT)
    header(win, "Cairnstone NAS", f"version {d['version']}")
    w = min(W - 6, 98)
    x0 = (W - w) // 2
    vols = d.get("volumes", [])
    nv = max(len(vols), 1)
    fp_full = d.get("fp_full") or ""
    fp_w = w - 24
    fp_lines = [fp_full[:47], fp_full[48:]] if len(fp_full) == 95 and fp_w >= 47 else []
    need = 6 + max(1, len(fp_lines)) + 1 + 10 + nv + 5 + 2
    room = H - 2 - need
    if room < 0 and fp_lines:
        fp_lines, room = [], room + len(fp_lines) - 1
    y = 2 + max(0, min(2, room // 3))
    put(win, y, x0, "Manage this NAS from a browser on your network", cp(C_MUTED))
    y += 2
    if d.get("ip"):
        url = f"   https://{d['ip']}:{UI_PORT}   "
        put(win, y, x0, url, cp(C_SEL))
        if d.get("fqdn"):
            alt = f"https://{d['fqdn']}:{UI_PORT}"
            if x0 + len(url) + 7 + len(alt) <= x0 + w:
                put(win, y, x0 + len(url) + 3, "or", cp(C_MUTED))
                put(win, y, x0 + len(url) + 7, alt, cp(C_LINK))
            else:
                y += 1
                put(win, y, x0, "or", cp(C_MUTED))
                put(win, y, x0 + 4, alt, cp(C_LINK))
    else:
        put(win, y, x0, " No network address yet: check the cable, or set one (Enter, Network address) ", cp(C_WARN_B))
    y += 2
    if fp_lines:
        put(win, y, x0, "Certificate (SHA-256)", cp(C_MUTED))
        for ln in fp_lines:
            put(win, y, x0 + 24, ln, cp(C_TEXT))
            y += 1
        y += 1
    elif d.get("fp"):
        put(win, y, x0, "Certificate (SHA-256)", cp(C_MUTED))
        put(win, y, x0 + 24, d["fp"], cp(C_TEXT))
        y += 2

    # NETWORK | SYSTEM
    narrow = w < 90
    gap, pad = (2, 2) if narrow else (4, 3)
    pw = (w - gap) // 2
    p = d.get("port")
    rows = []
    if p:
        ch, at = dot(p["carrier"])
        rows.append(("Port", [(p["name"], cp(C_WHITE)), ("   ", 0),
                              (f"{ch} " + (fmt_speed(p["speed"]) or "link" if p["carrier"] else "no cable"), at)]))
        rows.append(("Address", [(p["addr"] or "none", cp(C_WHITE)), (f"   {p['mode']}", cp(C_MUTED))]))
    else:
        rows.append(("Port", [("no network port found", cp(C_BAD))]))
    rows.append(("Gateway", [(d.get("gateway") or "none", cp(C_WHITE))]))
    rows.append(("DNS", [("  ".join(d.get("dns", [])[:2]) or "none", cp(C_WHITE))]))
    srows = [("Server name", [(d["host"], cp(C_WHITE))])]
    for name, ok in d.get("services", [])[:2]:
        srows.append((name.split(" (")[0], [("Running", (C_OK_B,))] if ok else [("Stopped", (C_BAD_B,))]))
    srows.append(("Updates", [(d.get("updates", ""), cp(C_TEXT))]))
    srows.append(("Uptime", [(d.get("uptime", ""), cp(C_TEXT))]))
    ph = max(len(rows), len(srows)) + 4
    frame(win, y, x0, ph, pw, "Network", pad)
    frame(win, y, x0 + pw + gap, ph, w - pw - gap, "System", pad)
    panel_rows(win, y + 3, x0 + pad, rows, 10 + pad)
    panel_rows(win, y + 3, x0 + pw + gap + pad, srows, 12 + pad)
    y += ph + 1

    # STORAGE
    show = vols[: max(1, H - y - 8)]
    sh = max(len(show), 1) + 4 + (1 if len(show) < len(vols) else 0)
    frame(win, y, x0, sh, w, "Storage", pad)
    put(win, y + 1, x0 + w - pad - len(d.get("drives", "")), d.get("drives", ""),
        cp(C_OK) if "healthy" in d.get("drives", "") else cp(C_WARN))
    tail = 26
    bw = max(10, w - 2 * pad - 12 - 7 - tail)
    for i, (name, frac, free, total) in enumerate(show):
        yy = y + 3 + i
        put(win, yy, x0 + pad, name[:10], cp(C_WHITE))
        role = meter(win, yy, x0 + pad + 12, frac, bw)
        put(win, yy, x0 + pad + 13 + bw, f"{frac * 100:4.0f}%", cp(role))
        put(win, yy, x0 + pad + 20 + bw, f"{fmt_bytes(free)} free of {fmt_bytes(total)}"[:tail], cp(C_MUTED))
    if not vols:
        put(win, y + 3, x0 + pad, "No storage pool yet: create one in Storage Manager (web interface)", cp(C_MUTED))
    if len(show) < len(vols):
        put(win, y + 3 + len(show), x0 + pad, f"and {len(vols) - len(show)} more in Storage Manager", cp(C_MUTED))
    y += sh + 1

    # health
    iss = d.get("issues", [])
    if iss:
        for i, it in enumerate(iss[: max(1, min(3, H - 2 - y))]):
            bad = it.get("level") == "critical"
            badge(win, y + i, x0, "!", C_BAD_B if bad else C_WARN_B)
            put(win, y + i, x0 + 5, it.get("title", "")[: w - 5], cp(C_BAD) if bad else cp(C_WARN))
        n = min(len(iss), max(1, min(3, H - 2 - y)))
        if len(iss) > n and y + n < H - 1:
            put(win, y + n, x0 + 5, f"and {len(iss) - n} more: details in the web interface", cp(C_MUTED))
    else:
        badge(win, y, x0, SYM["ok"], C_OK_B)
        put(win, y, x0 + 5, "Everything is healthy", cp(C_OK))
    footer(win, [("Enter", "menu"), ("Alt+F2", "shell login")], time.strftime("%a %-d %b  %H:%M"))


# ---------- input widgets ----------

class Field:
    def __init__(self, label: str, value: str = "", secret: bool = False, width: int = 30):
        self.label, self.value, self.secret, self.width = label, value, secret, width

    def draw(self, win, y: int, x: int, focus: bool) -> None:
        if focus:
            put(win, y, x - 2, SYM["bar"], cp(C_ACCENT))
        put(win, y, x, self.label, cp(C_ACCENT) if focus else cp(C_MUTED))
        shown = ("*" * len(self.value) if self.secret else self.value)[-(self.width - 3):]
        put(win, y, x + 14, " " + shown.ljust(self.width - 1), cp(C_FIELD))
        if focus:
            try:
                curses.curs_set(1)
                win.move(y, x + 15 + len(shown))
            except curses.error:
                pass

    def key(self, k) -> None:
        if k in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
            self.value = self.value[:-1]
        elif isinstance(k, str) and k.isprintable() and len(self.value) < 120:
            self.value += k


class Buttons:
    """A row of buttons. choice=True: one of several options (port, DHCP/Fixed) - the chosen one stays teal."""
    def __init__(self, labels: list[str], choice: bool = False):
        self.labels, self.sel, self.choice = labels, 0, choice

    def draw(self, win, y: int, x: int, focus: bool) -> None:
        if focus:
            put(win, y, x - 2, SYM["bar"], cp(C_ACCENT))
        for i, lab in enumerate(self.labels):
            chosen = i == self.sel
            if chosen and (focus or self.choice):
                at = cp(C_SEL)
            else:
                at = cp(C_FIELD)
            put(win, y, x, f"  {lab}  ", at)
            x += len(lab) + 6

    def key(self, k) -> None:
        if k in (curses.KEY_LEFT, curses.KEY_RIGHT):
            self.sel = (self.sel + (1 if k == curses.KEY_RIGHT else -1)) % len(self.labels)


def getkey(win):
    try:
        k = win.get_wch()
    except curses.error:
        return None
    return {"\n": "ENTER", "\r": "ENTER", curses.KEY_ENTER: "ENTER", "\t": "TAB", curses.KEY_BTAB: "BTAB", "\x1b": "ESC"}.get(k, k)


# ---------- the console ----------

MENU = ["Network address", "Test the network", "Web interface", "Passwords", "Updates", "Storage",
        "Restart or shut down", "Shell"]


class Console:
    def __init__(self, win):
        self.win = win
        self.data = gather()
        self.user = ""                 # signed-in administrator (menu), "" = status page
        self.last_key = time.time()
        self.msg: tuple[str, int] = ("", 0)
        self.fails = 0
        self.repaint = 0.0

    # --- loops ---
    def run(self) -> None:
        while True:
            self.status_loop()
            if self.sign_in():
                self.menu_loop()
            self.user = ""

    def status_loop(self) -> None:
        self.win.timeout(1000)
        last = 0.0
        while True:
            if time.time() - last > 5:
                try:
                    self.data = gather()
                except Exception:  # noqa: BLE001
                    pass
                last = time.time()
            curses.curs_set(0)
            if time.time() - getattr(self, "repaint", 0.0) > 30:   # (repaint all now and then: anything written past us is gone)
                self.win.clearok(True)
                self.repaint = time.time()
            draw_status(self.win, self.data)
            self.win.refresh()
            k = getkey(self.win)
            if k == "ENTER":
                return
            if k == curses.KEY_RESIZE:
                self.win.erase()

    # --- sign in ---
    def sign_in(self) -> bool:
        from . import auth
        fields = [Field("User", ""), Field("Password", "", secret=True)]
        btn = Buttons(["Sign in", "Cancel"])
        focus, err = 0, ""
        self.win.timeout(1000)
        start = time.time()
        while True:
            if time.time() - start > 120:
                return False
            W = self.win
            W.erase()
            H, Wd = W.getmaxyx()
            header(W, "Cairnstone NAS", self.data["host"], "Console")
            bw, bh = min(64, Wd - 4), 14
            y0, x0 = max(2, (H - bh) // 2 - 1), max(0, (Wd - bw) // 2)
            frame(W, y0, x0, bh, bw, "Sign in", 4)
            put(W, y0 + 2, x0 + 4, "An administrator of this NAS", cp(C_MUTED))
            curses.curs_set(0)
            btn.draw(W, y0 + 8, x0 + 18, focus == 2)
            if err:
                put(W, y0 + 10, x0 + 4, err[: bw - 8], cp(C_BAD))
            for i, f in enumerate(sorted(range(2), key=lambda j: j == focus)):     # (focused last: its cursor)
                fields[f].draw(W, y0 + 4 + f * 2, x0 + 4, focus == f)
            footer(W, [("Tab", "next field"), ("Enter", "sign in"), ("Esc", "back to status")])
            if focus == 2:
                curses.curs_set(0)
            W.refresh()
            k = getkey(W)
            if k is None:
                continue
            if k == "ESC":
                return False
            if k in ("TAB", curses.KEY_DOWN):
                focus = (focus + 1) % 3
            elif k in ("BTAB", curses.KEY_UP):
                focus = (focus - 1) % 3
            elif k == "ENTER":
                if focus == 2 and btn.sel == 1:
                    return False
                if focus == 0:
                    focus = 1
                    continue
                user, pw = fields[0].value.strip(), fields[1].value
                if not user or not pw:
                    err = "Type the user name and password."
                    continue
                put(W, y0 + 10, x0 + 4, "Checking...".ljust(bw - 8), cp(C_MUTED))
                W.refresh()
                ok = auth._pam_ok(user, pw) and auth._is_admin(user)
                if ok and not DEV:
                    from . import twofa
                    if twofa.enabled(user):
                        ok = self.ask_code(user)
                fields[1].value = ""
                if ok:
                    self.user, self.fails = user, 0
                    self.last_key = time.time()
                    return True
                self.fails += 1
                time.sleep(min(30, 2 ** self.fails))          # (guessing at the keyboard gets slow fast)
                err = "That user name and password aren't an administrator's on this NAS."
                focus = 1
            else:
                if focus < 2:
                    fields[focus].key(k)
                else:
                    btn.key(k)

    def ask_code(self, user: str) -> bool:
        from . import twofa
        code = self.prompt("2-STEP VERIFICATION", "The 6-digit code from your authenticator app (or a backup code)", "Code")
        return bool(code) and twofa.verify(user, code.strip())

    def prompt(self, title: str, text: str, label: str, secret: bool = False) -> str | None:
        f = Field(label, secret=secret)
        while True:
            W = self.win
            H, Wd = W.getmaxyx()
            bw, bh = min(Wd - 6, 68), 9
            y0, x0 = max(2, (H - bh) // 2), max(2, (Wd - bw) // 2)
            popup(W, y0, x0, bh, bw, title)
            put(W, y0 + 3, x0 + 4, text[: bw - 8], cp(C_MUTED))
            f.draw(W, y0 + 5, x0 + 4, True)
            W.refresh()
            k = getkey(W)
            if k == "ESC":
                return None
            if k == "ENTER":
                return f.value
            if k is not None:
                f.key(k)

    # --- menu ---
    def menu_loop(self) -> None:
        sel = 0
        pages = [self.page_network, self.page_test, self.page_web, self.page_passwords, self.page_updates,
                 self.page_storage, self.page_power, self.page_shell]
        self.win.timeout(1000)
        while True:
            if time.time() - self.last_key > IDLE_LOCK:
                return
            self.draw_menu(sel, None)
            k = getkey(self.win)
            if k is None:
                continue
            self.last_key = time.time()
            if k == "ESC":
                return
            if k == curses.KEY_UP:
                sel = (sel - 1) % len(MENU)
            elif k == curses.KEY_DOWN:
                sel = (sel + 1) % len(MENU)
            elif k in ("ENTER", "TAB", curses.KEY_RIGHT):
                if pages[sel]() == "lock":
                    return

    def draw_menu(self, sel: int, body, active: bool = False) -> tuple[int, int, int, int]:
        """Menu on the left, page box on the right; returns the page box (y, x, h, w)."""
        W = self.win
        W.erase()
        if time.time() - getattr(self, "repaint", 0.0) > 30:
            W.clearok(True)
            self.repaint = time.time()
        curses.curs_set(0)
        H, Wd = W.getmaxyx()
        header(W, "Cairnstone NAS", self.user, "Console")
        cw = min(Wd - 4, 110)
        x0 = (Wd - cw) // 2
        mw = 28
        step = 2 if H >= len(MENU) * 2 + 6 else 1
        frame(W, 2, x0, len(MENU) * step + 1, mw)
        for i, m in enumerate(MENU):
            yy = 3 + i * step
            if i == sel:
                put(W, yy, x0 + 1, SYM["bar"], cp(C_ACCENT) if not active else cp(C_MUTED))
                put(W, yy, x0 + 3, (" " + m).ljust(mw - 3), cp(C_SEL) if not active else cp(C_FIELD))
            else:
                put(W, yy, x0 + 4, m, cp(C_TEXT))
        bx, bw = x0 + mw + 3, cw - mw - 3
        bh = H - 4
        frame(W, 2, bx, bh, bw)
        if body:
            body(2, bx, bh, bw)
        else:
            put(W, 3, bx + 3, MENU[sel].upper(), cp(C_ACCENT))
            put(W, 4, bx + 3, PAGE_INTRO[sel][: bw - 6], cp(C_MUTED))
            put(W, 6, bx + 3, "Enter to open", cp(C_MUTED))
        msg, until = self.msg
        if msg and time.time() < until:
            put(W, H - 4, bx + 3, msg[: bw - 6], cp(C_OK))
        footer(W, [("Up/Down", "choose"), ("Tab", "next field"), ("Enter", "open"), ("Esc", "back")] if not active else
               [("Tab", "next field"), ("Left/Right", "choose"), ("Enter", "do it"), ("Esc", "back to the menu")])
        W.refresh()
        return 2, bx, bh, bw

    def form(self, sel: int, title: str, intro: str, items: list, extra=None, on_enter=None) -> None:
        """A page of Fields/Buttons; on_enter(index_of_focused_item, button_label_or_None) returns True to leave."""
        focusable = [i for i, it in enumerate(items) if isinstance(it, (Field, Buttons))]
        focus = focusable[0] if focusable else -1
        while True:
            if time.time() - self.last_key > IDLE_LOCK:
                return

            def body(y, x, h, w, focus=focus):
                put(self.win, y + 1, x + 3, title, cp(C_ACCENT))
                import textwrap
                lines = textwrap.wrap(intro, w - 6)[:2]
                for j, ln in enumerate(lines):
                    put(self.win, y + 2 + j, x + 3, ln, cp(C_MUTED))
                yy = y + 3 + len(lines)
                cur = None
                for i, it in enumerate(items):
                    if isinstance(it, str):
                        put(self.win, yy, x + 3, it, cp(C_MUTED))
                    elif it is not None:
                        if i == focus:
                            cur = (it, yy)
                        else:
                            it.draw(self.win, yy, x + 3, False)
                    yy += 2 if not isinstance(it, str) else 1
                if extra:
                    extra(yy, x, h, w)
                if cur:                                  # (last: the cursor stays in the focused field)
                    cur[0].draw(self.win, cur[1], x + 3, True)
            self.draw_menu(sel, body, active=True)
            k = getkey(self.win)
            if k is None:
                continue
            self.last_key = time.time()
            if k == "ESC":
                return
            if not focusable:
                continue
            if k in ("TAB", curses.KEY_DOWN) or (k == "ENTER" and isinstance(items[focus], Field)):
                if k == "ENTER" and focus == focusable[-1]:
                    pass
                else:
                    focus = focusable[(focusable.index(focus) + 1) % len(focusable)]
                    continue
            if k in ("BTAB", curses.KEY_UP):
                focus = focusable[(focusable.index(focus) - 1) % len(focusable)]
            elif k == "ENTER":
                it = items[focus]
                if on_enter and on_enter(focus, it.labels[it.sel] if isinstance(it, Buttons) else None):
                    return
            else:
                items[focus].key(k)

    def notify(self, text: str) -> None:
        self.msg = (text, time.time() + 6)

    def error(self, text: str) -> None:
        self.show_box("Couldn't do that", [text], bad=True)

    def show_box(self, title: str, lines: list[str], bad: bool = False, wait: bool = True) -> None:
        W = self.win
        H, Wd = W.getmaxyx()
        bw = min(Wd - 4, max(40, max(len(x) for x in lines) + 6))
        bh = len(lines) + 6
        y0, x0 = max(2, (H - bh) // 2), max(2, (Wd - bw) // 2)
        popup(W, y0, x0, bh, bw, title)
        for i, ln in enumerate(lines):
            put(W, y0 + 3 + i, x0 + 4, ln[: bw - 6], cp(C_BAD) if bad and i == 0 else 0)
        if wait:
            put(W, y0 + bh - 2, x0 + 4, "Press Enter", cp(C_MUTED))
        W.refresh()
        if wait:
            W.timeout(-1)
            while getkey(W) not in ("ENTER", "ESC"):
                pass
            W.timeout(1000)

    def confirm(self, title: str, lines: list[str], yes: str) -> bool:
        b = Buttons([yes, "Cancel"])
        b.sel = 1
        while True:
            W = self.win
            H, Wd = W.getmaxyx()
            bw = min(Wd - 4, max(44, max(len(x) for x in lines) + 6))
            bh = len(lines) + 7
            y0, x0 = max(2, (H - bh) // 2), max(2, (Wd - bw) // 2)
            popup(W, y0, x0, bh, bw, title)
            for i, ln in enumerate(lines):
                put(W, y0 + 3 + i, x0 + 4, ln[: bw - 6])
            b.draw(W, y0 + bh - 2, x0 + 4, True)
            W.refresh()
            k = getkey(W)
            if k == "ESC":
                return False
            if k == "ENTER":
                return b.sel == 0
            if k is not None:
                b.key(k)

    def outside(self, cmd: list[str], title: str) -> int:
        """Run a command on the plain console (its own output, e.g. an update), then come back."""
        curses.def_prog_mode()
        curses.endwin()
        print(f"\n\033[1;36m{SYM['diamond']} {title}\033[0m\n", flush=True)
        rc = 0 if DEV else subprocess.call(cmd)
        input("\nPress Enter to go back to the console ... ")
        curses.reset_prog_mode()
        self.win.refresh()
        return rc

    # --- pages ---
    def page_network(self):
        from . import network
        cfg = {"nics": [{"name": p, "enabled": True, "mtu": 1500, "ipv4": {"mode": "dhcp", "address": "", "gateway": ""}}
                        for p in self.data["ports"]], "bonds": [], "vlans": [], "dns": []} if DEV else \
            network.with_all_ports(network.current_config(), network.physical_nics())
        if cfg.get("bonds") or cfg.get("vlans"):
            self.show_box("Network address", ["This NAS uses link aggregation or VLANs - change those in the web",
                                              "interface (Control Panel > Network). If it can't be reached at all:",
                                              "Network address > Reset, or 'sudo cairnstone reset-network'."])
        ports = [n["name"] for n in cfg["nics"]] or ["(none)"]
        cur = (self.data.get("port") or {}).get("name")
        port = Buttons(ports, choice=True)
        port.sel = ports.index(cur) if cur in ports else 0

        def nic(name):
            return next((n for n in cfg["nics"] if n["name"] == name), {"ipv4": {"mode": "dhcp", "address": "", "gateway": ""}})
        mode = Buttons(["Automatic (DHCP)", "Fixed"], choice=True)
        addr, gw, dns = Field("Address"), Field("Gateway"), Field("DNS")

        def load(name):
            n = nic(name)
            mode.sel = 1 if n["ipv4"]["mode"] == "static" else 0
            live = self.data.get("port") or {}
            addr.value = n["ipv4"]["address"] or (live.get("addr", "") if live.get("name") == name else "")
            gw.value = n["ipv4"]["gateway"] or self.data.get("gateway", "")
            dns.value = " ".join(cfg.get("dns") or self.data.get("dns", []))
        load(ports[port.sel])
        last = [port.sel]
        save = Buttons(["Save", "Reset every port to DHCP"])
        items = ["Port", port, "How the address is set", mode, addr, gw, dns, save,
                 "A change undoes itself after 2 minutes unless you keep it."]

        def extra(y, x, h, w):
            if port.sel != last[0]:
                last[0] = port.sel
                load(ports[port.sel])
            if mode.sel == 0:
                put(self.win, y + 1, x + 3, "Automatic: the router hands out the address (fields not used).", cp(C_MUTED) | curses.A_DIM)

        def enter(i, label):
            if label == "Reset every port to DHCP":
                if self.confirm("Reset the network", ["Every network port back to Automatic (DHCP).",
                                                      "Bonds, VLANs, fixed addresses and routes are removed."], "Reset"):
                    if not DEV:
                        network.reset_to_dhcp()
                    self.notify("Every port now gets its address by DHCP.")
                    return True
                return False
            if label != "Save":
                return False
            m = "static" if mode.sel == 1 else "dhcp"
            err = form_errors(m, addr.value, gw.value, dns.value)
            if err:
                self.error(err)
                return False
            new = with_port(cfg, ports[port.sel], m, addr.value, gw.value, dns.value)
            try:
                if not DEV:
                    network.apply(network.NetConfig(**new), user={"user": self.user})
            except Exception as e:  # noqa: BLE001  (HTTPException from the checks)
                self.error(getattr(e, "detail", str(e)))
                return False
            self.keep_or_undo(ports[port.sel])
            return True
        self.form(0, "NETWORK ADDRESS", "How this NAS gets the address you manage it on", items, extra, enter)

    def keep_or_undo(self, port: str) -> None:
        from . import network
        deadline = time.time() + network.ROLLBACK_SECONDS
        b = Buttons(["Keep these settings", "Undo now"])
        result = {"gw": None}

        def probe():
            time.sleep(4)
            gw = gather().get("gateway") if not DEV else "192.0.2.1"
            result["gw"] = bool(gw) and (DEV or subprocess.call(["ping", "-c", "2", "-W", "2", gw], stdout=subprocess.DEVNULL) == 0)
            result["addr"] = gather().get("port", {}) if not DEV else {"addr": "192.0.2.50/24"}
        threading.Thread(target=probe, daemon=True).start()
        while True:
            left = int(deadline - time.time())
            if left <= 0:
                self.show_box("Network address", ["Not kept in time: the previous settings are back."])
                return

            def body(y, x, h, w, left=left):
                put(self.win, y + 2, x + 3, "NEW NETWORK SETTINGS ACTIVE", cp(C_ACCENT) | curses.A_BOLD)
                a = (result.get("addr") or {}).get("addr", "...")
                put(self.win, y + 4, x + 3, "Address now", cp(C_MUTED))
                put(self.win, y + 4, x + 16, a or "none", curses.A_BOLD)
                g = result["gw"]
                put(self.win, y + 5, x + 3, "Gateway", cp(C_MUTED))
                put(self.win, y + 5, x + 16, "checking..." if g is None else "answers" if g else "doesn't answer",
                    cp(C_MUTED) if g is None else cp(C_OK) if g else cp(C_BAD))
                put(self.win, y + 7, x + 3, f"Going back to the previous settings in {left} s unless you keep these.", cp(C_WARN))
                b.draw(self.win, y + 9, x + 3, True)
            self.win.timeout(500)
            self.draw_menu(0, body, active=True)
            k = getkey(self.win)
            if k is None:
                continue
            if k == "ENTER":
                if b.sel == 0:
                    if not DEV:
                        network.confirm()
                    self.notify("Network settings kept.")
                else:
                    if not DEV:
                        subprocess.run(["systemctl", "stop", "cyn-net-rollback.timer"], capture_output=True)
                        network.rollback()
                    self.notify("Previous network settings restored.")
                self.win.timeout(1000)
                return
            b.key(k)

    def page_test(self):
        checks = [["Network cable", None, ""], ["Address", None, ""], ["Gateway answers", None, ""],
                  ["Names resolve (DNS)", None, ""], ["Internet (github.com)", None, ""]]

        def run_checks():
            d = gather()
            p = d.get("port") or {}
            checks[0][1:] = [bool(p.get("carrier")), f"{p.get('name', '')} {fmt_speed(p.get('speed'))}".strip() or "no port"]
            checks[1][1:] = [bool(d.get("ip")), p.get("addr") or "none"]
            gw = d.get("gateway")
            checks[2][1:] = [bool(gw) and (DEV or subprocess.call(["ping", "-c", "2", "-W", "2", gw], stdout=subprocess.DEVNULL) == 0), gw or "none"]
            try:
                ip = "140.82.112.3" if DEV else socket.gethostbyname("github.com")
                checks[3][1:] = [True, f"github.com = {ip}"]
            except OSError:
                checks[3][1:] = [False, "no answer from " + (" ".join(d.get("dns", [])) or "any DNS server")]
            if DEV:
                checks[4][1:] = [True, "HTTPS works"]
            else:
                rc = subprocess.call(["curl", "-fsS", "-o", "/dev/null", "--max-time", "8", "https://github.com"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                checks[4][1:] = [rc == 0, "HTTPS works" if rc == 0 else "can't reach it (updates need it)"]
        th = threading.Thread(target=run_checks, daemon=True)
        th.start()
        again = Buttons(["Test again"])

        def extra(y, x, h, w):
            for i, (name, ok, detail) in enumerate(checks):
                mark, at = (SYM["ell"][:1], cp(C_MUTED)) if ok is None else (SYM["ok"], cp(C_OK)) if ok else (SYM["bad"], cp(C_BAD))
                put(self.win, y + i, x + 3, mark, at | curses.A_BOLD)
                put(self.win, y + i, x + 6, name)
                put(self.win, y + i, x + 30, detail[: w - 33], cp(C_MUTED))

        def enter(i, label):
            for c in checks:
                c[1:] = [None, ""]
            threading.Thread(target=run_checks, daemon=True).start()
            return False
        self.form(1, "TEST THE NETWORK", "Cable, address, gateway, DNS and the internet, in that order",
                  [again], extra, enter)

    def page_web(self):
        d = self.data

        def extra(y, x, h, w):
            ok = dict(d.get("services", [])).get("Web interface")
            put(self.win, y, x + 3, "Status", cp(C_MUTED))
            put(self.win, y, x + 16, f"{SYM['dot']} Running" if ok else f"{SYM['dot']} Stopped", cp(C_OK) if ok else cp(C_BAD))
            put(self.win, y + 1, x + 3, "Address", cp(C_MUTED))
            put(self.win, y + 1, x + 16, f"https://{d.get('ip') or '<address>'}:{UI_PORT}   (http on 5000)")
            put(self.win, y + 3, x + 3, "Certificate SHA-256 fingerprint (compare with the browser's):", cp(C_MUTED))
            fp = d.get("fp_full", "")
            for i in range(0, len(fp), 48):
                put(self.win, y + 4 + i // 48, x + 3, fp[i:i + 48], cp(C_ACCENT))
        btn = Buttons(["Restart the web interface"])

        def enter(i, label):
            if not DEV:
                subprocess.run(["systemctl", "restart", "cairnstone-ui"], capture_output=True)
            self.notify("Web interface restarted.")
            self.data = gather()
            return False
        self.form(2, "WEB INTERFACE", "Where to open it and how to check it's really this NAS", [btn], extra, enter)

    def admins(self) -> list[str]:
        if DEV:
            return ["admin", "rustus"]
        import grp
        from .auth import ADMIN_GROUPS
        out = []
        for g in ADMIN_GROUPS:
            try:
                out += [m for m in grp.getgrnam(g).gr_mem if m not in out]
            except KeyError:
                pass
        return out or [self.user]

    def page_passwords(self):
        users = self.admins()
        who = Buttons(users, choice=True)
        who.sel = users.index(self.user) if self.user in users else 0
        pw, pw2 = Field("New", secret=True), Field("Again", secret=True)
        btn = Buttons(["Set password", "Turn off 2-step verification"])

        def enter(i, label):
            name = users[who.sel]
            if label == "Set password":
                if not pw.value or pw.value != pw2.value:
                    self.error("Type the same new password twice.")
                    return False
                try:
                    if not DEV:
                        from .users import apply_password
                        apply_password(name, pw.value)
                except Exception as e:  # noqa: BLE001
                    self.error(getattr(e, "detail", str(e)))
                    return False
                pw.value = pw2.value = ""
                self.notify(f"New password set for {name}; signed out everywhere.")
                return False
            if label == "Turn off 2-step verification":
                if self.confirm("2-step verification", [f"Turn off 2-step verification for {name}?",
                                                       "They set it up again at their next sign-in."], "Turn off"):
                    if not DEV:
                        from . import twofa
                        twofa.reset(name, None)
                    self.notify(f"2-step verification is off for {name}.")
            return False
        self.form(3, "PASSWORDS", "A new password, or 2-step verification off after a lost phone",
                  ["Administrator", who, pw, pw2, btn], None, enter)

    def page_updates(self):
        btn = Buttons(["Check for updates", "Update now"])

        def extra(y, x, h, w):
            put(self.win, y, x + 3, "Installed", cp(C_MUTED))
            put(self.win, y, x + 16, f"Cairnstone NAS {self.data['version']}", curses.A_BOLD)
            put(self.win, y + 1, x + 3, "Updates", cp(C_MUTED))
            put(self.win, y + 1, x + 16, self.data.get("updates", ""))
            put(self.win, y + 3, x + 3, "Each update is checked against the release signature first, and", cp(C_MUTED))
            put(self.win, y + 4, x + 3, "the previous version comes back by itself if the new one fails.", cp(C_MUTED))

        def enter(i, label):
            if label == "Check for updates":
                out = "Cairnstone NAS 1.21.68 is up to date." if DEV else _sh(["/usr/local/sbin/cairnstone", "check"], timeout=60)
                self.show_box("Updates", (out or "Could not check (no internet?).").splitlines()[:6])
            elif self.confirm("Update now", ["Install the newest Cairnstone NAS now?", "Settings and data are kept."], "Update"):
                self.outside(["/usr/local/sbin/cairnstone", "update"], "Updating Cairnstone NAS")
                self.data = gather()
            return False
        self.form(4, "UPDATES", "The installed version, and updating from here", [btn], extra, enter)

    def page_storage(self):
        def extra(y, x, h, w):
            vols = self.data.get("volumes", [])
            for i, (name, frac, free, total) in enumerate(vols[: h - 12]):
                put(self.win, y + i, x + 3, name[:10], curses.A_BOLD)
                role = meter(self.win, y + i, x + 14, frac, 20)
                put(self.win, y + i, x + 36, f"{frac * 100:3.0f}%", cp(role))
                put(self.win, y + i, x + 42, f"{fmt_bytes(free)} free", cp(C_MUTED))
            yy = y + len(vols) + 1
            put(self.win, yy, x + 3, self.data.get("drives", ""), cp(C_MUTED))
            for j, iss in enumerate(self.data.get("issues", [])[:4]):
                bad = iss.get("level") == "critical"
                badge(self.win, yy + 2 + j, x + 3, "!", C_BAD_B if bad else C_WARN_B)
                put(self.win, yy + 2 + j, x + 8, iss.get("title", "")[: w - 11], cp(C_BAD) if bad else cp(C_WARN))
            put(self.win, yy + 7, x + 3, "More in Storage Manager, in the web interface."[: w - 6], cp(C_MUTED))
        self.form(5, "STORAGE", "How full the volumes are, and what needs attention (look only)", [], extra, None)

    def page_power(self):
        btn = Buttons(["Restart", "Shut down"])

        def enter(i, label):
            if self.confirm(label, [f"{label} the NAS now?", "File transfers and running jobs are stopped."], label):
                if DEV:
                    self.notify(f"(demo) would {label.lower()}")
                    return False
                subprocess.run(["systemctl", "reboot" if label == "Restart" else "poweroff"])
                return True
            return False
        self.form(6, "RESTART OR SHUT DOWN", "Stops file sharing and running jobs cleanly first", [btn], None, enter)

    def page_shell(self):
        if self.confirm("Shell", [f"Open a command line as {self.user}?", "(type 'exit' to come back here)"], "Open"):
            self.outside(["su", "-", self.user], f"Command line - {self.user} (type exit to come back)")
        return None


PAGE_INTRO = ["How this NAS gets its address: automatic (DHCP) or fixed", "Is the cable, router, DNS and internet working?",
              "Its address, certificate fingerprint, restart it", "An administrator's password, or 2-step verification",
              "Installed version, check, update now", "Volumes and drives (look only)",
              "Restart or shut down cleanly", "A command line as the signed-in administrator"]


FONTS = "/usr/share/consolefonts"


def pick_font(fb_w: int, fb_h: int, have=os.path.exists) -> str | None:
    """The biggest Terminus that still gives at least 100 x 30 characters (else 80 x 25)."""
    sizes = [(32, 16), (28, 14), (24, 12), (22, 11), (20, 10), (16, 8)]
    for need_w, need_h in ((100, 30), (80, 25)):
        for ch, cw in sizes:
            if fb_w // cw >= need_w and fb_h // ch >= need_h:
                name = os.path.join(FONTS, "Uni2-Terminus16.psf.gz" if ch == 16 else f"Uni2-Terminus{ch}x{cw}.psf.gz")
                if have(name):
                    return name
    return None


def prepare_screen() -> None:
    """The NAS's own screen (TERM=linux): a crisp font sized to the monitor, and the family's colours."""
    global SYM
    if not os.environ.get("TERM", "").startswith("linux"):
        return
    if DEV:                                       # (screenshots: as it looks with the font loaded)
        SYM = symbols("linux", "utf-8", True)
        return
    try:                                          # (kernel messages to the logs, not over the screen; see sysctl.d)
        with open("/proc/sys/kernel/printk", "w") as f:
            f.write("3 4 1 3")
    except OSError:
        pass
    font = False
    try:
        with open("/sys/class/graphics/fb0/virtual_size") as f:
            w, h = (int(v) for v in f.read().strip().split(","))
        name = pick_font(w, h)
        if name:
            font = subprocess.run(["setfont", "-C", os.ttyname(0), name], capture_output=True, timeout=10).returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    SYM = symbols("linux", "utf-8", font)
    os.write(1, palette_escape().encode())


def main(stdscr) -> None:
    curses.raw()                      # (Ctrl+C / Ctrl+Z / Ctrl+\ are keys here, not a way out of the console)
    curses.curs_set(0)
    init_colors()
    stdscr.bkgd(" ", cp(C_TEXT))
    stdscr.keypad(True)
    HEALTH.start()
    Console(stdscr).run()


if __name__ == "__main__":
    os.environ.setdefault("ESCDELAY", "25")
    if not DEV:                                   # (what tools print on stderr would scribble over the screen)
        try:
            fd = os.open("/run/cairnstone-console.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            os.dup2(fd, 2)
        except OSError:
            pass
    import locale
    locale.setlocale(locale.LC_ALL, "")
    prepare_screen()
    crashes: list[float] = []
    while True:                                   # (never leave tty1 empty: a crash restarts the screen)
        try:
            curses.wrapper(main)
        except KeyboardInterrupt:
            continue
        except Exception as e:  # noqa: BLE001
            print("console:", e)
            crashes = [t for t in crashes if time.time() - t < 60] + [time.time()]
            if len(crashes) >= 5:                 # (keeps failing: the launcher shows a plain login instead)
                raise SystemExit(1)
            time.sleep(3)
