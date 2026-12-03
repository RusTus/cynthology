import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import configbackup as cb, shares  # noqa: E402


@pytest.fixture
def auto(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "AUTO", str(tmp_path / "config-auto.json"))
    monkeypatch.setattr(cb, "UPLOAD", str(tmp_path / "upload.cyncfg"))
    monkeypatch.setattr(shares, "load", lambda: [])
    pools = [tmp_path / "volume1", tmp_path / "volume2"]
    for p in pools:
        p.mkdir()
    monkeypatch.setattr(cb, "_pool_mounts", lambda: [str(p) for p in pools])
    sent = []
    import cynthology.notify as notify
    monkeypatch.setattr(notify, "notify", lambda *a, **k: sent.append(a))
    return pools, sent


def test_off_by_default_and_needs_password(auto):
    pools, _ = auto
    assert cb.run_auto() == []
    assert not any((p / "@cynthology").exists() for p in pools)
    with pytest.raises(HTTPException):
        cb.put_auto(cb.AutoConf(enabled=True))
    with pytest.raises(HTTPException):
        cb.put_auto(cb.AutoConf(enabled=True, password="short"))
    with pytest.raises(HTTPException):
        cb.run_auto_now()


def test_writes_to_every_pool_and_can_be_opened(auto):
    pools, sent = auto
    r = cb.put_auto(cb.AutoConf(enabled=True, password="correct horse"))
    assert len(r["written"]) == 2
    for p in pools:
        files = os.listdir(p / "@cynthology" / "config")
        assert len(files) == 1 and files[0].endswith(".cyncfg")
        assert (os.stat(p / "@cynthology" / "config") .st_mode & 0o777) == 0o700
    path = r["written"][0]
    data = open(path, "rb").read()
    assert "manifest.json" in cb.open_backup(data, "correct horse")
    assert b"correct horse" not in data
    g = cb.get_auto()
    assert g["enabled"] and g["has_password"] and "password" not in g and len(g["copies"]) == 2 and not g["last_error"]
    assert not sent
    # the password stays when only switching on/off
    cb.put_auto(cb.AutoConf(enabled=False))
    assert cb.auto_conf()["password"] == "correct horse" and not cb.auto_conf()["enabled"]


def test_keeps_the_newest_fourteen(auto):
    pools, _ = auto
    cb.put_auto(cb.AutoConf(enabled=False, password="correct horse"))
    c = cb.auto_conf()
    c["enabled"] = True
    cb._write_secret(cb.AUTO, __import__("json").dumps(c).encode())
    day = 86400
    for i in range(20):
        w = cb.run_auto(now=1_700_000_000 + i * day, mounts=[str(pools[0])])
        os.utime(w[0], (1_700_000_000 + i * day,) * 2)
    names = sorted(os.listdir(pools[0] / "@cynthology" / "config"))
    assert len(names) == cb.AUTO_KEEP
    newest = cb.found_copies(mounts=[str(pools[0])])[0]
    assert newest["time"] == 1_700_000_000 + 19 * day


def test_failure_is_reported(auto, tmp_path):
    pools, sent = auto
    cb.put_auto(cb.AutoConf(enabled=False, password="correct horse"))
    c = cb.auto_conf()
    c["enabled"] = True
    cb._write_secret(cb.AUTO, __import__("json").dumps(c).encode())
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, not a pool")
    assert cb.run_auto(mounts=[str(blocker)]) == []
    assert cb.auto_conf()["last_error"] and sent and sent[0][1] == "Automatic configuration backup failed"
    sent.clear()
    assert cb.run_auto(mounts=[]) == [] and sent                 # (no pool at all is a failure too)


def test_restore_from_pool_checks_the_path(auto, monkeypatch):
    pools, _ = auto
    monkeypatch.setattr(cb, "DEV", False)
    for bad in ("/etc/shadow", "/volume1/@cynthology/config/../../etc/x.cyncfg", "/volume1/share/x.cyncfg",
                "/volume1/@cynthology/config/x.txt"):
        with pytest.raises(HTTPException):
            cb.restore_from_pool(cb.FromPool(path=bad))
    assert cb.AUTO_RE.match("/volume12/@cynthology/config/cynthology-fagin-2026-12-03.cyncfg")
