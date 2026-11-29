"""Remote access (remote.py): the Tailscale repository key is accepted only with the pinned fingerprint, and
the firewall lets the tailnet in only while remote access is on (and trusted)."""
import os

import pytest

from cynthology import firewall as fw
from cynthology import remote

KEY = os.path.join(os.path.dirname(__file__), "data", "tailscale-archive-keyring.gpg")


def test_fingerprint_of_tailscale_key():
    assert remote.openpgp_fingerprint(open(KEY, "rb").read()) == remote.KEY_FPR


def test_other_data_rejected():
    with pytest.raises(ValueError):
        remote.openpgp_fingerprint(b"<html>not a key</html>")
    with pytest.raises(ValueError):
        remote.openpgp_fingerprint(b"")
    data = bytearray(open(KEY, "rb").read())
    data[20] ^= 0xFF                                  # (one changed byte: another fingerprint)
    assert remote.openpgp_fingerprint(bytes(data)) != remote.KEY_FPR


@pytest.mark.parametrize("cfg,udp,iface", [({}, False, False), ({"enabled": True}, True, True),
                                           ({"enabled": True, "trust": False}, True, False),
                                           ({"enabled": False, "trust": True}, False, False)])
def test_firewall(monkeypatch, cfg, udp, iface):
    monkeypatch.setattr(remote, "load", lambda: cfg)
    t = fw.render(fw.Config(enabled=True, default="deny", rules=[]).model_dump())
    assert ("udp dport 41641 accept" in t) == udp
    assert ('iifname "tailscale0" accept' in t) == iface
