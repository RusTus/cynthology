import json
import os

from cairnstone import agentos


def test_usage_counts_thinking_minutes_per_model(tmp_path):
    db = agentos.connect(str(tmp_path / "a.db"))
    now = 10 * 86400 + 3600
    rows = [(now - 60, 80, 6000, 12288, json.dumps(["qwen3:8b"])),
            (now - 30, 50, 6000, 12288, json.dumps(["qwen3:8b", "hermes-agent:latest"])),
            (now - 90, 5, 6000, 12288, json.dumps(["qwen3:8b"])),          # (loaded but idle: not counted)
            (now - 120, 90, 3000, 12288, json.dumps([])),                 # (pictures)
            (now - 2 * 86400, 70, 6000, 12288, json.dumps(["qwen3:8b"]))]  # (another day: this week only)
    db.executemany("INSERT INTO gpu VALUES (?, ?, ?, ?, ?)", rows)
    u = agentos.usage(db, now)
    by = {m["model"]: m for m in u["by_model"]}
    assert by["qwen3:8b"]["today"] == 0.8 and by["qwen3:8b"]["week"] == 1.2
    assert by["hermes-agent:latest"]["today"] == 0.2
    assert u["other_minutes"]["today"] == 0.5 and u["thinking_today"] == 1.0
    assert u["vram_total"] == 12288 and len(u["t"]) == len(u["busy"]) and any(b is not None for b in u["busy"])


def test_recent_files_newest_first_without_hidden_or_links(tmp_path):
    (tmp_path / "notes").mkdir()
    (tmp_path / ".hermes").mkdir()
    for i, p in enumerate(["a.md", "notes/b.md", ".hidden", ".hermes/c.md"]):
        f = tmp_path / p
        f.write_text("x")
        os.utime(f, (1000 + i, 1000 + i))
    (tmp_path / "link").symlink_to("/etc/passwd")
    got = agentos.recent_files(str(tmp_path), "agent", "Hermes")
    assert [g["path"] for g in got] == ["/agent/notes/b.md", "/agent/a.md"]


def test_dashboard_switches_only_everyday_things():
    states = [{"entity_id": "sensor.temp", "state": "20"}, {"entity_id": "switch.b", "state": "off", "attributes": {"friendly_name": "B"}},
              {"entity_id": "light.a", "state": "on", "attributes": {"friendly_name": "A"}},
              {"entity_id": "light.gone", "state": "unavailable"}, {"entity_id": "light.h", "state": "on", "attributes": {"hidden": True}}]
    assert [e["id"] for e in agentos.pick_entities(states)] == ["light.a", "switch.b"]


def test_an_app_installed_as_a_package_counts():
    pkgs = [{"package": "ffmpeg8", "dname": "FFmpeg 8"}, {"package": "homeassistant", "dname": "Home Assistant Core", "running": True,
                                                           "url": {"protocol": "http", "port": 8123, "path": "/"}}]
    assert agentos.package_for("homeassistant", pkgs)["package"] == "homeassistant"
    assert agentos.package_for("homeassistant", [{"package": "HomeAssistantCore", "dname": "Home Assistant Core"}])
    assert agentos.package_for("immich", pkgs) is None
    ring = [{"id": "homeassistant", "installed": False, "running": False, "port": 8123, "scheme": None, "path": None}]
    import cairnstone.spk as spk
    old = spk.installed_list
    spk.installed_list = lambda: pkgs
    try:
        agentos._from_packages(ring)
    finally:
        spk.installed_list = old
    assert ring[0]["installed"] and ring[0]["running"] and ring[0]["via"] == "package"
