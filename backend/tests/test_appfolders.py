import re
from cairnstone import apps

COMPOSE = """services:
  jellyfin:
    image: jellyfin/jellyfin:latest
    volumes:
      - ./config:/config
      - ./cache:/cache
      - /volume1/video:/media/video:ro
      - /volume1/music:/media/music:ro
"""


def test_media_folders_added_and_removed():
    t = apps.set_media_folders(COMPOSE, ["/volume1/MOVIES", "/volume2/TV Shows"])
    assert "      - /volume1/MOVIES:/volume1/MOVIES:ro\n      - /volume2/TV Shows:/volume2/TV Shows:ro\n" in t
    assert apps.media_folders(t) == ["/volume1/MOVIES", "/volume2/TV Shows"]
    assert "/volume1/video:/media/video:ro" in t                  # (the app's own folders stay)
    t2 = apps.set_media_folders(t, ["/volume2/TV Shows"])
    assert apps.media_folders(t2) == ["/volume2/TV Shows"] and "MOVIES" not in t2
    assert apps.set_media_folders(t2, []) .strip() == COMPOSE.strip()
    for bad in ("/volume1/../etc", "/volume1/x\n      - /:/host", "relative"):
        try:
            apps.set_media_folders(COMPOSE, [bad])
            raise AssertionError(bad)
        except ValueError:
            pass


def test_media_folders_in_catalog():
    cat = apps.catalog()
    assert cat["jellyfin"].get("media_folders") and cat["plex"].get("media_folders")


def test_new_shared_folder_reaches_apps_set_to_all(tmp_path, monkeypatch):
    import json
    d = tmp_path / "app-jellyfin"
    d.mkdir()
    (d / "compose.yaml").write_text(COMPOSE)
    (d / apps.META).write_text(json.dumps({"id": "jellyfin"}))          # (installed before the choice existed)
    monkeypatch.setattr(apps, "DEV", False)
    monkeypatch.setattr(apps, "_app_dir", lambda i, create=False: str(d) if i == "jellyfin" else str(tmp_path / "none"))
    monkeypatch.setattr(apps, "_install_meta", lambda i: json.load(open(d / apps.META)) if i == "jellyfin" else None)
    monkeypatch.setattr(apps, "_share_list", lambda: [{"name": "MOVIES", "path": "/volume1/MOVIES"}, {"name": "TV", "path": "/volume1/TV"}])
    jobs = []
    monkeypatch.setattr(apps.ct, "start_job", lambda *a, **k: jobs.append(a) or "j1")
    apps.refresh_media_apps()
    assert apps.media_folders((d / "compose.yaml").read_text()) == ["/volume1/MOVIES", "/volume1/TV"] and len(jobs) == 1
    apps.refresh_media_apps()
    assert len(jobs) == 1                                               # (nothing changed: no restart)
    (d / apps.META).write_text(json.dumps({"id": "jellyfin", "media_all": False}))
    monkeypatch.setattr(apps, "_share_list", lambda: [{"name": "MOVIES", "path": "/volume1/MOVIES"}])
    apps.refresh_media_apps()
    assert "/volume1/TV" in (d / "compose.yaml").read_text() and len(jobs) == 1   # (chosen by hand: left alone)


def test_media_packages_may_read_shared_folders(tmp_path, monkeypatch):
    import subprocess
    from cairnstone import shares, spk
    for n in ("MOVIES", "docker", "home", "TV"):
        (tmp_path / n).mkdir()
    monkeypatch.setattr(shares, "load", lambda: [{"name": "MOVIES", "path": str(tmp_path / "MOVIES")},
                                                 {"name": "docker", "path": str(tmp_path / "docker")},
                                                 {"name": "homes", "homes": True, "path": str(tmp_path / "home")},
                                                 {"name": "TV", "path": str(tmp_path / "TV")}])
    has = {str(tmp_path / "TV")}                                           # (TV already has the entry)
    monkeypatch.setattr(spk.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(
        cmd, 0, stdout="user:sc-jellyfin:r-x\n" if cmd[-1] in has else "user::rwx\n"))
    calls = []
    monkeypatch.setattr(shares, "setfacl_tree", lambda args, path: calls.append((args, path)))
    monkeypatch.setattr(spk, "MEDIA_CFG", str(tmp_path / "media.json"))
    assert spk.media_share_access(["sc-jellyfin"]) == ["sc-jellyfin:MOVIES:r"]
    assert calls == [(["-m", "u:sc-jellyfin:rX,d:u:sc-jellyfin:rX"], str(tmp_path / "MOVIES"))]
    # chosen by hand: MOVIES read & write, TV taken away, nothing else
    (tmp_path / "media.json").write_text('{"sc-jellyfin": {"all": false, "shares": {"MOVIES": "rw"}}}')
    calls.clear()
    assert spk.media_share_access(["sc-jellyfin"]) == ["sc-jellyfin:MOVIES:rw", "sc-jellyfin:TV:-"]
    assert calls == [(["-m", "u:sc-jellyfin:rwX,d:u:sc-jellyfin:rwX"], str(tmp_path / "MOVIES")),
                     (["-x", "u:sc-jellyfin,d:u:sc-jellyfin"], str(tmp_path / "TV"))]


def test_install_questions_pick_for_the_graphics_card(monkeypatch):
    from cairnstone import apps, hardware
    cat = apps.catalog()
    for app_id, key in (("comfyui", "variant"), ("comfyui", "model"), ("kokoro", "variant"), ("whisper", "variant")):
        f = next(f for f in cat[app_id]["fields"] if f["key"] == key)
        alts = re.match(r"^\^\((.*)\)\$$", f["pattern"]).group(1).replace("\\", "").split("|")
        assert set(f["gpu"].values()) <= set(alts) and set(f["options"]) == set(alts), (app_id, key)
    monkeypatch.setattr(hardware, "nvidia_state", lambda: None)
    assert apps.graphics_card()["kind"] == "none"
    monkeypatch.setattr(hardware, "nvidia_state", lambda: {"plan": "nvidia-open", "cards": ["GeForce RTX 3060"]})
    monkeypatch.setattr(hardware, "nvidia_compute", lambda: "GeForce RTX 3060")
    assert apps.graphics_card() == {"kind": "new", "card": "GeForce RTX 3060", "ready": True}


def test_install_first_clears_leftover_containers_of_the_app():
    from cairnstone import apps
    cmd = apps._fresh({"id": "comfyui"}, ["docker", "compose", "-p", "app-comfyui", "up", "-d"])
    assert cmd[:2] == ["sh", "-c"] and "name=^/app-comfyui-" in cmd[2] and "docker rm -f" in cmd[2]
    assert cmd[3:] == ["sh", "docker", "compose", "-p", "app-comfyui", "up", "-d"]


def test_device_lines_are_not_media_folders():
    text = ("services:\n  jellyfin:\n    devices:\n      - /dev/dri:/dev/dri\n    volumes:\n"
            "      - ./config:/config\n      - /volume1/video:/media/video:ro\n")
    assert apps.media_folders(text) == []
    t = apps.set_media_folders(text, ["/volume1/Movies"])
    assert "- /dev/dri:/dev/dri" in t
    assert t.index("/volume1/Movies:/volume1/Movies:ro") > t.index("/volume1/video")
    assert apps.media_folders(t) == ["/volume1/Movies"]


def test_gpu_compose_skips_nvidia_without_driver(monkeypatch):
    from cairnstone import hardware
    monkeypatch.setattr(hardware, "video_accel", lambda: {"kind": None, "name": "", "dri": ["/dev/dri/renderD128"],
                                                          "nvidia_runtime": False, "jellyfin_setting": ""})
    assert hardware.gpu_compose("    ") == ""
