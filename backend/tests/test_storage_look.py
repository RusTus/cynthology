import os

os.environ["CYN_DEV"] = "1"

from cairnstone import storage  # noqa: E402


def test_measure_read_on_a_file(tmp_path):
    f = tmp_path / "blob"
    f.write_bytes(os.urandom(8 << 20))
    mbs = storage.measure_read(str(f), 1 << 20, 0.5, block=1 << 20)
    assert mbs > 0
    assert storage.measure_random(str(f), 0.2, 8 << 20) > 0


def test_upcoming_follows_the_due_sums(monkeypatch, tmp_path):
    now = 1_800_000_000
    day = 86400
    monkeypatch.setattr(storage, "MAINT", str(tmp_path / "m.json"))
    monkeypatch.setattr(storage, "scrub_schedule", lambda: "monthly")
    monkeypatch.setattr(storage, "smart_tests_on", lambda: True)
    monkeypatch.setattr(storage, "pools", lambda: [{"id": 1, "label": "Volume 1", "mount": "/volume1"}])
    storage.write_json(storage.MAINT, {"scrub_since": now - 10 * day,
                                       "smart": {"A": {"since": now - 40 * day, "short": now - 2 * day, "long": now - 25 * day},
                                                 "B": {"since": now - 3 * day, "short": now - 1 * day}}})
    u = storage.upcoming(now)
    assert u["scrub"][0]["next"] == now + 20 * day
    assert u["short"] == now + 5 * day                       # A's short was 2 days ago
    assert u["long"] == now + 4 * day                         # B appeared 3 days ago: its first long test comes 7 days after
    storage.write_json(storage.MAINT, {})
    u = storage.upcoming(now)
    assert u["short"] == now + day and u["long"] == now + storage.LONG_FIRST


def test_upcoming_off(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "MAINT", str(tmp_path / "m.json"))
    monkeypatch.setattr(storage, "scrub_schedule", lambda: "off")
    monkeypatch.setattr(storage, "smart_tests_on", lambda: False)
    u = storage.upcoming(1_800_000_000)
    assert u["scrub"] == [] and u["short"] is None and u["long"] is None
