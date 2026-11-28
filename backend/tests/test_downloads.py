"""Download Station: aria2's configuration and service are locked down."""
from cynthology.downloads import DEFAULTS, render_conf, render_unit


def test_conf():
    c = render_conf({**DEFAULTS, "down_kbps": 500, "seed_hours": 2}, "s3cret")
    assert "rpc-listen-all=false" in c and "rpc-secret=s3cret" in c and "check-certificate=true" in c
    assert "max-overall-download-limit=500K" in c and "seed-time=120" in c and "allow-overwrite=false" in c


def test_unit_is_hardened():
    u = render_unit()
    for x in ("User=cyn-download", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "CapabilityBoundingSet=",
              "PrivateDevices=yes"):
        assert x in u
