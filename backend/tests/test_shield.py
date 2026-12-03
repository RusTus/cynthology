import json
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import shares, shield, snapshots  # noqa: E402

RAND = os.urandom(8192)
PDF = b"%PDF-1.7\n" + b"1 0 obj << /Type /Catalog >> endobj\n" * 100
JPG = b"\xff\xd8\xff\xe0" + os.urandom(4000)          # (compressed: random-looking, but with its header)


def test_classify():
    assert shield.classify("a.pdf", RAND, PDF, set()) == "rewritten"
    assert shield.classify("p.jpg", RAND, JPG, set()) == "rewritten"
    assert shield.classify("p.jpg", JPG, JPG, set()) is None                    # (edited photo: still a photo)
    assert shield.classify("notes.txt", b"hello " * 300, b"hi " * 300, set()) is None
    assert shield.classify("v.mkv", RAND, os.urandom(8192), set()) is None      # (unknown before: can't tell)
    assert shield.classify("new.bin", RAND, None, set()) is None                # (new files don't count)
    assert shield.classify("p.jpg.locked", RAND, None, {"p.jpg"}) == "renamed"
    assert shield.classify("p.jpg.id-9F2A.[x@mail].crypt", RAND, None, {"p.jpg"}) == "renamed"
    assert shield.classify("README_TO_DECRYPT.txt", b"pay", None, set()) == "note"
    assert shield.classify("tiny", os.urandom(100), b"text", set()) is None      # (too small to tell)
    assert shield.verdict({"rewritten": 24}, 25) is False and shield.verdict({"rewritten": 20, "renamed": 5}, 25)
    assert shield.verdict({"renamed": 5, "note": 1}, 25)


def test_parse_find_new():
    out = ("inode 257 file offset 0 len 4096 disk start 0 offset 0 gen 10 flags INLINE Docs/a b.docx\n"
           "inode 258 file offset 0 len 131072 disk start 1234 offset 0 gen 11 flags NONE Docs/c.pdf\n"
           "inode 258 file offset 131072 len 4096 disk start 99 offset 0 gen 11 flags NONE Docs/c.pdf\n"
           "transid marker was 12\n")
    assert shield.parse_find_new(out) == (["Docs/a b.docx", "Docs/c.pdf"], 12)


STATUS = {
    "sessions": {"1": {"server_id": {"pid": "4001"}, "username": "bob", "remote_machine": "192.168.1.20", "hostname": "ipv4:192.168.1.20:5000"},
                 "2": {"server_id": {"pid": "4002"}, "username": "ann", "remote_machine": "192.168.1.30", "hostname": "ipv4:192.168.1.30:5001"}},
    "tcons": {"a": {"service": "docs", "server_id": {"pid": "4001"}}, "b": {"service": "docs", "server_id": {"pid": "4002"}}},
    "open_files": {
        "/v/docs/x.pdf": {"service_path": "/v/docs", "filename": "x.pdf",
                          "opens": {"4001/1": {"server_id": {"pid": "4001"}, "access_mask": {"WRITE_DATA": True, "text": "RW"}}}},
        "/v/docs/y.pdf": {"service_path": "/v/docs", "filename": "y.pdf",
                          "opens": {"4002/2": {"server_id": {"pid": "4002"}, "access_mask": {"WRITE_DATA": False, "text": "R"}}}}}}


def test_smb_writers():
    w = shield.smb_writers(STATUS, "/v/docs", ["x.pdf"])
    assert [(x["ip"], x["user"]) for x in w] == [("192.168.1.20", "bob")]
    # nothing open for writing: everyone connected to the folder
    st = {**STATUS, "open_files": {}}
    assert {x["user"] for x in shield.smb_writers(st, "/v/docs", ["x.pdf"])} == {"bob", "ann"}
    assert shield.smb_writers(STATUS, "/v/other", ["x.pdf"]) == []


@pytest.fixture
def env(tmp_path, monkeypatch):
    st = tmp_path / "state"
    st.mkdir()
    for k, v in {"CFG": "shield.json", "STATE": "shield-state.json", "INCIDENTS": "shield-incidents.json"}.items():
        monkeypatch.setattr(shield, k, str(st / v))
    monkeypatch.setattr(snapshots, "LOCKS", str(st / "locks.json"))
    docs = tmp_path / "docs"
    docs.mkdir()
    share = {"name": "docs", "path": str(docs), "smb": True, "nfs": False, "read_users": [], "write_users": ["@users"]}
    monkeypatch.setattr(shares, "load", lambda: [share])
    monkeypatch.setattr(shield, "_rewrite_smb", lambda: None)
    alerts = []
    monkeypatch.setattr(shield, "_alert", lambda t, d: alerts.append((t, d)))
    for i in range(30):
        (docs / f"report{i}.pdf").write_bytes(PDF)
    (docs / "photo.jpg").write_bytes(JPG)
    json.dump({**shield.DEFAULTS, "enabled": True}, open(shield.CFG, "w"))
    return docs, share, alerts


def _touch(p, t):
    os.utime(p, (t, t))


def test_attack_detected_snapshot_locked_folder_frozen_and_restored(env):
    docs, share, alerts = env
    t0 = 1_800_000_000
    for p in docs.iterdir():
        _touch(p, t0 - 100)
    assert shield.check(now=t0) == []                     # first look: the clean snapshot
    base = shield.shield_snaps("docs")
    assert len(base) == 1 and snapshots.list_snaps(share) == [] and snapshots.list_snaps(share, shield=True) == base
    # an ordinary edit isn't an attack
    (docs / "notes.txt").write_text("shopping list")
    _touch(docs / "notes.txt", t0 + 10)
    assert shield.check(now=t0 + 60) == []
    # the attack: every pdf scrambled, the photo renamed, a note left behind
    for i in range(30):
        (docs / f"report{i}.pdf").write_bytes(os.urandom(9000))
        _touch(docs / f"report{i}.pdf", t0 + 70)
    os.rename(docs / "photo.jpg", docs / "photo.jpg.locked")
    (docs / "photo.jpg.locked").write_bytes(os.urandom(5000))
    (docs / "HOW_TO_DECRYPT.txt").write_text("send bitcoin")
    for n in ("photo.jpg.locked", "HOW_TO_DECRYPT.txt"):
        _touch(docs / n, t0 + 70)
    out = shield.check(now=t0 + 120)
    assert len(out) == 1
    inc = out[0]
    assert inc["counts"]["rewritten"] == 30 and inc["counts"]["renamed"] == 1 and inc["counts"]["note"] == 1
    assert inc["snapshot"] == base[0] and snapshots.lock_until(share, base[0])
    assert inc["read_only"] and alerts and "docs" in alerts[0][0]
    lines, ro, users = shield.smb_lines("docs", [])
    assert ro and not lines and not users
    assert "write list =\n" in shares.smb_block(share) + "\n"
    # while the incident is open: no new "clean" snapshots
    assert shield.check(now=t0 + 2000) == [] and shield.shield_snaps("docs") == base
    # put the folder back
    shield.restore(inc["id"])
    assert (docs / "report3.pdf").read_bytes() == PDF and (docs / "photo.jpg").read_bytes() == JPG
    assert not (docs / "HOW_TO_DECRYPT.txt").exists()
    shield.release(inc["id"])
    assert shield.blocked() == {"ips": [], "users": [], "read_only": []}


def test_writer_cut_off(env, monkeypatch):
    docs, share, alerts = env
    monkeypatch.setattr(shield, "_smbstatus", lambda: {
        "sessions": {"1": {"server_id": {"pid": "4001"}, "username": "bob", "remote_machine": "192.168.1.20"}},
        "open_files": {}, "tcons": {"a": {"service": "docs", "server_id": {"pid": "4001"}}}})
    inc = shield.act(share, None, {"rewritten": 40}, [], ["report1.pdf"], shield.load())
    assert inc["blocked_ips"] == ["192.168.1.20"] and inc["blocked_users"] == ["bob"] and not inc["read_only"]
    block = shares.smb_block(share)
    assert "hosts deny = 192.168.1.20" in block and 'invalid users = bob' in block
    lines, _, _ = shield.smb_lines("docs", ["192.168.1.0/24"])
    assert lines == ["   hosts allow = 192.168.1.0/24 EXCEPT 192.168.1.20"]
    # a trusted address is never cut off
    json.dump({**shield.load(), "trusted": ["192.168.1.20"]}, open(shield.CFG, "w"))
    inc2 = shield.act(share, None, {"rewritten": 40}, [], ["report1.pdf"], shield.load())
    assert inc2["blocked_ips"] == [] and inc2["read_only"]
    shield.dismiss(inc["id"])
    shield.dismiss(inc2["id"])
    assert shield.blocked()["ips"] == []


def test_off_does_nothing(env):
    json.dump({**shield.DEFAULTS, "enabled": False}, open(shield.CFG, "w"))
    assert shield.check(now=1) == [] and shield.shield_snaps("docs") == []


def test_one_folder_failing_doesnt_stop_the_rest(env, tmp_path, monkeypatch):
    """A folder that can't be snapshotted is left out; one that errors doesn't stop the others or lose the state
    (else every snapshot taken that minute would be forgotten as the shield's own, every minute)."""
    docs, share, alerts = env
    plain = {**share, "name": "plain", "path": str(tmp_path / "plain")}
    broken = {**share, "name": "broken", "path": str(tmp_path / "broken")}
    os.mkdir(plain["path"])
    os.mkdir(broken["path"])
    monkeypatch.setattr(shares, "load", lambda: [broken, plain, share])
    real = snapshots.supported
    monkeypatch.setattr(snapshots, "supported", lambda s: s["name"] != "plain" and real(s))
    assert [s["name"] for s in shield.watched_shares()] == ["broken", "docs"]
    real_take = shield._take
    monkeypatch.setattr(shield, "_take", lambda s, st: (_ for _ in ()).throw(RuntimeError("no")) if s["name"] == "broken" else real_take(s, st))
    assert shield.check(now=1_800_000_000) == []
    st = json.load(open(shield.STATE))
    assert st["snaps"]["docs"] and "seen" in st["shares"]["docs"]


def test_slow_attack_adds_up(env):
    """6 files a minute never reaches the per-minute threshold (25), but it adds up: caught in the 5th minute.
    And no new "clean" snapshot is taken while it goes on (it would hold scrambled files)."""
    docs, share, alerts = env
    cfg = json.load(open(shield.CFG))
    cfg["snap_minutes"] = 0                          # (would take a new baseline every look if allowed)
    json.dump(cfg, open(shield.CFG, "w"))
    t0 = 1_800_000_000
    for p in docs.iterdir():
        _touch(p, t0 - 100)
    assert shield.check(now=t0) == []
    base = shield.shield_snaps("docs")
    out = []
    for m in range(1, 6):
        for i in range((m - 1) * 6, m * 6):
            (docs / f"report{i}.pdf").write_bytes(os.urandom(9000))
            _touch(docs / f"report{i}.pdf", t0 + m * 60 - 5)
        out = shield.check(now=t0 + m * 60)
        if out:
            break
        assert shield.shield_snaps("docs") == base, f"new baseline taken in minute {m}"
    assert out and m == 5 and out[0]["counts"]["rewritten"] >= 25 and out[0]["snapshot"] == base[-1]


def test_open_incidents_never_trimmed(env):
    many = [{"id": str(i), "status": "resolved", "share": "docs"} for i in range(300)]
    many.insert(5, {"id": "open1", "status": "open", "share": "docs", "blocked_ips": ["10.0.0.9"]})
    shield._save_incidents(many)
    kept = shield.incidents()
    assert any(i["id"] == "open1" for i in kept) and len(kept) == 201
    assert shield.blocked()["ips"] == ["10.0.0.9"]
