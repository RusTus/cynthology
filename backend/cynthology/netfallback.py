"""Network fallback at start-up: a NAS whose network card was swapped must not become unreachable.

Debian names a network port after its slot (enp3s0, enp4s0...) and /etc/network/interfaces names the
port it was set up with, so a new card - a new name - is never configured: no address, no way in
but a screen and keyboard. This runs once at start-up, after Debian's own networking: if no network
port has an IPv4 address, it brings up every wired port that has a cable plugged in and asks DHCP
for an address there (one temporary configuration in /run - nothing is changed for good). The
System Health widget and Control Panel > Network then say which port is on the fallback, so the
administrator can save it as the NAS's port.

Before that: the same card under a new name. Adding a card (a graphics card, say) can renumber the PCIe buses,
so the port that was enp3s0 comes back as enp4s0 - same card, same cable, but the settings name the old one.
Each healthy start-up remembers which card (MAC address) each configured port name was; when a remembered
card turns up under another name, the settings - static address, gateway, routes, bonds, VLANs - move to
the new name (the old file is kept as interfaces.cyn-previous) and the network restarts."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time

from .util import DEV, STATE_DIR, write_json

STATE = "/run/cynthology/net-fallback.json"
PORTS = os.path.join(STATE_DIR, "network-ports.json")      # configured port name -> its card's MAC address
IFACES_TMP = "/run/cynthology/fallback-interfaces"
RESOLV = "/etc/resolv.conf"
FALLBACK_DNS = "1.1.1.1"


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def physical() -> list[str]:
    from .network import physical_nics
    return [n for n in physical_nics() if not os.path.exists(f"/sys/class/net/{n}/wireless")]


def has_ipv4() -> bool:
    """Reachable already: an IPv4 address on a port (or bond / VLAN) whose cable is connected?
    (VPNs and container bridges don't count - they don't make the NAS reachable on the LAN.)"""
    import psutil
    import socket
    from .network import SKIP
    for n, addrs in psutil.net_if_addrs().items():
        if n.startswith(SKIP) or n.startswith(("tailscale", "zt")) or _read(f"/sys/class/net/{n}/carrier") != "1":
            continue
        for a in addrs:
            if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")):
                return True
    return False


def configured_names(text: str) -> set[str]:
    """Port names /etc/network/interfaces sets up (pure; unit tested)."""
    names = set()
    for ln in text.splitlines():
        f = ln.split("#", 1)[0].split()
        if len(f) >= 2 and f[0] in ("auto", "allow-hotplug", "iface"):
            for n in (f[1:] if f[0] != "iface" else f[1:2]):
                names.add(n.split(".")[0].split(":")[0])
        if len(f) >= 2 and f[0] in ("bond-slaves", "bond_slaves"):
            names.update(x for x in f[1:] if x != "none")
    return names


def candidates(ports: list[str], configured: set[str], carrier: dict[str, bool]) -> list[str]:
    """Ports to try (pure; unit tested): with a cable, not the ones Debian already tried first."""
    with_cable = [p for p in ports if carrier.get(p)]
    return sorted(with_cable, key=lambda p: (p in configured, p))


def tidy_interfaces(text: str) -> str:
    """Drop the repeated "allow-hotplug X / iface X inet dhcp / iface X inet6 auto" blocks older updates appended
    (pure; unit tested): one is kept for a port that has nothing else, none for a port set up elsewhere in the file."""
    blocks = re.split(r"\n\s*\n", text.strip("\n"))
    pat = re.compile(r"allow-hotplug (\S+)\niface \1 inet dhcp\niface \1 inet6 auto")
    other = {m.group(1) for b in blocks if not pat.fullmatch(b.strip()) for m in re.finditer(r"^\s*iface\s+(\S+)\s+inet\s", b, re.M)}
    out, seen = [], set()
    for b in blocks:
        m = pat.fullmatch(b.strip())
        if m:
            if m.group(1) in other or m.group(1) in seen:
                continue
            seen.add(m.group(1))
        out.append(b)
    return "\n\n".join(out) + "\n"


def tidy_file(path: str) -> None:
    text = _read(path) + "\n"
    new = tidy_interfaces(text)
    if new.strip() != text.strip():
        shutil.copy2(path, path + ".cyn-before-tidy")
        with open(path + ".tmp", "w") as f:
            f.write(new)
        os.replace(path + ".tmp", path)
        print(f"    {path}: removed repeated DHCP blocks (the old file is {path}.cyn-before-tidy)")


def mac_of(port: str) -> str:
    """The card's own address (a bond member shows the bond's, so its permanent one is read first)."""
    return (_read(f"/sys/class/net/{port}/bonding_slave/perm_hwaddr") or _read(f"/sys/class/net/{port}/address")).lower()


def renames(configured: set[str], present: dict[str, str], known: dict[str, str]) -> dict[str, str]:
    """Configured port name -> the name its card has now (pure; unit tested). Only when the card that had the
    name is here under another one; a card that isn't here is left alone. present/known: name -> MAC."""
    by_mac = {}
    for n, m in present.items():
        if m:
            by_mac.setdefault(m, []).append(n)
    out = {}
    for n in sorted(configured):
        m = known.get(n, "")
        now = by_mac.get(m, [])
        if m and len(now) == 1 and now[0] != n:
            out[n] = now[0]
    if len(set(out.values())) != len(out):             # (two names onto one card: something odd - change nothing)
        return {}
    return out


def rename_text(text: str, names: dict[str, str]) -> str:
    """Port names replaced everywhere in an interfaces file, all at once (so two cards can swap names) - whole
    names only: enp3s0 also in enp3s0.20 and "dev enp3s0", never inside enp3s0f1 (pure; unit tested)."""
    if not names:
        return text
    pat = re.compile(r"(?<![\w-])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?=[.:\s]|$)", re.M)
    return pat.sub(lambda m: names[m.group(1)], text)


def rename_config(cfg: dict, names: dict[str, str]) -> dict:
    """The same for Cairnstone's saved network settings (pure; unit tested)."""
    def r(x: str) -> str:
        base, dot, rest = x.partition(".")
        return names.get(base, base) + dot + rest
    cfg = json.loads(json.dumps(cfg))
    for n in cfg.get("nics", []):
        n["name"] = r(n["name"])
    for b in cfg.get("bonds", []):
        b["members"] = [r(m) for m in b.get("members", [])]
    for v in cfg.get("vlans", []):
        v["parent"] = r(v["parent"])
    for rt in cfg.get("routes", []):
        rt["dev"] = r(rt["dev"])
    return cfg


def _known() -> dict:
    try:
        with open(PORTS) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(configured: set[str], present: dict[str, str]) -> None:
    """Note which card each configured port name is (on a healthy start-up, and when settings are confirmed)."""
    known = _known()
    new = {**known, **{n: present[n] for n in configured if present.get(n)}}
    if new != known:
        write_json(PORTS, new, indent=2)


def _configured() -> set[str]:
    return configured_names(_read("/etc/network/interfaces")) | {
        n for f in (os.listdir("/etc/network/interfaces.d") if os.path.isdir("/etc/network/interfaces.d") else [])
        for n in configured_names(_read(os.path.join("/etc/network/interfaces.d", f)))}


def follow_renamed_cards(ports: list[str]) -> dict[str, str]:
    """A remembered card under a new name: move the settings to it and restart the network. Returns the renames."""
    from . import network
    present = {p: mac_of(p) for p in ports}
    names = renames(configured_names(_read(network.IFACES)), present, _known())
    if not names:
        return {}
    text = _read(network.IFACES) + "\n"
    shutil.copy2(network.IFACES, network.BACKUP)
    with open(network.IFACES + ".tmp", "w") as f:
        f.write(rename_text(text, names))
    os.replace(network.IFACES + ".tmp", network.IFACES)
    try:
        with open(network.CFG) as f:
            cfg = json.load(f)
        write_json(network.CFG, rename_config(cfg, names), indent=2)
    except (OSError, ValueError):
        pass
    known = {k: v for k, v in _known().items() if k not in names and k not in names.values()}
    write_json(PORTS, known | {new: present[new] for new in names.values()}, indent=2)
    print("network cards under new names: " + ", ".join(f"{a} is now {b}" for a, b in names.items()) + " - settings moved", flush=True)
    subprocess.run(["/usr/lib/cynthology/net-restart"], capture_output=True, timeout=300)
    return names


def status() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def health_issues() -> dict:
    s = status()
    out = {}
    if s.get("renamed"):
        out["network-renamed"] = {
            "level": "info",
            "title": "Network: settings moved to the renamed port " + ", ".join(s["renamed"].values()),
            "detail": ("A card added or moved changed the network ports' names (" +
                       ", ".join(f"{a} is now {b}" for a, b in s["renamed"].items()) +
                       "). Same network card, so its settings - address, routes, bonds, VLANs - were moved to the new name.")}
    if not os.path.islink(RESOLV) and not nameservers(_read(RESOLV)):
        out["network-no-dns"] = {
            "level": "warning",
            "title": "Network: no DNS server",
            "detail": ("The NAS can't look up internet names, so updates, app installs and cloud backups fail. "
                       "Enter your router's address (or press Use public DNS) in Control Panel > Network > General and press Apply.")}
    if not s.get("port"):
        return out
    return out | {"network-fallback": {
        "level": "warning",
        "title": f"Network: using port {s['port']} temporarily",
        "detail": (f"None of the network ports in the settings ({', '.join(s.get('configured') or []) or 'none'}) had a connection at "
                   f"start-up - was a network card changed? The NAS took an address on {s['port']} by DHCP so you can reach it. "
                   "To keep it, set it up in Control Panel > Network; until then the NAS does this again at each start-up.")}}


def nameservers(text: str) -> list[str]:
    return re.findall(r"^\s*nameserver\s+(\S+)", text, re.M)


def dns_fix(resolv: str, gateway: str) -> str | None:
    """New resolv.conf when there's no DNS server at all (a port switched from DHCP to a fixed address
    loses the one DHCP handed out): the router, which on a home or office network answers DNS. None = leave it."""
    if nameservers(resolv) or not gateway:
        return None
    return ("# Managed by Cairnstone: no DNS server was set, so the router (default gateway) is used.\n"
            "# Change it in Control Panel > Network > General. 1.1.1.1 only answers when the router doesn't: some routers\n"
            "# drop the paired IPv4+IPv6 questions Docker asks, so app downloads failed with only the router.\n" +
            resolv.rstrip() + ("\n" if resolv.strip() else "") + f"nameserver {gateway}\nnameserver {FALLBACK_DNS}\n")


def _gateway() -> str:
    try:
        r = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"\bvia\s+(\d+\.\d+\.\d+\.\d+)", r.stdout)
    return m.group(1) if m else ""


def ensure_dns() -> str:
    """Fill in the router as DNS server when there is none. Returns the server added, or ''."""
    if os.path.islink(RESOLV):                # (systemd-resolved or resolvconf look after it)
        return ""
    new = dns_fix(_read(RESOLV), _gateway())
    if not new:
        return ""
    tmp = RESOLV + ".cyn-tmp"
    with open(tmp, "w") as f:
        f.write(new)
    os.replace(tmp, RESOLV)
    d = nameservers(new)[0]
    if not os.path.exists(RESOLV + ".head"):          # (dhcpcd rewrites resolv.conf: it keeps what's in .head)
        with open(RESOLV + ".head", "w") as f:
            f.write("# Managed by Cairnstone (Control Panel > Network > General) - put first in resolv.conf by dhcpcd\n"
                    f"nameserver {d}\nnameserver {FALLBACK_DNS}\n")
    return d


def _link_up(p: str) -> None:
    subprocess.run(["ip", "link", "set", p, "up"], capture_output=True)


def main() -> int:
    if DEV:
        return 0
    try:
        os.unlink(STATE)
    except OSError:
        pass
    ports = physical()
    try:
        moved = follow_renamed_cards(ports)
    except Exception as e:  # noqa: BLE001
        moved = {}
        print(f"couldn't move the settings to renamed ports: {e}", flush=True)
    if moved:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w") as f:
            json.dump({"renamed": moved, "since": time.time()}, f)
    for _ in range(45):                       # (DHCP on the configured port may take a while)
        if has_ipv4():
            remember(_configured(), {p: mac_of(p) for p in ports})      # (reachable as set up: note which card is which)
            try:
                if d := ensure_dns():
                    print(f"no DNS server was set: using the router {d}", flush=True)
            except OSError as e:
                print(f"couldn't set a DNS server: {e}", flush=True)
            return 0
        time.sleep(1)
    if not ports:
        return 0
    configured = _configured()
    for p in ports:
        _link_up(p)
    time.sleep(8)                             # (a link takes a few seconds to come up after "up")
    carrier = {p: _read(f"/sys/class/net/{p}/carrier") == "1" for p in ports}
    os.makedirs(os.path.dirname(IFACES_TMP), exist_ok=True)
    for p in candidates(ports, configured, carrier):
        print(f"no address on the configured port(s) {sorted(configured) or '-'}: trying DHCP on {p}", flush=True)
        with open(IFACES_TMP, "w") as f:
            f.write(f"iface {p} inet dhcp\n")
        r = subprocess.run(["ifup", "-i", IFACES_TMP, "--force", p], capture_output=True, text=True, timeout=120)
        if has_ipv4():
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE, "w") as f:
                json.dump({"port": p, "configured": sorted(configured), "since": time.time(), **({"renamed": moved} if moved else {})}, f)
            print(f"{p} got an address by DHCP", flush=True)
            subprocess.run(["systemctl", "restart", "cynthology-issue"], capture_output=True)   # (console shows the address)
            return 0
        print(f"{p}: no DHCP answer {(r.stderr or '').strip()[-200:]}", flush=True)
        subprocess.run(["ifdown", "-i", IFACES_TMP, "--force", p], capture_output=True)
    print("no network port got an address", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
