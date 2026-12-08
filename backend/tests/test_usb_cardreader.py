"""A card put into (or taken out of) a card reader that stays plugged in."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CYN_DEV", "1")
from cairnstone import usb  # noqa: E402


def _setup(monkeypatch, states):
    calls = {"mount": 0, "cleanup": 0}
    monkeypatch.setattr(usb.os.path, "exists", lambda p: True)
    monkeypatch.setattr(usb, "_lsblk", lambda dev=None: [states.pop(0) if len(states) > 1 else states[0]])
    monkeypatch.setattr(usb, "mount_disk", lambda k: calls.__setitem__("mount", calls["mount"] + 1) or ["usbshare2"])
    monkeypatch.setattr(usb, "cleanup_removed", lambda: calls.__setitem__("cleanup", calls["cleanup"] + 1))
    monkeypatch.setattr(usb.time, "sleep", lambda s: None)
    return calls


def test_card_in_is_mounted_once_its_partition_shows(monkeypatch):
    blank = {"name": "sdf", "size": 4_000_000_000, "fstype": None, "children": []}
    ready = {"name": "sdf", "size": 4_000_000_000, "children": [{"name": "sdf1", "fstype": "vfat"}]}
    calls = _setup(monkeypatch, [blank, blank, ready])
    assert usb.media_changed("sdf") == ["usbshare2"]
    assert calls == {"mount": 1, "cleanup": 1}


def test_card_out_only_cleans_up(monkeypatch):
    calls = _setup(monkeypatch, [{"name": "sdf", "size": 0, "fstype": None}])
    assert usb.media_changed("sdf") == []
    assert calls == {"mount": 0, "cleanup": 1}


def test_card_without_a_known_filesystem_is_left_alone(monkeypatch):
    calls = _setup(monkeypatch, [{"name": "sdf", "size": 4_000_000_000, "children": [{"name": "sdf1", "fstype": "weird"}]}])
    assert usb.media_changed("sdf", tries=3) == []
    assert calls["mount"] == 0


def test_udev_rule_watches_card_readers():
    rules = open(os.path.join(os.path.dirname(__file__), "..", "..", "rootfs", "etc", "udev", "rules.d", "90-cairnstone-usb.rules")).read()
    assert 'ATTR{events_poll_msecs}="2000"' in rules and "DISK_MEDIA_CHANGE" in rules and "cyn-usb-media@%k.service" in rules
    unit = open(os.path.join(os.path.dirname(__file__), "..", "..", "systemd", "cyn-usb-media@.service")).read()
    assert "cairnstone.usb change %I" in unit
