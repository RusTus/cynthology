"""Network set-up that must work on real boxes: several ports and none configured (fresh ISO install),
and moving the NAS to a new fixed address."""
import os
import re
import subprocess

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import network as net  # noqa: E402
from cairnstone.network import Ipv4, NetConfig, Nic  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _port_block() -> str:
    """The installer's 'configure every wired port' step, cut out of install.sh."""
    text = open(os.path.join(ROOT, "install.sh")).read()
    m = re.search(r"^IFC=\$\{CYN_TEST_IFC.*?^fi$", text, re.S | re.M)
    assert m, "the port set-up step is missing from install.sh"
    return m.group(0)


def _fake_sys(tmp_path, ports):
    sysnet = tmp_path / "sys"
    for name, kind in ports:
        d = sysnet / name
        d.mkdir(parents=True)
        if kind in ("wired", "wifi"):
            (d / "device").mkdir()
        if kind == "wifi":
            (d / "wireless").mkdir()
    return sysnet


def _run(tmp_path, ifaces_text, ports):
    ifc = tmp_path / "etc" / "interfaces"
    ifc.parent.mkdir(parents=True, exist_ok=True)
    ifc.write_text(ifaces_text)
    sysnet = _fake_sys(tmp_path, ports)
    subprocess.run(["bash", "-c", "set -euo pipefail\n" + _port_block()], check=True, capture_output=True,
                   env={**os.environ, "CYN_TEST_IFC": str(ifc), "CYN_TEST_SYSNET": str(sysnet)})
    return ifc.read_text()


PORTS = [("lo", "virtual"), ("enp3s0", "wired"), ("enp5s0f0", "wired"), ("enp5s0f1", "wired"),
         ("docker0", "virtual"), ("wlp2s0", "wifi")]


def test_fresh_install_with_no_port_set_up_gets_every_wired_port(tmp_path):
    out = _run(tmp_path, "auto lo\niface lo inet loopback\n", PORTS)
    for p in ("enp3s0", "enp5s0f0", "enp5s0f1"):
        assert f"allow-hotplug {p}\niface {p} inet dhcp" in out
    assert "docker0" not in out and "wlp2s0" not in out


def test_a_port_debian_set_up_is_left_alone(tmp_path):
    text = "auto lo\niface lo inet loopback\nallow-hotplug enp3s0\niface enp3s0 inet dhcp\n"
    assert _run(tmp_path, text, PORTS) == text


def test_an_update_doesnt_add_them_again(tmp_path):
    # (the real install.sh runs with pipefail and an empty interfaces.d: that once appended these on every update)
    text = "auto lo\niface lo inet loopback\n\nauto enp3s0\niface enp3s0 inet static\n    address 10.1.1.5/16\n"
    (tmp_path / "etc" / "interfaces.d").mkdir(parents=True)
    assert _run(tmp_path, text, PORTS) == text


def test_repeated_blocks_tidied():
    from cairnstone import netfallback as nf
    head = "auto lo\niface lo inet loopback\n\nauto enp4s0\niface enp4s0 inet static\n    address 10.1.1.5/16\n\nauto enp6s0f0\niface enp6s0f0 inet dhcp\n"
    rep = "".join(f"\nallow-hotplug {p}\niface {p} inet dhcp\niface {p} inet6 auto\n" for p in ("enp4s0", "enp6s0f0", "enp9s0")) * 5
    assert nf.tidy_interfaces(head + rep) == head + "\nallow-hotplug enp9s0\niface enp9s0 inet dhcp\niface enp9s0 inet6 auto\n"
    assert nf.tidy_interfaces(head) == head


@pytest.fixture
def fake_net(tmp_path, monkeypatch):
    for name in ("IFACES", "BACKUP", "RESOLV", "RESOLV_BACKUP"):
        monkeypatch.setattr(net, name, str(tmp_path / name.lower()))
    monkeypatch.setattr(net, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(net, "manager", lambda: None)
    monkeypatch.setattr(net, "physical_nics", lambda: ["enp3s0", "enp5s0f0"])
    monkeypatch.setattr(net, "status", lambda: {"interfaces": [], "gateway": "10.1.1.1", "dns": ["10.1.1.1"],
                                                 "manager": None, "pending": None})
    return tmp_path


def _static_only(dns=()):
    return NetConfig(nics=[Nic(name="enp3s0", enabled=False),
                           Nic(name="enp5s0f0", ipv4=Ipv4(mode="static", address="10.1.1.250/20", gateway="10.1.1.1"))],
                     dns=list(dns))


def test_move_to_fixed_address_keeps_dns_and_records_who(fake_net):
    r = net.apply(_static_only(), {"user": "rustus", "admin": True})
    assert r["static_addresses"] == ["10.1.1.250"]
    p = net.pending()
    assert p["by"] == "rustus"                               # (their own session confirms at the new address)
    assert p["config"]["dns"] == ["10.1.1.1"]                # (DHCP's DNS went away with the lease)
    assert "nameserver 10.1.1.1" in open(net.RESOLV).read()
    assert p["deadline"] - __import__("time").time() > 150   # (time to accept a certificate warning)
    net.confirm()
    assert net.current_config()["nics"][1]["ipv4"]["address"] == "10.1.1.250/20"


def test_fixed_addresses_and_no_dns_known_uses_public_dns(fake_net, monkeypatch):
    monkeypatch.setattr(net, "status", lambda: {"interfaces": [], "gateway": "", "dns": [], "manager": None, "pending": None})
    net.apply(_static_only(), {"user": "rustus", "admin": True})
    assert net.pending()["config"]["dns"] == ["1.1.1.1", "8.8.8.8"]


def test_dns_given_is_used_as_is(fake_net):
    net.apply(_static_only(dns=["10.1.1.53"]), {"user": "rustus", "admin": True})
    assert net.pending()["config"]["dns"] == ["10.1.1.53"]


def test_restore_clears_ports_before_bringing_them_up():
    text = open(os.path.join(ROOT, "rootfs/usr/lib/cairnstone/net-restart")).read()
    assert text.index("addr flush") < text.index("\nifup -a")
