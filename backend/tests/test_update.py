

def test_version_order_with_prereleases():
    from cairnstone.update import vkey
    order = ["0.52.0-alpha", "0.53.0", "1.0.0-beta.1", "1.0.0-beta.2", "1.0.0-beta.10", "1.0.0-rc.1", "1.0.0", "1.0.1"]
    assert sorted(order, key=vkey) == order


def test_changed_update_target_requires_new_confirmation(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from cairnstone import update

    monkeypatch.setattr(update, "DEV", False)
    monkeypatch.setattr(update, "channel", lambda action: {
        "selected": {"channel": "branch", "branch": "main"},
        "latest": {"commit": "b" * 40},
    })
    displayed = update.UpdateTarget(channel="branch", branch="main", ref="a" * 40)

    with pytest.raises(HTTPException) as exc:
        update.start(displayed)

    assert exc.value.status_code == 409


def test_non_admin_update_status_reuses_failed_check(monkeypatch):
    from cairnstone import update

    calls = []
    monkeypatch.setattr(update, "DEV", True)
    monkeypatch.setattr(update, "_STATUS_CACHE", {"until": 0, "data": None})
    monkeypatch.setattr(update, "_check_status", lambda force: calls.append(force) or {"error": "offline"})

    for _ in range(3):
        assert update.status(refresh=True, user={"admin": False})["error"] == "offline"

    assert calls == [False]
