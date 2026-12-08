"""Network settings (ifupdown, Debian's default): DHCP/static IPv4, MTU, DNS, link aggregation, VLANs.

Safe apply: the previous /etc/network/interfaces is kept, and a rollback is scheduled
(systemd timer, 180 s) BEFORE the new configuration is activated. The browser confirms from the
new address; if nobody confirms in time, the NAS restores the old settings by itself.
"""
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import time

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import current_user, require_admin
from .util import DEV, run, STATE_DIR, write_atomic, write_json

router = APIRouter(prefix="/api/network", tags=["network"])
ETC = os.path.join(STATE_DIR, "etc") if DEV else "/etc"
IFACES = os.path.join(ETC, "network", "interfaces")
BACKUP = IFACES + ".cyn-previous"
RESOLV = os.path.join(ETC, "resolv.conf")
RESOLV_BACKUP = RESOLV + ".cyn-previous"
HEAD_MARK = "# Managed by Cairnstone"
OLD_MARKS = (HEAD_MARK, "# Managed by Cynthology")   # (written by versions before the rename)


def _head() -> str:
    return RESOLV + ".head"        # dhcpcd (Debian 13's DHCP client) rewrites resolv.conf and puts this first


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write_dns(servers: list[str]) -> None:
    """The DNS servers, in resolv.conf and - so a DHCP client rewriting resolv.conf keeps them - resolv.conf.head.
    A resolv.conf.head someone else wrote is left alone."""
    if not servers or os.path.islink(RESOLV):
        return
    lines = "".join(f"nameserver {d}\n" for d in servers)
    write_atomic(RESOLV, HEAD_MARK + "\n" + lines)
    if not os.path.exists(_head()) or _read(_head()).startswith(OLD_MARKS):
        write_atomic(_head(), HEAD_MARK + " (Control Panel > Network > General) - put first in resolv.conf by dhcpcd\n" + lines)
CFG = os.path.join(STATE_DIR, "network.json")
PUBLIC_DNS = ["1.1.1.1", "8.8.8.8"]          # Cloudflare, Google - only when no other DNS server is known
ROLLBACK_SECONDS = 180      # (time to accept the browser's certificate warning at a new address)
SKIP = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "wg")
BOND_MODES = {"balance-alb": "Adaptive Load Balancing (no switch setup needed)",
              "active-backup": "Active-Backup (failover only)",
              "802.3ad": "IEEE 802.3ad / LACP (needs a managed switch with LACP)",
              "balance-xor": "Balance-XOR (static link aggregation: the switch ports set up as a static trunk / LAG, no LACP)"}


def _read(path: str) -> str:
    try:
        return open(path).read().strip()
    except OSError:
        return ""


def physical_nics() -> list[str]:
    out = []
    for n in sorted(os.listdir("/sys/class/net")):
        if n.startswith(SKIP) or n.startswith("bond"):
            continue
        if os.path.exists(f"/sys/class/net/{n}/device") or DEV:
            out.append(n)
    return out


def manager() -> str | None:
    """Who else manages networking here (Cairnstone only drives ifupdown)."""
    def active(unit):
        return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0
    if active("NetworkManager"):
        return "NetworkManager"
    if os.path.isdir("/etc/netplan") and any(f.endswith(".yaml") for f in os.listdir("/etc/netplan")):
        return "netplan"
    if active("systemd-networkd") and not os.path.exists("/etc/network/interfaces"):
        return "systemd-networkd"
    return None


def status() -> dict:
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    ifs = []
    for n in sorted(addrs):
        if n.startswith(SKIP):
            continue
        st = stats.get(n)
        ifs.append({
            "name": n, "bond": n.startswith("bond"),
            "mac": next((a.address for a in addrs[n] if a.family == psutil.AF_LINK), ""),
            "up": bool(st and st.isup), "carrier": _read(f"/sys/class/net/{n}/carrier") == "1",
            "speed": st.speed if st and st.speed > 0 else None, "mtu": st.mtu if st else None,
            "ipv4": [f"{a.address}/{ipaddress.IPv4Network(f'0.0.0.0/{a.netmask}').prefixlen}" for a in addrs[n] if a.family == socket.AF_INET],
            "ipv6": [a.address.split("%")[0] for a in addrs[n] if a.family == socket.AF_INET6],
            "master": os.path.basename(os.path.realpath(f"/sys/class/net/{n}/master")) if os.path.exists(f"/sys/class/net/{n}/master") else None,
            "bond_mode": _read(f"/sys/class/net/{n}/bonding/mode").split(" ")[0] or None,
            "bond_active": _read(f"/sys/class/net/{n}/bonding/active_slave") or None,
        })
    gw = ""
    for line in _read("/proc/net/route").splitlines()[1:]:
        f = line.split()
        if f[1] == "00000000":
            gw = socket.inet_ntoa(int(f[2], 16).to_bytes(4, "little"))
            break
    dns = re.findall(r"^nameserver\s+(\S+)", _read("/etc/resolv.conf"), re.M)
    return {"interfaces": ifs, "gateway": gw, "dns": dns, "manager": manager(), "pending": pending()}


# ---------- configuration model ----------

class Ipv4(BaseModel):
    mode: str = "dhcp"            # dhcp | static | off
    address: str = ""             # CIDR, e.g. 192.168.1.50/24
    gateway: str = ""


class Nic(BaseModel):
    name: str
    enabled: bool = True
    mtu: int = 1500
    ipv4: Ipv4 = Ipv4()


class Bond(BaseModel):
    name: str = "bond0"
    mode: str = "balance-alb"
    members: list[str]
    mtu: int = 1500
    ipv4: Ipv4 = Ipv4()


class Vlan(BaseModel):
    parent: str                   # a network port or bond, e.g. ens33 / bond0
    id: int                       # 802.1Q VLAN ID 1-4094
    mtu: int = 1500
    ipv4: Ipv4 = Ipv4()

    @property
    def name(self) -> str:
        return f"{self.parent}.{self.id}"


class Route(BaseModel):
    dest: str                     # network, e.g. 10.20.0.0/16
    gateway: str                  # the router that reaches it
    dev: str                      # port, bond or VLAN it goes out of
    enabled: bool = True


class NetConfig(BaseModel):
    nics: list[Nic]
    bonds: list[Bond] = []
    vlans: list[Vlan] = []
    dns: list[str] = []           # empty = from DHCP
    routes: list[Route] = []      # static routes


def validate(cfg: NetConfig, nics: list[str]) -> None:
    used = set()
    for n in cfg.nics:            # (names go into /etc/network/interfaces: only real ports)
        if n.name not in nics:
            raise HTTPException(400, f"network port {n.name!r} isn't in this NAS (any more): adding, removing or moving a card can "
                                     "rename the ports. Switch {n.name} off (Enabled) and set up the port it is now instead.".replace("{n.name}", n.name))
    for b in cfg.bonds:
        if not re.fullmatch(r"bond[0-9]", b.name):
            raise HTTPException(400, "bond names are bond0..bond9")
        if b.mode not in BOND_MODES:
            raise HTTPException(400, "unknown bond mode")
        if len(b.members) < 2:
            raise HTTPException(400, "a bond needs at least two network ports")
        for m in b.members:
            if m not in nics or m in used:
                raise HTTPException(400, f"port {m} can't be used in {b.name}")
            used.add(m)
    parents = {n.name: n.mtu for n in cfg.nics if n.enabled and n.name not in used} | {b.name: b.mtu for b in cfg.bonds}
    seen = set()
    for v in cfg.vlans:
        if not 1 <= v.id <= 4094:
            raise HTTPException(400, f"VLAN ID {v.id}: must be 1-4094")
        if v.parent not in parents:
            raise HTTPException(400, f"VLAN {v.id}: {v.parent} is not an enabled port or bond")
        if v.name in seen:
            raise HTTPException(400, f"VLAN {v.id} is defined twice on {v.parent}")
        if v.mtu > parents[v.parent]:
            raise HTTPException(400, f"{v.name}: MTU can't be larger than {v.parent}'s ({parents[v.parent]})")
        seen.add(v.name)
    gateways = 0
    has_address = False
    for name, ip, mtu in [(n.name, n.ipv4, n.mtu) for n in cfg.nics if n.enabled and n.name not in used] + \
                         [(b.name, b.ipv4, b.mtu) for b in cfg.bonds] + [(v.name, v.ipv4, v.mtu) for v in cfg.vlans]:
        if not 576 <= mtu <= 9216:
            raise HTTPException(400, f"{name}: MTU must be 576-9216")
        if ip.mode not in ("dhcp", "static", "off"):
            raise HTTPException(400, f"{name}: bad IPv4 mode")
        if ip.mode == "dhcp":
            has_address = True
        if ip.mode == "static":
            if "/" not in ip.address:
                raise HTTPException(400, f"{name}: address must look like 192.168.1.50/24 (the /24 is the subnet size)")
            try:
                iface = ipaddress.IPv4Interface(ip.address)
            except ValueError:
                raise HTTPException(400, f"{name}: address must look like 192.168.1.50/24")
            if iface.network.prefixlen > 30 or iface.ip in (iface.network.network_address, iface.network.broadcast_address):
                raise HTTPException(400, f"{name}: {ip.address} is not a usable host address")
            has_address = True
            if ip.gateway:
                try:
                    gwip = ipaddress.IPv4Address(ip.gateway)
                except ValueError:
                    raise HTTPException(400, f"{name}: bad gateway")
                if gwip not in iface.network:
                    raise HTTPException(400, f"{name}: gateway {gwip} is not in {iface.network}")
                gateways += 1
    if not has_address:
        raise HTTPException(400, "at least one port must have an address, or you would lose access to the NAS")
    if gateways > 1:
        raise HTTPException(400, "only one default gateway is allowed")
    for d in cfg.dns:
        try:
            ipaddress.ip_address(d)
        except ValueError:
            raise HTTPException(400, f"bad DNS server {d}")
    ifaces = {n.name: n.ipv4 for n in cfg.nics if n.enabled and n.name not in used} | \
        {b.name: b.ipv4 for b in cfg.bonds} | {v.name: v.ipv4 for v in cfg.vlans}
    if len(cfg.routes) > 64:
        raise HTTPException(400, "at most 64 static routes")
    seen_routes = set()
    for r in cfg.routes:
        try:
            dest = ipaddress.IPv4Network(r.dest, strict=False)
        except ValueError:
            raise HTTPException(400, f"route {r.dest}: the destination must look like 10.20.0.0/16")
        if dest.prefixlen == 0:
            raise HTTPException(400, "route 0.0.0.0/0 is the default gateway - set it on the port instead")
        try:
            gw = ipaddress.IPv4Address(r.gateway)
        except ValueError:
            raise HTTPException(400, f"route {r.dest}: bad gateway {r.gateway!r}")
        if r.dev not in ifaces:
            raise HTTPException(400, f"route {r.dest}: {r.dev} is not an enabled port, bond or VLAN")
        ip = ifaces[r.dev]
        if ip.mode == "static" and gw not in ipaddress.IPv4Interface(ip.address).network:
            raise HTTPException(400, f"route {r.dest}: gateway {gw} is not in {r.dev}'s network "
                                     f"({ipaddress.IPv4Interface(ip.address).network})")
        if str(dest) in seen_routes:
            raise HTTPException(400, f"route {dest} is listed twice")
        seen_routes.add(str(dest))
        r.dest = str(dest)
    if not cfg.dns and not any(x.ipv4.mode == "dhcp" for x in list(cfg.nics) + list(cfg.bonds) + list(cfg.vlans)):
        raise HTTPException(400, "with only static addresses, enter at least one DNS server")


def render(cfg: NetConfig) -> str:
    """/etc/network/interfaces for a configuration (pure; unit tested)."""
    out = ["# Managed by Cairnstone - edit in Control Panel > Network.", "", "source /etc/network/interfaces.d/*", "",
           "auto lo", "iface lo inet loopback", ""]
    members = {m: b.name for b in cfg.bonds for m in b.members}

    def addr_block(name: str, ip: Ipv4, mtu: int, extra: list[str]) -> list[str]:
        # "auto" (not "allow-hotplug"): brought up at boot AND by `ifup -a`, which restarts and rollbacks rely on
        lines = [f"auto {name}"]
        if ip.mode == "dhcp":
            lines.append(f"iface {name} inet dhcp")
        elif ip.mode == "static":
            lines += [f"iface {name} inet static", f"    address {ip.address}"]
            if ip.gateway:
                lines.append(f"    gateway {ip.gateway}")
        else:
            lines.append(f"iface {name} inet manual")
        if mtu != 1500:
            lines.append(f"    mtu {mtu}")
        lines += [f"    {e}" for e in extra]
        for r in cfg.routes:          # static routes: added when this interface comes up
            if r.enabled and r.dev == name:
                lines += [f"    up ip route replace {r.dest} via {r.gateway} dev {name} || true",
                          f"    down ip route del {r.dest} via {r.gateway} dev {name} || true"]
        lines.append(f"iface {name} inet6 auto")
        return lines + [""]

    for n in cfg.nics:
        if n.name in members:
            out += [f"auto {n.name}", f"iface {n.name} inet manual", f"    bond-master {members[n.name]}"]
            if n.mtu != 1500:
                out.append(f"    mtu {n.mtu}")
            out.append("")
        elif not n.enabled:
            out += [f"# {n.name}: disabled", f"iface {n.name} inet manual", ""]
        else:
            out += addr_block(n.name, n.ipv4, n.mtu, [])
    for b in cfg.bonds:
        extra = [f"bond-slaves {' '.join(b.members)}", f"bond-mode {b.mode}", "bond-miimon 100"]
        if b.mode == "802.3ad":
            extra += ["bond-lacp-rate fast", "bond-xmit-hash-policy layer3+4"]
        if b.mode == "balance-xor":
            extra.append("bond-xmit-hash-policy layer3+4")     # (spread connections, not just hosts)
        if b.mode == "active-backup":
            extra.append(f"bond-primary {b.members[0]}")
        out += addr_block(b.name, b.ipv4, b.mtu, extra)
    for v in sorted(cfg.vlans, key=lambda v: (v.parent, v.id)):   # ifupdown creates <parent>.<id> as an 802.1Q interface
        out += addr_block(v.name, v.ipv4, v.mtu, [f"vlan-raw-device {v.parent}"])
    return "\n".join(out).rstrip() + "\n"


def current_config() -> dict:
    """Saved Cairnstone config, or one derived from the running system for first use."""
    try:
        with open(CFG) as f:
            return {"vlans": [], "routes": [], **json.load(f)}
    except (OSError, ValueError):
        pass
    text = _read(IFACES)
    st = status()
    nics = []
    for n in physical_nics():
        mode = "static" if re.search(rf"^iface {n} inet static", text, re.M) else "dhcp"
        addr = next((i["ipv4"][0] for i in st["interfaces"] if i["name"] == n and i["ipv4"]), "")
        mtu = next((i["mtu"] for i in st["interfaces"] if i["name"] == n and i["mtu"]), 1500)
        nics.append({"name": n, "enabled": True, "mtu": mtu,
                     "ipv4": {"mode": mode, "address": addr if mode == "static" else "", "gateway": st["gateway"] if mode == "static" else ""}})
    return {"nics": nics, "bonds": [], "vlans": [], "dns": []}


# ---------- safe apply ----------

def pending() -> dict | None:
    try:
        with open(os.path.join(STATE_DIR, "network-pending.json")) as f:
            p = json.load(f)
        return p if p["deadline"] > time.time() else None
    except (OSError, ValueError, KeyError):
        return None


def _restart_networking() -> None:
    run(["/usr/lib/cairnstone/net-restart"], check=False)


def with_all_ports(cfg: dict, nics: list[str]) -> dict:
    """Ports that are here but not in the settings (a new card, or one renamed) listed too, switched off, so they
    can be set up (pure; unit tested)."""
    have = {n["name"] for n in cfg.get("nics", [])}
    extra = [{"name": n, "enabled": False, "mtu": 1500, "ipv4": {"mode": "dhcp", "address": "", "gateway": ""}} for n in nics if n not in have]
    return {**cfg, "nics": list(cfg.get("nics", [])) + extra}


@router.get("")
def get_network(_=Depends(current_user)):
    return {"status": status(), "config": with_all_ports(current_config(), physical_nics()), "nics": physical_nics(), "bond_modes": BOND_MODES,
            "rollback_seconds": ROLLBACK_SECONDS, "public_dns": PUBLIC_DNS}


@router.put("")
def apply(body: NetConfig, user=Depends(require_admin)):
    m = manager()
    if m and not DEV:
        raise HTTPException(409, f"networking on this system is managed by {m}; Cairnstone's network settings work with "
                                 f"Debian's default (ifupdown). Change the network with {m}'s own tools.")
    nics = physical_nics()
    body.nics = [n for n in body.nics if n.name in nics or n.enabled]         # (a port that's gone and switched off: dropped)
    validate(body, nics)
    if body.bonds and not DEV and not os.path.exists("/etc/network/if-pre-up.d/ifenslave"):
        raise HTTPException(400, "link aggregation needs the 'ifenslave' package (re-run the Cairnstone installer)")
    if pending():
        raise HTTPException(409, "a previous change is still waiting for confirmation")
    os.makedirs(os.path.dirname(IFACES), exist_ok=True)
    if os.path.exists(IFACES):
        shutil.copy2(IFACES, BACKUP)
    if os.path.exists(RESOLV) and not os.path.islink(RESOLV):
        shutil.copy2(RESOLV, RESOLV_BACKUP)
    if os.path.exists(_head()):
        shutil.copy2(_head(), _head() + ".cyn-previous")
    else:
        _rm(_head() + ".cyn-previous")
    # 1. arm the rollback BEFORE touching anything
    if not DEV:
        run(["systemd-run", f"--on-active={ROLLBACK_SECONDS}", "--timer-property=AccuracySec=1s", "--unit=cyn-net-rollback", "--collect",
             "/usr/lib/cairnstone/net-rollback"])
    # no DHCP left and no DNS servers given: keep the ones in use (DHCP's go away with its lease)
    dhcp_left = any(x.ipv4.mode == "dhcp" and getattr(x, "enabled", True) for x in list(body.nics) + list(body.bonds) + list(body.vlans))
    if not body.dns and not dhcp_left:
        body.dns = [d for d in status()["dns"] if d and not d.startswith("127.")] or PUBLIC_DNS   # (none known: public ones)
    write_json(os.path.join(STATE_DIR, "network-pending.json"), {"deadline": time.time() + ROLLBACK_SECONDS, "config": body.model_dump(),
                                                                 "by": user["user"]})
    # 2. write and activate
    write_atomic(IFACES + ".tmp", render(body))
    os.replace(IFACES + ".tmp", IFACES)
    write_dns(body.dns)
    if not DEV:
        # restart networking in 2 s, from systemd, so this HTTP response still reaches the browser
        run(["systemd-run", "--on-active=2", "--unit=cyn-net-apply", "--collect", "/usr/lib/cairnstone/net-restart"])
    addresses = [x.ipv4.address.split("/")[0] for x in list(body.nics) + list(body.bonds) + list(body.vlans)
                 if x.ipv4.mode == "static" and getattr(x, "enabled", True)]
    return {"ok": True, "rollback_in": ROLLBACK_SECONDS, "static_addresses": addresses}


@router.get("/routes")
def routing_table(_=Depends(require_admin)):
    """The kernel's IPv4 routing table (what is in effect now)."""
    if DEV:
        return [{"dst": "default", "gateway": "192.168.1.1", "dev": "ens33", "protocol": "dhcp", "metric": 100},
                {"dst": "192.168.1.0/24", "gateway": "", "dev": "ens33", "protocol": "kernel", "metric": 100}]
    try:
        rows = json.loads(run(["ip", "-j", "-4", "route", "show", "table", "main"]).stdout or "[]")
    except Exception:  # noqa: BLE001
        rows = []
    return [{"dst": x.get("dst", ""), "gateway": x.get("gateway", ""), "dev": x.get("dev", ""),
             "protocol": x.get("protocol", ""), "metric": x.get("metric", 0)} for x in rows]


@router.post("/confirm")
def confirm(_=Depends(require_admin)):
    p = pending()
    if not p:
        raise HTTPException(409, "nothing to confirm (the change was already confirmed or rolled back)")
    if not DEV:
        subprocess.run(["systemctl", "stop", "cyn-net-rollback.timer"], capture_output=True)
    write_json(CFG, p["config"], indent=2)
    os.remove(os.path.join(STATE_DIR, "network-pending.json"))
    if not DEV:                                 # (reached at the new settings: note which card each port is, and
        from . import netfallback               #  a temporary port from start-up is now set up for good)
        try:
            netfallback.remember(netfallback.configured_names(_read(IFACES)), {n: netfallback.mac_of(n) for n in physical_nics()})
            os.unlink(netfallback.STATE)
        except OSError:
            pass
    return {"ok": True}


def rollback() -> None:
    """Called by the cyn-net-rollback timer when the change was not confirmed in time."""
    pend = os.path.join(STATE_DIR, "network-pending.json")
    if not os.path.exists(pend):
        return
    if os.path.exists(BACKUP):
        shutil.copy2(BACKUP, IFACES)
    if os.path.exists(RESOLV_BACKUP):
        shutil.copy2(RESOLV_BACKUP, RESOLV)
    if os.path.exists(_head() + ".cyn-previous"):
        shutil.copy2(_head() + ".cyn-previous", _head())
    elif _read(_head()).startswith(OLD_MARKS):
        _rm(_head())
    os.remove(pend)
    _restart_networking()
    from .backup import _alert   # logs + emails
    _alert({"name": "network"}, "warning", "Network change rolled back",
           f"The new network settings were not confirmed within {ROLLBACK_SECONDS} seconds, so the previous settings were restored.")


def reset_to_dhcp() -> NetConfig:
    """Console recovery (sudo cairnstone reset-network): every wired port on DHCP, no bonds, VLANs or static
    routes - for when a network change left the NAS unreachable. The previous file is kept as interfaces.cyn-previous."""
    cfg = NetConfig(nics=[Nic(name=n) for n in physical_nics()])
    if os.path.exists(IFACES):
        shutil.copy2(IFACES, BACKUP)
    write_atomic(IFACES + ".tmp", render(cfg))
    os.replace(IFACES + ".tmp", IFACES)
    write_json(CFG, cfg.model_dump(), indent=2)
    for f in (os.path.join(STATE_DIR, "network-pending.json"),):
        if os.path.exists(f):
            os.remove(f)
    if not DEV:
        run(["systemctl", "stop", "cyn-net-rollback.timer"], check=False)
        _restart_networking()
    return cfg


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["reset-dhcp"]:
        c = reset_to_dhcp()
        print("All network ports now get their address by DHCP:", ", ".join(n.name for n in c.nics))
        print("Find the NAS at http://<its new address>:5000 - your router's DHCP list or 'cairnstone status' shows it.")
    elif sys.argv[1:] == ["rollback"]:
        rollback()
