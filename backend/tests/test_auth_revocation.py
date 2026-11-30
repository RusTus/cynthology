import time

import pytest
from fastapi import HTTPException

from cynthology import auth, pamauth, util


def test_inactive_account_session_is_revoked(monkeypatch):
    sessions = {"session": {"user": "alice", "exp": time.time() + 60}}
    monkeypatch.setattr(auth, "SESSIONS", sessions)
    monkeypatch.setattr(auth, "_save_sessions", lambda: None)
    monkeypatch.setattr(auth, "account_active", lambda user: False)

    with pytest.raises(HTTPException) as exc:
        auth.current_user(None, "Bearer session")

    assert exc.value.status_code == 401
    assert sessions == {}


def test_failed_pam_account_check_denies_sign_in(monkeypatch):
    def failed_lookup(user):
        raise OSError("account service unavailable")

    monkeypatch.setattr(util, "DEV", False)
    monkeypatch.setattr(auth, "_ACTIVE", {})
    monkeypatch.setattr("pwd.getpwnam", lambda name: object())
    monkeypatch.setattr(pamauth, "account_ok", failed_lookup)

    assert not auth.account_active("DOMAIN\\alice")


def test_end_sessions_removes_pending_second_factor(monkeypatch):
    pending = {"ticket": {"user": "alice"}, "other": {"user": "bob"}}
    monkeypatch.setattr(auth, "SESSIONS", {})
    monkeypatch.setattr(auth, "PENDING", pending)

    assert auth.end_sessions("Alice") == 0
    assert set(pending) == {"other"}


def test_saving_sessions_prunes_expired_entries(tmp_path, monkeypatch):
    sessions = {"old": {"exp": time.time() - 1}, "active": {"exp": time.time() + 60}}
    monkeypatch.setattr(auth, "SESSIONS", sessions)
    monkeypatch.setattr(auth, "SESSIONS_FILE", str(tmp_path / "sessions.json"))

    auth._save_sessions()

    assert set(sessions) == {"active"}
