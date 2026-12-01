"""Network fallback at start-up: a NAS whose network card was swapped must not become unreachable.

Debian names a network port after its slot (enp3s0, enp4s0...) and /etc/network/interfaces names the
port it was set up with, so a new card - a new name - is never configured: no address, no way in
but a screen and keyboard. This runs once at start-up, after Debian's own networking: if no network
port has an IPv4 address, it brings up every wired port that has a cable plugged in and asks DHCP
for an address there (one temporary configuration in /run - nothing is changed for good). The
System Health widget and Control Panel > Network then say which port is on the fallback, so the
administrator can save it as the NAS's port."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from .util import DEV

STATE = "/run/cynthology/net-fallback.json"
IFACES_TMP = "/run/cynthology/fallback-interfaces"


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


def status() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def health_issues() -> dict:
    s = status()
    if not s.get("port"):
        return {}
    return {"network-fallback": {
        "level": "warning",
        "title": f"Network: using port {s['port']} temporarily",
        "detail": (f"None of the network ports in the settings ({', '.join(s.get('configured') or []) or 'none'}) had a connection at "
                   f"start-up - was a network card changed? The NAS took an address on {s['port']} by DHCP so you can reach it. "
                   "To keep it, set it up in Control Panel > Network; until then the NAS does this again at each start-up.")}}


def _link_up(p: str) -> None:
    subprocess.run(["ip", "link", "set", p, "up"], capture_output=True)


def main() -> int:
    if DEV:
        return 0
    try:
        os.unlink(STATE)
    except OSError:
        pass
    for _ in range(45):                       # (DHCP on the configured port may take a while)
        if has_ipv4():
            return 0
        time.sleep(1)
    ports = physical()
    if not ports:
        return 0
    configured = configured_names(_read("/etc/network/interfaces")) | {
        n for f in (os.listdir("/etc/network/interfaces.d") if os.path.isdir("/etc/network/interfaces.d") else [])
        for n in configured_names(_read(os.path.join("/etc/network/interfaces.d", f)))}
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
                json.dump({"port": p, "configured": sorted(configured), "since": time.time()}, f)
            print(f"{p} got an address by DHCP", flush=True)
            subprocess.run(["systemctl", "restart", "cynthology-issue"], capture_output=True)   # (console shows the address)
            return 0
        print(f"{p}: no DHCP answer {(r.stderr or '').strip()[-200:]}", flush=True)
        subprocess.run(["ifdown", "-i", IFACES_TMP, "--force", p], capture_output=True)
    print("no network port got an address", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
