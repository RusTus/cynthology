"""The console on the NAS's own screen (cairnstone/console.py): helpers, and the status page drawn into a fake
terminal at the usual console sizes (nothing may fall off the edge or crash on odd data)."""
import curses

from cairnstone import console as C


class FakeWin:
    def __init__(self, h, w):
        self.h, self.w = h, w
        self.rows = [[" "] * w for _ in range(h)]

    def getmaxyx(self):
        return self.h, self.w

    def erase(self):
        self.rows = [[" "] * self.w for _ in range(self.h)]

    def addstr(self, y, x, text, attr=0):
        assert 0 <= y < self.h and 0 <= x and x + len(text) <= self.w, (y, x, text)
        for i, ch in enumerate(text):
            self.rows[y][x + i] = ch

    def addch(self, y, x, ch, attr=0):
        pass

    def hline(self, *a):
        pass

    def vline(self, *a):
        pass

    def attron(self, a):
        pass

    def clearok(self, *a):
        pass

    def refresh(self):
        pass

    def attroff(self, a):
        pass

    def text(self):
        return "\n".join("".join(r) for r in self.rows)


def test_helpers():
    assert C.fmt_bytes(4.1e12) == "4.1 TB" and C.fmt_bytes(512) == "512 B" and C.fmt_bytes(250e9) == "250 GB"
    assert C.fmt_uptime(3 * 86400 + 4 * 3600 + 60) == "3d 4h" and C.fmt_uptime(3700) == "1h 1m"
    assert C.fmt_speed(1000) == "1 Gb/s" and C.fmt_speed(2500) == "2.5 Gb/s" and C.fmt_speed(100) == "100 Mb/s"
    assert C.fmt_speed(None) == ""
    fp = C.fingerprint(b"x")
    assert len(fp.split(":")) == 32
    short = C.fingerprint(b"x", short=True).split(":")
    assert short[:3] == fp.split(":")[:3] and short[-3:] == fp.split(":")[-3:]
    assert len(C.bar(0.3, 10)) == 10 and len(C.bar(1.5, 10)) == 10 and len(C.bar(-1, 10)) == 10


def test_symbols_for_the_linux_console():
    plain = C.symbols("linux", "UTF-8")
    assert plain["box"] is None and all(ord(c) < 128 for k, v in plain.items() if v for c in v)
    assert C.symbols("xterm-256color", "UTF-8")["box"] == "─│┌┐└┘"
    assert C.symbols("xterm", "latin-1")["box"] is None


def test_network_form_checks():
    assert C.form_errors("dhcp", "", "", "") == ""
    assert C.form_errors("static", "192.168.1.50/24", "192.168.1.1", "192.168.1.1 1.1.1.1") == ""
    assert "Address" in C.form_errors("static", "192.168.1.50", "", "")          # (needs its network size)
    assert "Address" in C.form_errors("static", "127.0.0.5/8", "", "")
    assert "same network" in C.form_errors("static", "192.168.1.50/24", "10.0.0.1", "")
    assert "DNS" in C.form_errors("static", "192.168.1.50/24", "192.168.1.1", "dns.example")


def test_with_port_changes_only_that_port():
    cfg = {"nics": [{"name": "eth0", "enabled": True, "mtu": 9000, "ipv4": {"mode": "dhcp", "address": "", "gateway": ""}},
                    {"name": "eth1", "enabled": False, "mtu": 1500, "ipv4": {"mode": "dhcp", "address": "", "gateway": ""}}],
           "bonds": [], "vlans": [], "dns": [], "routes": [{"dest": "10.9.0.0/16"}]}
    new = C.with_port(cfg, "eth0", "static", " 192.168.1.50/24", "192.168.1.1 ", "192.168.1.1  9.9.9.9")
    assert new["nics"][0]["ipv4"] == {"mode": "static", "address": "192.168.1.50/24", "gateway": "192.168.1.1"}
    assert new["nics"][0]["mtu"] == 9000 and new["nics"][1] == cfg["nics"][1]
    assert new["dns"] == ["192.168.1.1", "9.9.9.9"] and new["routes"] == cfg["routes"]
    back = C.with_port(new, "eth0", "dhcp", "x", "y", "z")
    assert back["nics"][0]["ipv4"] == {"mode": "dhcp", "address": "", "gateway": ""} and back["dns"] == new["dns"]


def test_status_page_fits(monkeypatch):
    monkeypatch.setattr(curses, "color_pair", lambda n: 0)
    for h, w in ((24, 80), (25, 80), (30, 100), (48, 128), (68, 240)):
        win = FakeWin(h, w)
        C.draw_status(win, C.demo())
        t = win.text()
        assert "https://192.0.2.50:5001" in t and "VOLUME1" in t and "Enter" in t, (h, w)


def test_status_page_with_nothing_set_up(monkeypatch):
    monkeypatch.setattr(curses, "color_pair", lambda n: 0)
    d = {**C.demo(), "ip": "", "fqdn": "", "fp": "", "port": None, "gateway": "", "dns": [], "volumes": [], "issues": [],
         "services": [("Web interface", False)]}
    win = FakeWin(24, 80)
    C.draw_status(win, d)
    t = win.text()
    assert "No network address yet" in t and "No storage pool yet" in t and "healthy" in t
    many = {**C.demo(), "volumes": [(f"VOLUME{i}", i / 10, 1e12, 2e12) for i in range(1, 12)]}
    C.draw_status(FakeWin(24, 80), many)                   # (more volumes than fit: clipped, no crash)


def test_menu_pages_draw(monkeypatch):
    monkeypatch.setattr(curses, "color_pair", lambda n: 0)
    monkeypatch.setattr(curses, "curs_set", lambda n: None)
    con = C.Console.__new__(C.Console)
    con.win, con.data, con.user, con.msg = FakeWin(25, 80), C.demo(), "admin", ("Saved.", 1e18)
    for i in range(len(C.MENU)):
        con.draw_menu(i, None)
        assert C.MENU[i] in con.win.text()
    assert "Saved." in con.win.text()


def test_password_field_hides_the_password(monkeypatch):
    monkeypatch.setattr(curses, "color_pair", lambda n: 0)
    monkeypatch.setattr(curses, "curs_set", lambda n: None)
    f = C.Field("Password", secret=True)
    for ch in "hunter2":
        f.key(ch)
    f.key(127)
    assert f.value == "hunter"
    win = FakeWin(5, 60)
    win.move = lambda y, x: None
    f.draw(win, 1, 0, True)
    assert "hunter" not in win.text() and "******" in win.text()


def test_family_palette_and_font():
    esc = C.palette_escape()
    assert esc.startswith("\x1b]P012171d") and "\x1b]P41b222b" in esc and "\x1b]P62fb6c9" in esc
    assert C._x256("ffffff") == 231 and C._x256("12171d") in (233, 234)
    have = lambda p: True  # noqa: E731
    assert C.pick_font(1920, 1080, have).endswith("Uni2-Terminus32x16.psf.gz")
    assert C.pick_font(1024, 768, have).endswith("Uni2-Terminus20x10.psf.gz")
    assert C.pick_font(640, 480, lambda p: False) is None
    fancy = C.symbols("linux", "UTF-8", font=True)
    assert fancy["dot"] == "●" and fancy["box"] is None and fancy["bar"] == "┃"
