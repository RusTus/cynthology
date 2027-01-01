import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import apps  # noqa: E402


def test_catalog_is_complete():
    cat = apps.catalog()
    alts = json.load(open(os.path.join(apps.CATALOG_DIR, "alternatives.json")))
    for a in alts:
        for o in a["options"]:
            assert o["kind"] in ("spk", "container", "builtin")
            if o["kind"] == "container":
                assert o["app"] in cat, o
    for m in cat.values():
        assert "${DATA}" not in m["compose"]          # old format
        assert "/volume1" not in m["compose"]         # shares are resolved, never hard-coded
        assert apps.host_ports(m).isdisjoint({5000, 5001, 22, 139, 445}), m["id"]


def test_fill_placeholders():
    out = apps.fill("p=${SECRET} m=${SHARE:music} h=${F:hostname} tz=${TZ}", "s3cret", lambda n: f"/volume1/{n}", {"hostname": "panel.lan"})
    assert out.startswith("p=s3cret m=/volume1/music h=panel.lan tz=")
    assert "${" not in out


DATA_APP = {"id": "x", "name": "X", "port": 443, "holds_data": True, "compose": 'services:\n  x:\n    ports:\n      - "80:80"\n      - "443:443"\n      - "21:21"\n      - "61000-61099:61000-61099"\n      - "25:25"\n',
            "fields": [{"key": "hostname", "label": "Address", "pattern": "^[A-Za-z0-9.-]{1,253}$"},
                       {"key": "email", "label": "Email", "pattern": "^[^@\\s\"]+@[^@\\s\"]+$"}]}


def test_port_ranges_and_host_network():
    ports = apps.host_ports(DATA_APP)
    assert {80, 443, 21, 25, 61000, 61099} <= ports and 61050 in ports
    assert 8096 in apps.host_ports(apps.catalog()["jellyfin"])   # network_mode: host uses "port"


def test_install_questions_are_validated():
    m = DATA_APP
    with pytest.raises(HTTPException):
        apps.answers(m, {"hostname": "panel.example.com", "email": "not-an-email"})
    with pytest.raises(HTTPException):
        apps.answers(m, {"hostname": "bad host; rm -rf /", "email": "a@b.c"})
    assert apps.answers(m, {"hostname": "panel.example.com", "email": "me@example.com"}) == {"hostname": "panel.example.com", "email": "me@example.com"}


def test_apps_only_the_nas_talks_to_have_no_open_button():
    from cairnstone import apps
    v = {a["id"]: a for a in (apps._app_view(m, {}) for m in apps.catalog().values())}
    assert v["whisper"]["port"] is None and v["kokoro"]["port"] is None
    assert v["vaultwarden"]["port"] == 8222


def test_an_app_that_needs_another_app(monkeypatch):
    meta = apps.catalog()["hermes"]
    monkeypatch.setattr(apps, "_install_meta", lambda i: None)
    assert "Open WebUI" in apps.blocked(meta)
    monkeypatch.setattr(apps, "_install_meta", lambda i: {"notes": ""} if i == "openwebui" else None)
    monkeypatch.setattr(apps, "docker_version", lambda: "")
    assert apps.blocked(meta) is None
    assert apps.host_ports(meta) == set()            # (nothing on the LAN: Open WebUI reaches it on the AI network)


def test_an_app_joins_the_ai_network_only_when_it_is_there(monkeypatch):
    import yaml
    meta = apps.catalog()["n8n"]
    monkeypatch.setattr(apps, "_install_meta", lambda i: None)
    off = yaml.safe_load(apps.fill(meta["compose"], "s3cret", lambda n: f"/volume1/{n}"))
    assert "networks" not in off and "networks" not in off["services"]["n8n"]
    monkeypatch.setattr(apps, "_install_meta", lambda i: {"notes": ""} if i == "openwebui" else None)
    on = yaml.safe_load(apps.fill(meta["compose"], "s3cret", lambda n: f"/volume1/{n}"))
    assert on["services"]["n8n"]["networks"] == ["default", "ai"]
    assert on["networks"]["ai"] == {"external": True, "name": "app-openwebui_default"}
    assert "/volume1/automation:/files" in on["services"]["n8n"]["volumes"]
    assert apps.host_ports(meta) == {5678, 5679}


def test_the_coding_agent_is_fenced(monkeypatch):
    import yaml
    meta = apps.catalog()["openhands"]
    monkeypatch.setattr(apps, "_install_meta", lambda i: {} if i == "openwebui" else None)
    y = yaml.safe_load(apps.fill(meta["compose"], "s3cret", lambda n: f"/volume1/{n}", {"model": "qwen2.5-coder:14b"}))
    oh = y["services"]["openhands"]
    assert not any("docker.sock" in v for s in y["services"].values() for v in s.get("volumes", []))
    assert not any(s.get("privileged") for s in y["services"].values())
    assert oh["ports"] == ["127.0.0.1:8601:8000"] and "LOCAL_BACKEND_API_KEY=s3cret" in oh["environment"]
    assert "/volume1/projects:/projects" in oh["volumes"] and meta["share_uids"] == {"projects": 10001}
    assert not any("ALLOW_LAN_SESSION_KEY" in e for e in oh["environment"])


def test_an_ai_app_starts_the_local_ai_first(monkeypatch, tmp_path):
    (tmp_path / "compose.yaml").write_text("services: {}\n")
    monkeypatch.setattr(apps, "_app_dir", lambda i, create=False: str(tmp_path) if i == "openwebui" else "/nope")
    cmd = apps._start_cmd(apps.catalog()["perplexica"])
    assert cmd[0] == "sh" and "app-openwebui" in cmd[2] and cmd[3] == str(tmp_path) and cmd[-3:] == ["up", "-d", "--no-recreate"]
    assert apps._start_cmd(apps.catalog()["photoprism"])[0] == "docker"       # (not an AI app: unchanged)
    assert apps._start_cmd(apps.catalog()["openhands"])[4] == "env"            # (the HTTPS step still runs, after)


def test_an_install_still_downloading_shows_as_busy():
    meta = apps.catalog()["openhands"]
    jobs = [{"id": "aaaa1111", "title": "Install ComfyUI (AI image generator)"}, {"id": "bbbb2222", "title": f"Install {meta['name']}"}]
    assert apps._busy(meta, jobs) == {"job": "bbbb2222", "what": "installing"}
    assert apps._busy(meta, [{"id": "c", "title": f"Start {meta['name']}"}])["what"] == "starting"
    assert apps._busy(meta, jobs[:1]) is None
