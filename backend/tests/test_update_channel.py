"""Update channels: stable signed releases (default) or a development branch, updates found by commit."""
import importlib.machinery
import importlib.util
import json
import os

import pytest

HERE = os.path.dirname(__file__)
SWITCHER = os.path.join(HERE, "..", "..", "rootfs", "usr", "lib", "cairnstone", "channel")


@pytest.fixture
def ch(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("cyn_channel", SWITCHER)
    spec = importlib.util.spec_from_loader("cyn_channel", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    for k, v in {"PREF": "pref.json", "BUILD": "build.json", "RELEASE": "release", "CACHE": "cache.json"}.items():
        monkeypatch.setattr(m, k, str(tmp_path / v))
    monkeypatch.setattr(m, "latest_release", lambda: {"version": "1.6.0", "tag": "v1.6.0", "url": "x"})
    heads = {"main": "a" * 40, "spk-compatibility": "b" * 40}
    def head(b):
        if b not in heads:
            raise m.NoBranch(b)
        return {"commit": heads[b], "date": "2026-11-30T00:00:00Z", "message": "msg", "url": "u"}
    monkeypatch.setattr(m, "branch_head", head)
    monkeypatch.setattr(m, "branches", lambda force=False: [{"name": n, "commit": c} for n, c in heads.items()])
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    m.heads, m.tmp = heads, tmp_path
    return m


def _installed(m, release, **build):
    (m.tmp / "release").write_text(release + "\n")
    if build:
        (m.tmp / "build.json").write_text(json.dumps(build))


def test_stable_is_the_default(ch):
    _installed(ch, "1.6.0", channel="stable", commit="c" * 40, signed=True)
    c = ch.check()
    assert c["selected"] == {"channel": "stable", "branch": None}
    assert c["update_available"] is False and c["installed"]["signed"] is True


def test_branch_updates_are_found_by_commit_not_version(ch):
    _installed(ch, "1.6.0-dev.aaaaaaa", channel="branch", branch="main", commit="a" * 40, signed=False)
    ch.select("main")
    assert ch.check()["update_available"] is False                  # (same commit)
    ch.heads["main"] = "d" * 40                                       # (a new commit, same version number)
    c = ch.check()
    assert c["update_available"] is True and c["latest"]["commit"] == "d" * 40 and c["switch"] is False


def test_switching_branches_and_back_to_stable(ch):
    _installed(ch, "1.6.0", channel="stable", signed=True)
    ch.select("spk-compatibility")
    c = ch.check()
    assert c["selected"]["branch"] == "spk-compatibility" and c["switch"] and c["update_available"]
    _installed(ch, "1.6.0-dev.bbbbbbb", channel="branch", branch="spk-compatibility", commit="b" * 40, signed=False)
    assert ch.check()["update_available"] is False
    ch.select("stable")
    c = ch.check()
    assert c["switch"] and c["update_available"]                     # (back to the signed 1.6.0, though "older")


def test_select_only_existing_valid_branches(ch):
    for bad in ("../../etc", "nope", "-x", "a..b"):
        with pytest.raises(SystemExit):
            ch.select(bad)
    assert ch.selected()["channel"] == "stable"


def test_deleted_branch_is_reported(ch):
    _installed(ch, "1.6.0", channel="stable", signed=True)
    ch.select("main")
    del ch.heads["main"]
    assert "no longer exists" in ch.check()["error"]


def test_old_installs_without_build_record(ch):
    _installed(ch, "1.5.3")
    assert ch.installed()["channel"] == "stable"
    _installed(ch, "Cairnstone dev")
    assert ch.installed()["channel"] == "unknown"


def test_update_runs_installer_for_the_selected_channel_only(ch, monkeypatch):
    calls = []
    monkeypatch.setattr(os, "execve", lambda path, argv, env: calls.append(env))
    _installed(ch, "1.6.0", channel="stable", signed=True)
    ch.select("main")
    ch.update()
    env = calls[-1]
    assert env["CYN_BRANCH"] == "main" and env["CYN_COMMIT"] == "a" * 40 and "CYN_VERSION" not in env
    _installed(ch, "1.6.0-dev.aaaaaaa", channel="branch", branch="main", commit="a" * 40, signed=False)
    ch.select("stable")
    ch.update()
    env = calls[-1]
    assert env["CYN_VERSION"] == "v1.6.0" and env["CYN_ALLOW_DOWNGRADE"] == "1" and "CYN_BRANCH" not in env


def test_version_order_dev_builds_below_their_release():
    from cairnstone.update import vkey
    assert vkey("1.6.0-dev.6a2b93a") < vkey("1.6.0") < vkey("1.6.1-dev.0000000") < vkey("1.6.1")


def test_stale_build_record_is_ignored(ch):
    # an older branch's own updater installed the stable release without recording it
    _installed(ch, "1.6.0", channel="branch", branch="spk-compatibility", commit="b" * 40, signed=False, version="1.6.0-dev.bbbbbbb")
    i = ch.installed()
    assert i["channel"] == "stable" and i["branch"] is None and i["version"] == "1.6.0"


def test_automatic_updates_never_install_development_builds(monkeypatch):
    from cairnstone import update
    started, saved = [], {}
    monkeypatch.setattr(update, "auto_due", lambda: True)
    monkeypatch.setattr(update, "busy", lambda: "")
    monkeypatch.setattr(update, "auto_config", lambda: {"debian": False})
    monkeypatch.setattr(update, "_start_checked", lambda check, target: started.append(target))
    monkeypatch.setattr(update, "_save_auto_state", lambda **v: saved.update(v))
    monkeypatch.setattr(update, "current_version", lambda: "1.6.0")
    monkeypatch.setattr(update, "channel", lambda *a, **k: {
        "selected": {"channel": "branch", "branch": "main"}, "installed": {}, "update_available": True,
        "latest": {"commit": "d" * 40}})
    update.auto_run()
    assert not started and "paused" in saved["last_result"]
    monkeypatch.setattr(update, "channel", lambda *a, **k: {
        "selected": {"channel": "stable", "branch": None}, "installed": {}, "update_available": True,
        "latest": {"version": "1.7.0", "tag": "v1.7.0"}})
    update.auto_run()
    assert started == [update.UpdateTarget(channel="stable", ref="v1.7.0")]
    assert saved["pending"] == "1.7.0"


def test_pinned_update_passes_exact_commit_without_resolving_again(ch, monkeypatch):
    def unexpected_lookup():
        pytest.fail("pinned update must not resolve the branch again")

    calls = []
    monkeypatch.setattr(ch, "check", unexpected_lookup)
    monkeypatch.setattr(os, "execve", lambda path, argv, env: calls.append(env))
    ch.update_pinned("branch", "spk-compatibility", "a" * 40)

    assert calls[0]["CYN_BRANCH"] == "spk-compatibility"
    assert calls[0]["CYN_COMMIT"] == "a" * 40


def test_legacy_metadata_does_not_claim_signature_verification(ch):
    _installed(ch, "1.5.3")
    assert ch.installed()["signed"] is False


def test_other_pages_still_get_the_update_status(monkeypatch):
    # Security Advisor, Info Center and the digest call update.status() directly (no signed-in user)
    from cairnstone import advisor, update
    monkeypatch.setattr(update, "_STATUS_CACHE", {"until": 0, "data": None})
    monkeypatch.setattr(advisor, "_out", lambda *a, **k: "")          # (no real apt/system commands)
    assert "current" in update.status(refresh=False, user=None)
    assert any(c["id"] == "update" for c in advisor.system())
