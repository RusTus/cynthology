"""Network fallback after a network card change: which ports Debian sets up, which to try."""
import os

os.environ["CYN_DEV"] = "1"

from cynthology import netfallback as nf  # noqa: E402


def test_configured_names():
    text = """# Managed by Cynthology
source /etc/network/interfaces.d/*
auto lo
iface lo inet loopback
allow-hotplug enp3s0
iface enp3s0 inet dhcp
auto bond0
iface bond0 inet static
    bond-slaves eno1 eno2   # two ports
auto enp3s0.20
iface enp3s0.20 inet dhcp
"""
    assert nf.configured_names(text) == {"lo", "enp3s0", "bond0", "eno1", "eno2"}


def test_candidates_prefer_new_ports_with_a_cable():
    ports = ["enp3s0", "enp4s0", "enp5s0f0", "enp5s0f1"]
    carrier = {"enp3s0": True, "enp4s0": False, "enp5s0f0": True, "enp5s0f1": True}
    assert nf.candidates(ports, {"enp3s0"}, carrier) == ["enp5s0f0", "enp5s0f1", "enp3s0"]
    assert nf.candidates(ports, set(), {}) == []


def test_health_issue(tmp_path, monkeypatch):
    monkeypatch.setattr(nf, "STATE", str(tmp_path / "s.json"))
    assert nf.health_issues() == {}
    (tmp_path / "s.json").write_text('{"port": "enp5s0f0", "configured": ["enp3s0"], "since": 1}')
    i = nf.health_issues()["network-fallback"]
    assert "enp5s0f0" in i["title"] and "enp3s0" in i["detail"]


# ---------- the same card under a new name (a card added renumbered the PCIe buses) ----------

A, B, C = "aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:02", "aa:aa:aa:aa:aa:03"


def test_renames_follow_the_card():
    known = {"enp3s0": A, "enp4s0": B}
    assert nf.renames({"enp3s0"}, {"enp4s0": A, "enp5s0": B}, known) == {"enp3s0": "enp4s0"}
    # both shifted: each name follows its own card, even onto a name the other one had
    assert nf.renames({"enp3s0", "enp4s0"}, {"enp4s0": A, "enp5s0": B}, known) == {"enp3s0": "enp4s0", "enp4s0": "enp5s0"}
    assert nf.renames({"enp3s0"}, {"enp3s0": A, "enp4s0": B}, known) == {}            # nothing moved
    assert nf.renames({"enp3s0"}, {"enp4s0": C}, known) == {}                         # the card is gone: leave it
    assert nf.renames({"enp3s0"}, {"enp4s0": A}, {}) == {}                            # never seen: can't tell
    assert nf.renames({"enp3s0", "enp4s0"}, {"enp9s0": A}, {"enp3s0": A, "enp4s0": A}) == {}   # odd: do nothing


def test_rename_text_and_config():
    text = """auto enp3s0
iface enp3s0 inet static
    address 192.168.1.50/24
    up ip route replace 10.20.0.0/16 via 192.168.1.254 dev enp3s0 || true
auto enp3s0.20
iface enp3s0.20 inet dhcp
    vlan-raw-device enp3s0
auto enp3s0f1
iface enp3s0f1 inet dhcp
auto enp4s0
iface enp4s0 inet manual
"""
    out = nf.rename_text(text, {"enp3s0": "enp4s0", "enp4s0": "enp5s0"})
    assert "iface enp4s0 inet static" in out and "dev enp4s0 ||" in out and "iface enp4s0.20 inet dhcp" in out
    assert "vlan-raw-device enp4s0\n" in out and "iface enp3s0f1 inet dhcp" in out and "iface enp5s0 inet manual" in out
    cfg = {"nics": [{"name": "enp3s0"}, {"name": "eno1"}], "bonds": [{"name": "bond0", "members": ["enp3s0", "eno1"]}],
           "vlans": [{"parent": "enp3s0", "id": 20}], "routes": [{"dev": "enp3s0.20"}, {"dev": "bond0"}]}
    r = nf.rename_config(cfg, {"enp3s0": "enp4s0"})
    assert [n["name"] for n in r["nics"]] == ["enp4s0", "eno1"] and r["bonds"][0]["members"] == ["enp4s0", "eno1"]
    assert r["vlans"][0]["parent"] == "enp4s0" and [x["dev"] for x in r["routes"]] == ["enp4s0.20", "bond0"]
    assert cfg["nics"][0]["name"] == "enp3s0"                                        # (a copy)


def test_settings_move_to_the_renamed_card(tmp_path, monkeypatch):
    from cynthology import network
    ifaces = tmp_path / "interfaces"
    ifaces.write_text("auto enp3s0\niface enp3s0 inet static\n    address 192.168.1.50/24\n    gateway 192.168.1.1\n")
    (tmp_path / "network.json").write_text('{"nics": [{"name": "enp3s0"}]}')
    monkeypatch.setattr(network, "IFACES", str(ifaces))
    monkeypatch.setattr(network, "BACKUP", str(ifaces) + ".cyn-previous")
    monkeypatch.setattr(network, "CFG", str(tmp_path / "network.json"))
    monkeypatch.setattr(nf, "PORTS", str(tmp_path / "ports.json"))
    macs = {"enp4s0": A, "enp5s0": B}
    monkeypatch.setattr(nf, "mac_of", lambda p: macs.get(p, ""))
    ran = []
    monkeypatch.setattr(nf.subprocess, "run", lambda cmd, **kw: ran.append(cmd))
    assert nf.follow_renamed_cards(["enp4s0", "enp5s0"]) == {}                       # nothing remembered yet
    nf.remember({"enp3s0"}, {"enp3s0": A})
    assert nf.follow_renamed_cards(["enp4s0", "enp5s0"]) == {"enp3s0": "enp4s0"}
    assert "iface enp4s0 inet static" in ifaces.read_text() and "enp3s0" in (tmp_path / "interfaces.cyn-previous").read_text()
    assert '"enp4s0"' in (tmp_path / "network.json").read_text()
    assert nf._known() == {"enp4s0": A} and ran == [["/usr/lib/cynthology/net-restart"]]
    assert nf.follow_renamed_cards(["enp4s0", "enp5s0"]) == {}                       # and only once
