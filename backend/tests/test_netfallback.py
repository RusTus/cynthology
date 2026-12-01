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
