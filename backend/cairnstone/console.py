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


# The NAS's own monitor is the Linux text console: its font has the line-drawing characters but not
# ● ✓ ✗ … - those get plain stand-ins there (terminals over SSH show the nicer ones).
def symbols(term: str, encoding: str) -> dict:
    if term.startswith("linux") or "utf" not in encoding.lower().replace("-", ""):
        return {"dot": "*", "ok": "+", "bad": "x", "ell": "...", "sep": "-", "box": None, "full": "#", "empty": "-", "diamond": "*"}
    return {"dot": "●", "ok": "✓", "bad": "✗", "ell": "…", "sep": "·", "box": "─│┌┐└┘", "full": "█", "empty": "░", "diamond": "◆"}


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

C_ACCENT, C_OK, C_WARN, C_BAD, C_HEAD, C_SEL, C_FIELD, C_MUTED = range(1, 9)


def init_colors() -> None:
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK
    curses.init_pair(C_ACCENT, curses.COLOR_CYAN, bg)
    curses.init_pair(C_OK, curses.COLOR_GREEN, bg)
    curses.init_pair(C_WARN, curses.COLOR_YELLOW, bg)
    curses.init_pair(C_BAD, curses.COLOR_RED, bg)
    curses.init_pair(C_HEAD, curses.COLOR_BLACK, curses.COLOR_CYAN)
    curses.init_pair(C_SEL, curses.COLOR_BLACK, curses.COLOR_CYAN)
    curses.init_pair(C_FIELD, curses.COLOR_WHITE, curses.COLOR_BLUE)
    curses.init_pair(C_MUTED, curses.COLOR_WHITE, bg)


def cp(n: int) -> int:
    try:
        return curses.color_pair(n)
    except curses.error:              # (no colours: tests, dumb terminals)
        return 0


def put(win, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr that never raises: clipped to the window."""
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w:
        return
    text = text[: max(0, w - x - (1 if y == h - 1 else 0))]
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass


def frame(win, y: int, x: int, h: int, w: int, title: str = "") -> None:
    H, W = win.getmaxyx()
    if y + h > H or x + w > W or h < 2 or w < 2:
        return
    at = cp(C_MUTED) | curses.A_DIM
    box = SYM["box"]
    if box:
        hl, vl, ul, ur, ll, lr = box
        put(win, y, x, ul + hl * (w - 2) + ur, at)
        for yy in range(y + 1, y + h - 1):
            put(win, yy, x, vl, at)
            put(win, yy, x + w - 1, vl, at)
        put(win, y + h - 1, x, ll + hl * (w - 2) + lr, at)
    else:
        try:
            win.attron(at)
            win.hline(y, x + 1, curses.ACS_HLINE, w - 2)
            win.hline(y + h - 1, x + 1, curses.ACS_HLINE, w - 2)
            win.vline(y + 1, x, curses.ACS_VLINE, h - 2)
            win.vline(y + 1, x + w - 1, curses.ACS_VLINE, h - 2)
            for (yy, xx, ch) in ((y, x, curses.ACS_ULCORNER), (y, x + w - 1, curses.ACS_URCORNER),
                                 (y + h - 1, x, curses.ACS_LLCORNER), (y + h - 1, x + w - 1, curses.ACS_LRCORNER)):
                try:
                    win.addch(yy, xx, ch)
                except curses.error:
                    pass
            win.attroff(at)
        except (curses.error, TypeError, AttributeError):    # (AttributeError: no terminal started - tests)
            pass
    if title:
        put(win, y, x + 2, f" {title} ", cp(C_ACCENT) | curses.A_BOLD)


def header(win, left: str, right: str, sub: str = "") -> None:
    h, w = win.getmaxyx()
    put(win, 0, 0, " " * w, cp(C_HEAD))
    put(win, 0, 1, f" {SYM['diamond']} " + left, cp(C_HEAD) | curses.A_BOLD)
    if sub:
        put(win, 0, 5 + len(left), f" /  {sub}", cp(C_HEAD))
    put(win, 0, w - len(right) - 3, right, cp(C_HEAD))


def footer(win, keys: list[tuple[str, str]], right: str = "") -> None:
    h, w = win.getmaxyx()
    x = 2
    for k, what in keys:
        put(win, h - 1, x, k, cp(C_ACCENT) | curses.A_BOLD)
        put(win, h - 1, x + len(k) + 1, what, cp(C_MUTED))
        x += len(k) + len(what) + 5
    if right:
        put(win, h - 1, w - len(right) - 2, right, cp(C_MUTED))


def dot(ok: bool | None) -> tuple[str, int]:
    return (SYM["dot"], cp(C_OK)) if ok else (SYM["dot"], cp(C_BAD)) if ok is False else (SYM["dot"], cp(C_WARN))


def draw_status(win, d: dict) -> None:
    win.erase()
    H, W = win.getmaxyx()
    header(win, "Cairnstone NAS", f"version {d['version']}")
    w = min(W - 4, 96)
    x0 = (W - w) // 2
    y = 2
    put(win, y, x0, "Manage this NAS from a browser on your network", cp(C_MUTED))
    y += 2
    if d.get("ip"):
        url = f" https://{d['ip']}:{UI_PORT} "
        put(win, y, x0, url, cp(C_SEL) | curses.A_BOLD)
        if d.get("fqdn"):
            put(win, y, x0 + len(url) + 2, "or", cp(C_MUTED))
            put(win, y, x0 + len(url) + 5, f"https://{d['fqdn']}:{UI_PORT}", cp(C_ACCENT))
    else:
        put(win, y, x0, " No network address yet - check the cable, or set one: Enter, Network address ", cp(C_WARN) | curses.A_BOLD)
    y += 2
    if d.get("fp"):
        put(win, y, x0, "Certificate fingerprint", cp(C_MUTED))
        put(win, y, x0 + 25, f"SHA-256 {d['fp']}")
    y += 2

    # NETWORK | SERVICES
    half = (w - 2) // 2
    ph = 7
    frame(win, y, x0, ph, half, "NETWORK")
    frame(win, y, x0 + half + 2, ph, w - half - 2, "SYSTEM")
    p = d.get("port")
    rows = []
    if p:
        ch, at = dot(p["carrier"])
        rows.append(("Port", [(p["name"], curses.A_BOLD), (f"  {ch} ", at), (fmt_speed(p["speed"]) if p["carrier"] else "no cable", at)]))
        rows.append(("Address", [(p["addr"] or "none", curses.A_BOLD), (f"  {p['mode']}", cp(C_MUTED))]))
    else:
        rows.append(("Port", [("no network port found", cp(C_BAD))]))
    rows.append(("Gateway", [(d.get("gateway") or "none", curses.A_BOLD)]))
    rows.append(("DNS", [("  ".join(d.get("dns", [])[:2]) or "none", curses.A_BOLD)]))
    for i, (k, parts) in enumerate(rows):
        put(win, y + 1 + i, x0 + 2, k, cp(C_MUTED))
        xx = x0 + 12
        for t, a in parts:
            put(win, y + 1 + i, xx, t, a)
            xx += len(t)
    sx = x0 + half + 4
    srows = [("Server name", [(d["host"], curses.A_BOLD)])]
    for name, ok in d.get("services", [])[:2]:
        ch, at = dot(ok)
        srows.append((name.split(" (")[0], [(f"{ch} ", at), ("Running" if ok else "Stopped", at)]))
    srows.append(("Updates", [(d.get("updates", ""), 0)]))
    srows.append(("Uptime", [(d.get("uptime", ""), 0)]))
    for i, (k, parts) in enumerate(srows[: ph - 2]):
        put(win, y + 1 + i, sx, k, cp(C_MUTED))
        xx = sx + 15
        for t, a in parts:
            put(win, y + 1 + i, xx, t, a)
            xx += len(t)
    y += ph + 1

    # STORAGE
    vols = d.get("volumes", [])
    sh = min(max(len(vols), 1), max(1, H - y - 6)) + 3         # (rows for the volumes - or the "no pool" line - and drives)
    frame(win, y, x0, sh, w, "STORAGE")
    bw = max(10, w - 48)
    for i, (name, frac, free, total) in enumerate(vols[: sh - 3]):
        at = cp(C_BAD) if frac >= .9 else cp(C_WARN) if frac >= .8 else cp(C_ACCENT)
        put(win, y + 1 + i, x0 + 2, name[:10], curses.A_BOLD)
        put(win, y + 1 + i, x0 + 13, bar(frac, bw), at)
        put(win, y + 1 + i, x0 + 14 + bw, f"{frac * 100:3.0f}%", at)
        put(win, y + 1 + i, x0 + 20 + bw, f"{fmt_bytes(free)} free of {fmt_bytes(total)}", cp(C_MUTED))
    if not vols:
        put(win, y + 1, x0 + 2, "No storage pool yet - create one in Storage Manager (web interface)", cp(C_MUTED))
    put(win, y + sh - 2, x0 + 2, d.get("drives", ""), cp(C_MUTED))
    y += sh + 1

    # health line
    iss = d.get("issues", [])
    if iss:
        first = iss[0]
        at = cp(C_BAD) if first.get("level") == "critical" else cp(C_WARN)
        put(win, y, x0, " ! ", at | curses.A_REVERSE | curses.A_BOLD)
        put(win, y, x0 + 4, first.get("title", ""), at)
        more = f"  {SYM['sep']}  {len(iss) - 1} more" if len(iss) > 1 else ""
        put(win, y, x0 + 5 + len(first.get("title", "")), more + f"  {SYM['sep']}  details in the web interface", cp(C_MUTED))
    else:
        put(win, y, x0, f" {SYM['ok']} ", cp(C_OK) | curses.A_REVERSE | curses.A_BOLD)
        put(win, y, x0 + 4, "Everything is healthy", cp(C_OK))
    footer(win, [("Enter", "menu"), ("Alt+F2", "shell login")], time.strftime("%a %-d %b  %H:%M"))


# ---------- input widgets ----------

class Field:
    def __init__(self, label: str, value: str = "", secret: bool = False, width: int = 28):
        self.label, self.value, self.secret, self.width = label, value, secret, width

    def draw(self, win, y: int, x: int, focus: bool) -> None:
        put(win, y, x, self.label, cp(C_MUTED))
        shown = ("*" * len(self.value) if self.secret else self.value)[-(self.width - 2):]
        put(win, y, x + 12, " " + shown.ljust(self.width - 1), (cp(C_SEL) if focus else cp(C_FIELD)))
        if focus:
            try:
                curses.curs_set(1)
                win.move(y, x + 13 + len(shown))
            except curses.error:
                pass

    def key(self, k) -> None:
        if k in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
            self.value = self.value[:-1]
        elif isinstance(k, str) and k.isprintable() and len(self.value) < 120:
            self.value += k


class Buttons:
    """A row of buttons. choice=True: one of several options (port, DHCP/Fixed) - the chosen one stays marked."""
    def __init__(self, labels: list[str], choice: bool = False):
        self.labels, self.sel, self.choice = labels, 0, choice

    def draw(self, win, y: int, x: int, focus: bool) -> None:
        for i, lab in enumerate(self.labels):
            chosen = i == self.sel
            if focus and chosen:
                at = cp(C_SEL) | curses.A_BOLD
            elif self.choice and chosen:
                at = cp(C_FIELD) | curses.A_BOLD
            elif focus:
                at = cp(C_FIELD)
            else:
                at = curses.A_REVERSE | curses.A_DIM
            mark = ("(*) " if chosen else "( ) ") if self.choice else ""
            put(win, y, x, f" {mark}{lab} ", at)
            x += len(lab) + len(mark) + 4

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
            bw, bh = 56, 12
            y0, x0 = max(2, (H - bh) // 2), max(0, (Wd - bw) // 2)
            frame(W, y0, x0, bh, bw, "SIGN IN")
            put(W, y0 + 2, x0 + 3, "Sign in as an administrator of this NAS", cp(C_MUTED))
            curses.curs_set(0)
            for i, f in enumerate(fields):
                f.draw(W, y0 + 4 + i * 2, x0 + 3, focus == i)
            btn.draw(W, y0 + 9, x0 + 15, focus == 2)
            if err:
                put(W, y0 + bh, x0, err, cp(C_BAD))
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
                put(W, y0 + bh, x0, "Checking...".ljust(bw), cp(C_MUTED))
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
            bw, bh = 64, 8
            y0, x0 = max(2, (H - bh) // 2), max(0, (Wd - bw) // 2)
            for yy in range(bh):
                put(W, y0 + yy, x0, " " * bw)
            frame(W, y0, x0, bh, bw, title)
            put(W, y0 + 2, x0 + 3, text, cp(C_MUTED))
            f.draw(W, y0 + 4, x0 + 3, True)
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
        curses.curs_set(0)
        H, Wd = W.getmaxyx()
        header(W, "Cairnstone NAS", self.user, "Console")
        mw = 26
        frame(W, 2, 1, len(MENU) + 4, mw)
        for i, m in enumerate(MENU):
            on = i == sel
            put(W, 4 + i, 3, (" " + m).ljust(mw - 4), (cp(C_SEL) | curses.A_BOLD) if on and not active else
                (cp(C_ACCENT) | curses.A_BOLD) if on else 0)
        bx, bw = mw + 3, min(Wd - mw - 4, 72)
        bh = H - 4
        frame(W, 2, bx, bh, bw)
        if body:
            body(2, bx, bh, bw)
        else:
            put(W, 4, bx + 3, MENU[sel].upper(), cp(C_ACCENT) | curses.A_BOLD)
            put(W, 5, bx + 3, PAGE_INTRO[sel], cp(C_MUTED))
            put(W, 7, bx + 3, "Enter to open", cp(C_MUTED) | curses.A_DIM)
        msg, until = self.msg
        if msg and time.time() < until:
            put(W, H - 2, bx + 1, msg[: bw - 2], cp(C_OK))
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
                put(self.win, y + 2, x + 3, title, cp(C_ACCENT) | curses.A_BOLD)
                put(self.win, y + 3, x + 3, intro[: w - 6], cp(C_MUTED))
                yy = y + 5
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
        bh = len(lines) + 5
        y0, x0 = max(1, (H - bh) // 2), max(0, (Wd - bw) // 2)
        for yy in range(bh):
            put(W, y0 + yy, x0, " " * bw)
        frame(W, y0, x0, bh, bw, title)
        for i, ln in enumerate(lines):
            put(W, y0 + 2 + i, x0 + 3, ln, cp(C_BAD) if bad and i == 0 else 0)
        if wait:
            put(W, y0 + bh - 2, x0 + 3, "Press Enter", cp(C_MUTED))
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
            bh = len(lines) + 6
            y0, x0 = max(1, (H - bh) // 2), max(0, (Wd - bw) // 2)
            for yy in range(bh):
                put(W, y0 + yy, x0, " " * bw)
            frame(W, y0, x0, bh, bw, title)
            for i, ln in enumerate(lines):
                put(W, y0 + 2 + i, x0 + 3, ln)
            b.draw(W, y0 + bh - 2, x0 + 3, True)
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
                put(self.win, y + i, x + 14, bar(frac, 20), cp(C_WARN) if frac >= .8 else cp(C_ACCENT))
                put(self.win, y + i, x + 36, f"{frac * 100:.0f}%  {fmt_bytes(free)} free", cp(C_MUTED))
            yy = y + len(vols) + 1
            put(self.win, yy, x + 3, self.data.get("drives", ""), cp(C_MUTED))
            for j, iss in enumerate(self.data.get("issues", [])[:4]):
                put(self.win, yy + 2 + j, x + 3, "! " + iss.get("title", ""), cp(C_BAD) if iss.get("level") == "critical" else cp(C_WARN))
            put(self.win, yy + 7, x + 3, "Pools, drives and repairs: Storage Manager in the web interface.", cp(C_MUTED) | curses.A_DIM)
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


def main(stdscr) -> None:
    curses.raw()                      # (Ctrl+C / Ctrl+Z / Ctrl+\ are keys here, not a way out of the console)
    curses.curs_set(0)
    init_colors()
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
