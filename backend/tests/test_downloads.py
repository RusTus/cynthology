"""Download Station: aria2's configuration and service are locked down."""
from cairnstone.downloads import DEFAULTS, render_conf, render_unit
from cairnstone import downloads


def test_conf():
    c = render_conf({**DEFAULTS, "down_kbps": 500, "seed_hours": 2}, "s3cret")
    assert "rpc-listen-all=false" in c and "rpc-secret=s3cret" in c and "check-certificate=true" in c
    assert "max-overall-download-limit=500K" in c and "seed-time=120" in c and "allow-overwrite=false" in c


def test_unit_is_hardened():
    u = render_unit()
    for x in ("User=cyn-download", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "CapabilityBoundingSet=",
              "PrivateDevices=yes"):
        assert x in u


def test_firewall_blocks_the_nas_and_lan():
    r = downloads.render_nft(123, False)
    assert "meta skuid 123 ct state new ip daddr" in r and "127.0.0.0/8" in r and "192.168.0.0/16" in r and "fc00::/7" in r
    assert "udp dport 53 accept" in r
    r = downloads.render_nft(123, True)
    assert "192.168.0.0/16" not in r and "127.0.0.0/8" in r and "fc00::/7" not in r


def test_unit_only_writes_staging():
    u = downloads.render_unit()
    assert "-/volume1/@cyn-downloads" in u and "nft -f" in u
