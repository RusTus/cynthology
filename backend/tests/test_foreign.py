import os

os.environ["CYN_DEV"] = "1"

from cairnstone import storage  # noqa: E402


def a(level, devices=4):
    return {"level": level, "devices": devices}


def test_guess_raid_type():
    assert storage._guess_raid([a("5"), a("5")]) == "shr"
    assert storage._guess_raid([a("6"), a("6")]) == "shr2"
    assert storage._guess_raid([a("1", 1)]) == "basic"
    assert storage._guess_raid([a("1", 2)]) == "raid1"
    assert storage._guess_raid([a("10")]) == "raid10"


def test_tolerance():
    assert storage._tolerance(a("1", 3)) == 2
    assert storage._tolerance(a("5")) == 1 and storage._tolerance(a("6")) == 2 and storage._tolerance(a("0")) == 0


def test_vg_names():
    assert storage.VG_RE.match("vg_cyn12").group(1) == "12"
    assert not storage.VG_RE.match("vg1") and not storage.VG_RE.match("vg_cyn1x")


# ---------- a volume from a Synology ----------

def _syno_api(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from cairnstone import shares
    monkeypatch.setenv("CYN_MOCK_FOREIGN", "1")
    monkeypatch.setattr(storage, "POOLS_FILE", str(tmp_path / "pools.json"))
    monkeypatch.setattr(storage, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "OTHER_MNT", str(tmp_path / "foreign"))
    monkeypatch.setattr(shares, "STATE_DIR", str(tmp_path))
    saved = []
    monkeypatch.setattr(shares, "load", lambda: list(saved))
    monkeypatch.setattr(shares, "write_configs", lambda lst: saved.__init__(lst))
    root = tmp_path / "root/mock-synology"
    for d in ("Documents", "Photos", "@eaDir", "#recycle", "bad:name"):
        (root / d).mkdir(parents=True)
    app = FastAPI()
    app.include_router(storage.router)
    app.dependency_overrides[storage.require_admin] = lambda: {"user": "admin", "admin": True}
    return TestClient(app), saved


def test_synology_volume_look_then_take_over(tmp_path, monkeypatch):
    c, saved = _syno_api(tmp_path, monkeypatch)
    (v,) = c.get("/api/storage/other").json()
    assert v["kind"] == "synology" and v["importable"] and v["fs"] == "btrfs"
    look = c.post(f"/api/storage/other/{v['id']}/look").json()
    assert [f["name"] for f in look["folders"]] == ["Documents", "Photos", "bad:name"]
    assert [f["valid"] for f in look["folders"]] == [True, True, False]
    assert sorted(look["system"]) == ["#recycle", "@eaDir"]                 # (DSM's own: never shared)
    assert c.post(f"/api/storage/other/{v['id']}/import", json={"shares": ["Documents"], "confirm": "yes"}).status_code == 400
    # (in DEV the volume's folders are the mount's: make them there)
    for d in ("Documents", "Photos"):
        (tmp_path / "root/volume1" / d).mkdir(parents=True, exist_ok=True)
    r = c.post(f"/api/storage/other/{v['id']}/import", json={"shares": ["Documents"], "confirm": "take over"}).json()
    assert r["pool"]["origin"] == "synology" and r["pool"]["mount"] == "/volume1" and r["shares"] == ["Documents"]
    assert [s["name"] for s in saved] == ["Documents"]                      # (only what was ticked)
    assert c.get("/api/storage/other").json() == []                          # (taken over: not offered again)
    # growing / reshaping isn't offered for it
    pid = r["pool"]["id"]
    for path, body in ((f"/api/storage/pools/{pid}/add-disk", {"disk": "sdz"}), (f"/api/storage/pools/{pid}/expand", None),
                       (f"/api/storage/pools/{pid}/replace", {"old": "sda", "new": "sdz"})):
        resp = c.post(path, json=body) if body is not None else c.post(path)
        assert resp.status_code in (409, 422) and (resp.status_code == 422 or "Synology" in resp.json()["detail"]), (path, resp.text)


def test_dsm_system_partitions_are_recognised():
    part = lambda n: {"num": n, "disk": "sda", "part": f"sda{n}", "path": f"/dev/sda{n}"}  # noqa: E731
    assert storage._system_array({"level": "1", "parts": [part(1), {**part(1), "disk": "sdb"}]})
    assert storage._system_array({"level": "1", "parts": [part(2)]})
    assert not storage._system_array({"level": "5", "parts": [part(5)]})
    assert not storage._system_array({"level": "1", "parts": [part(5)]})


def test_settings_file_on_foreign_drives_is_ignored(tmp_path, monkeypatch):
    """A .cynthology-shares.json on drives from elsewhere could make a folder the "homes" share (with a link in it:
    root writes anywhere). Taken-over volumes ignore it; folders become plain, admins-only shares."""
    import json
    c, saved = _syno_api(tmp_path, monkeypatch)
    (v,) = c.get("/api/storage/other").json()
    vol = tmp_path / "root/volume1"
    (vol / "Users").mkdir(parents=True)
    (vol / "homes").mkdir()
    (vol / ".cynthology-shares.json").write_text(json.dumps([{"name": "Users", "homes": True, "write_users": ["@users"]}]))
    r = c.post(f"/api/storage/other/{v['id']}/import", json={"shares": ["Users", "homes"], "confirm": "TAKE OVER"}).json()
    assert r["shares"] == ["Users"]                                           # ("homes": a reserved name - never adopted)
    s = saved[0]
    assert not s.get("homes") and s["write_users"] == ["@cairnstone-admin"]
