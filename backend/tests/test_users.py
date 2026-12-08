import os
import time

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import users  # noqa: E402


def pol(**kw):
    return {**users.POLICY_DEFAULTS, **kw}


def test_policy_rules():
    assert users.policy_problems("short", "", pol())
    assert users.policy_problems("correct horse battery", "", pol()) == []
    strict = pol(min_length=10, mixed_case=True, digit=True, special=True, exclude_name=True)
    probs = users.policy_problems("alicealice", "alice", strict)
    assert any("upper" in p for p in probs) and any("number" in p for p in probs)
    assert any("special" in p for p in probs) and any("user name" in p for p in probs)
    assert users.policy_problems("Tr0ub4dor & co", "alice", strict) == []
    assert users.policy_problems("password123", "", pol()) == ["not one of the most common passwords"]
    assert users.policy_problems("password123", "", pol(exclude_common=False)) == []
    # never below 8, whatever is stored
    assert users.policy_problems("abcdefg", "", pol(min_length=4))


def test_check_password_raises(monkeypatch):
    monkeypatch.setattr(users, "policy", lambda: pol(digit=True))
    with pytest.raises(HTTPException) as e:
        users.check_password("no digits here", "bob")
    assert "a number" in e.value.detail
    users.check_password("has 1 digit", "bob")


def test_shadow_status_and_expiry():
    today = int(time.time() // 86400)
    assert users.disabled(["bob", "!$y$hash", str(today), "0", "99999", "7", "", ""])
    assert users.disabled(["bob", "$y$hash", str(today), "0", "99999", "7", "", "1"])
    assert not users.disabled(["bob", "$y$hash", str(today), "0", "99999", "7", "", ""])
    f = ["bob", "$y$hash", str(today - 100), "0", "99999", "7", "", ""]
    assert users.pw_expires(f, pol()) is None
    exp = users.pw_expires(f, pol(max_age_days=90))
    assert exp < time.time()
    assert users.pw_expires(f, pol(max_age_days=365)) > time.time()
    # 0 = "change at next sign-in" set by passwd -e: no date computed from it
    assert users.pw_expires(["bob", "x", "0", "", "", "", "", ""], pol(max_age_days=30)) is None


def test_put_policy_validates(monkeypatch):
    saved = {}
    monkeypatch.setattr(users, "policy", lambda: pol())
    from cairnstone import settings
    monkeypatch.setattr(settings, "update", lambda **kw: saved.update(kw))
    out = users.put_policy({"min_length": "12", "digit": 1, "max_age_days": 90}, None)
    assert out["min_length"] == 12 and out["digit"] is True and saved["password_policy"]["max_age_days"] == 90
    for bad in ({"min_length": 4}, {"max_age_days": -1}, {"nope": 1}, {"min_length": "x"}):
        with pytest.raises(HTTPException):
            users.put_policy(bad, None)


def test_groups_and_edit_dev():
    admin = {"user": "admin", "admin": True}
    users.create_group(users.GroupBody(name="family", members=["alice"]), None)
    g = {x["name"]: x for x in users.list_groups()}
    assert g["family"]["members"] == ["alice"] and not g["family"]["builtin"] and g["users"]["builtin"]
    with pytest.raises(HTTPException):
        users.create_group(users.GroupBody(name="family"), None)
    with pytest.raises(HTTPException):
        users.edit_group("family", users.GroupBody(members=["ghost"]), admin)
    with pytest.raises(HTTPException):
        users.edit_group("cairnstone-admin", users.GroupBody(members=["alice"]), admin)   # (removing yourself)
    with pytest.raises(HTTPException):
        users.delete_group("users", None)
    users.edit_user("alice", users.UserEdit(groups=["family"], admin=True, disabled=True), admin)
    a = next(u for u in users.list_users(None) if u["name"] == "alice")
    assert a["admin"] and a["disabled"] and "family" in a["groups"] and "users" in a["groups"]
    with pytest.raises(HTTPException):
        users.edit_user("admin", users.UserEdit(disabled=True), admin)
    with pytest.raises(HTTPException):
        users.edit_user("admin", users.UserEdit(admin=False), admin)
    with pytest.raises(HTTPException):
        users.edit_user("alice", users.UserEdit(groups=["nosuch"]), admin)
    users.edit_user("alice", users.UserEdit(groups=[], admin=False, disabled=False), admin)
    users.delete_group("family", None)
    assert "family" not in {x["name"] for x in users.list_groups()}
