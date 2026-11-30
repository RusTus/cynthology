"""conf/privilege: SynoCommunity's shared group must be accepted; other existing groups not."""
import grp
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from cynthology import spk


def _stage(tmp_path, priv):
    os.makedirs(tmp_path / "conf")
    (tmp_path / "conf" / "privilege").write_text(json.dumps(priv))
    return str(tmp_path)


@pytest.mark.parametrize("group,ok", [("synocommunity", True), ("sc-download", True), ("mysql", False), ("users", False)])
def test_existing_groups(tmp_path, monkeypatch, group, ok):
    gids = {"synocommunity": 987, "sc-download": 950, "mysql": 120, "users": 100}
    monkeypatch.setattr(grp, "getgrnam", lambda n: SimpleNamespace(gr_gid=gids[n]) if n in gids else (_ for _ in ()).throw(KeyError(n)))
    d = _stage(tmp_path, {"username": "sc-foo", "groupname": group})
    if ok:
        assert spk._privilege(d, "foo")[1] == group
    else:
        with pytest.raises(HTTPException):
            spk._privilege(d, "foo")


def test_default_account_for_uppercase_package(tmp_path, monkeypatch):
    def missing(name):
        raise KeyError(name)
    monkeypatch.setattr(grp, "getgrnam", missing)
    monkeypatch.setattr("pwd.getpwnam", missing)
    assert spk._privilege(str(tmp_path), "Git")[:2] == ("sc-git", "sc-git")


def test_generated_account_keeps_case_sensitive_home(tmp_path, monkeypatch):
    pw = SimpleNamespace(pw_uid=950, pw_gid=951, pw_dir=spk._pkg_path("Git", "home"))
    monkeypatch.setattr("pwd.getpwnam", lambda name: pw)
    monkeypatch.setattr(grp, "getgrnam", lambda name: SimpleNamespace(gr_gid=951))

    assert spk._privilege(str(tmp_path), "Git")[:2] == ("sc-git", "sc-git")
    with pytest.raises(HTTPException, match="existing account"):
        spk._privilege(str(tmp_path), "git")


def test_generated_group_cannot_claim_existing_group(tmp_path, monkeypatch):
    def missing(name):
        raise KeyError(name)

    monkeypatch.setattr("pwd.getpwnam", missing)
    monkeypatch.setattr(grp, "getgrnam", lambda name: SimpleNamespace(gr_gid=951))

    with pytest.raises(HTTPException, match="default group"):
        spk._privilege(str(tmp_path), "Git")


def test_explicit_account_still_requires_lowercase(tmp_path):
    d = _stage(tmp_path, {"username": "sc-Git"})
    with pytest.raises(HTTPException, match="not allowed"):
        spk._privilege(d, "Git")
