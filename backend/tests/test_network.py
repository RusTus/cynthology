import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import network  # noqa: E402
from cairnstone.network import Bond, Ipv4, NetConfig, Nic, render, validate  # noqa: E402

NICS = ["ens33", "ens34", "ens35"]


def cfg(**kw):
    base = dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.50/24", gateway="192.168.1.1")),
                      Nic(name="ens34"), Nic(name="ens35", enabled=False)], dns=["1.1.1.1"])
    base.update(kw)
    return NetConfig(**base)


def test_render_static_dhcp_disabled():
    t = render(cfg())
    assert "iface ens33 inet static\n    address 192.168.1.50/24\n    gateway 192.168.1.1" in t
    assert "iface ens34 inet dhcp" in t
    assert "# ens35: disabled\niface ens35 inet manual" in t
    assert "iface lo inet loopback" in t and "inet6 auto" in t


def test_render_bond_lacp_jumbo():
    c = cfg(nics=[Nic(name="ens34"), Nic(name="ens35")],
            bonds=[Bond(name="bond0", mode="802.3ad", members=["ens34", "ens35"], mtu=9000,
                        ipv4=Ipv4(mode="static", address="10.0.0.5/24", gateway="10.0.0.1"))])
    t = render(c)
    assert "auto ens34\niface ens34 inet manual\n    bond-master bond0" in t
    assert "allow-hotplug" not in t
    assert "auto bond0\niface bond0 inet static" in t
    assert "bond-slaves ens34 ens35" in t and "bond-mode 802.3ad" in t and "bond-lacp-rate fast" in t
    assert "mtu 9000" in t


@pytest.mark.parametrize("bad,msg", [
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.50"))]), "address must look like"),
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.0/24"))]), "not a usable host"),
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.50/24", gateway="10.0.0.1"))]), "is not in"),
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="off")), Nic(name="ens34", enabled=False)]), "lose access"),
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.50/24"))], dns=[]), "DNS"),
    (dict(nics=[Nic(name="ens33", mtu=20000)]), "MTU"),
    (dict(bonds=[Bond(members=["ens34"])]), "at least two"),
    (dict(bonds=[Bond(members=["ens34", "eth9"])]), "can't be used"),
    (dict(nics=[Nic(name="ens33", ipv4=Ipv4(mode="static", address="192.168.1.50/24", gateway="192.168.1.1")),
                Nic(name="ens34", ipv4=Ipv4(mode="static", address="10.0.0.5/24", gateway="10.0.0.1"))]), "one default gateway"),
])
def test_validation(bad, msg):
    with pytest.raises(HTTPException) as e:
        validate(cfg(**bad), NICS)
    assert msg in e.value.detail


def test_valid_config_passes():
    validate(cfg(), NICS)


def test_vlans_render_and_validate():
    from cairnstone.network import Vlan
    c = cfg(vlans=[Vlan(parent="ens34", id=20, ipv4=Ipv4(mode="static", address="10.20.0.5/24")),
                   Vlan(parent="ens34", id=10)])
    validate(c, NICS)
    t = render(c)
    assert "auto ens34.10\niface ens34.10 inet dhcp\n    vlan-raw-device ens34" in t
    assert "iface ens34.20 inet static\n    address 10.20.0.5/24" in t
    assert t.index("ens34.10") < t.index("ens34.20")
    for bad in [Vlan(parent="ens35", id=5), Vlan(parent="ens34", id=0), Vlan(parent="ens34", id=5000), Vlan(parent="ens34", id=7, mtu=9000)]:
        with pytest.raises(HTTPException):
            validate(cfg(vlans=[bad]), NICS)
    with pytest.raises(HTTPException):
        validate(cfg(vlans=[Vlan(parent="ens34", id=7), Vlan(parent="ens34", id=7)]), NICS)


def test_render_balance_xor():
    from cairnstone.network import Bond
    c = cfg(nics=[Nic(name="ens33"), Nic(name="ens34")],
            bonds=[Bond(name="bond0", mode="balance-xor", members=["ens33", "ens34"], ipv4=Ipv4(mode="dhcp"))])
    out = render(c)
    assert "bond-mode balance-xor" in out and "bond-xmit-hash-policy layer3+4" in out and "lacp" not in out
    validate(c, NICS)


def test_static_routes_render_and_validate():
    from cairnstone.network import Route
    c = cfg(routes=[Route(dest="10.20.5.0/16", gateway="192.168.1.254", dev="ens33"),
                    Route(dest="172.16.0.0/12", gateway="10.0.0.1", dev="ens34", enabled=False)])
    validate(c, NICS)
    assert c.routes[0].dest == "10.20.0.0/16"           # (normalised)
    t = render(c)
    assert "    up ip route replace 10.20.0.0/16 via 192.168.1.254 dev ens33 || true" in t
    assert "    down ip route del 10.20.0.0/16 via 192.168.1.254 dev ens33 || true" in t
    assert "172.16.0.0/12" not in t                     # (switched off)
    for routes, msg in [([Route(dest="10.1.0.0/16", gateway="10.9.9.9", dev="ens33")], "not in ens33"),
                        ([Route(dest="10.1.0.0/16", gateway="192.168.1.9", dev="ens35")], "not an enabled"),
                        ([Route(dest="0.0.0.0/0", gateway="192.168.1.9", dev="ens33")], "default gateway"),
                        ([Route(dest="nope", gateway="192.168.1.9", dev="ens33")], "destination"),
                        ([Route(dest="10.1.0.0/16", gateway="192.168.1.9", dev="ens33")] * 2, "twice")]:
        with pytest.raises(HTTPException) as e:
            validate(cfg(routes=routes), NICS)
        assert msg in e.value.detail


def test_reset_to_dhcp(tmp_path, monkeypatch):
    from cairnstone import network
    monkeypatch.setattr(network, "IFACES", str(tmp_path / "interfaces"))
    monkeypatch.setattr(network, "BACKUP", str(tmp_path / "interfaces.cyn-previous"))
    monkeypatch.setattr(network, "CFG", str(tmp_path / "network.json"))
    monkeypatch.setattr(network, "physical_nics", lambda: ["enp3s0", "enp5s0f0"])
    (tmp_path / "interfaces").write_text("iface enp3s0 inet static\n    address 10.9.9.9/24\n")
    c = network.reset_to_dhcp()
    t = (tmp_path / "interfaces").read_text()
    assert "iface enp3s0 inet dhcp" in t and "iface enp5s0f0 inet dhcp" in t and "10.9.9.9" not in t
    assert "10.9.9.9" in (tmp_path / "interfaces.cyn-previous").read_text()
    assert [n.name for n in c.nics] == ["enp3s0", "enp5s0f0"] and not c.routes


def test_ports_not_in_the_settings_are_listed():
    from cairnstone import network as nw
    cfg = {"nics": [{"name": "enp3s0", "enabled": True, "mtu": 1500, "ipv4": {"mode": "static", "address": "10.1.1.5/16", "gateway": ""}}], "bonds": []}
    out = nw.with_all_ports(cfg, ["enp4s0", "enp6s0f0"])
    assert [n["name"] for n in out["nics"]] == ["enp3s0", "enp4s0", "enp6s0f0"] and not out["nics"][1]["enabled"]
    assert len(cfg["nics"]) == 1


def test_dns_kept_when_dhcpcd_rewrites_resolv_conf(tmp_path, monkeypatch):
    rc, head = tmp_path / "resolv.conf", tmp_path / "resolv.conf.head"
    monkeypatch.setattr(network, "RESOLV", str(rc))
    rc.write_text("# Generated by dhcpcd\n")
    network.write_dns(["10.1.1.1"])
    assert "nameserver 10.1.1.1" in rc.read_text() and "nameserver 10.1.1.1" in head.read_text()
    network.write_dns(["10.1.1.2"])                   # (ours: replaced)
    assert "10.1.1.2" in head.read_text() and "10.1.1.1" not in head.read_text()
    head.write_text("nameserver 192.0.2.9\n")           # (someone else's: left alone)
    network.write_dns(["10.1.1.3"])
    assert head.read_text() == "nameserver 192.0.2.9\n"
