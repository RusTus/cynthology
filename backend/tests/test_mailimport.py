"""Mail import from another IMAP server: folder mapping, names, flags."""
import os

os.environ["CYN_DEV"] = "1"

from cynthology import mailimport as mi  # noqa: E402


def test_parse_list_and_names():
    assert mi.parse_list(b'(\\HasNoChildren \\Sent) "/" "Sent Items"') == (["\\hasnochildren", "\\sent"], "/", "Sent Items")
    assert mi.parse_list(b'(\\HasNoChildren) "." INBOX.Archiv') == (["\\hasnochildren"], ".", "INBOX.Archiv")
    assert mi.parse_list(b'(\\Noselect) NIL ""')[1] is None
    assert mi.parse_list(b'() "/" "Entw&APw-rfe"')[2] == "Entwürfe"
    assert mi.imap_quote("Entwürfe") == '"Entw&APw-rfe"' and mi.imap_quote('a"b&') == '"a\\"b&-"'
    assert mi.imap_utf7_decode(mi.imap_quote("日本 & ü")[1:-1]) == "日本 & ü"


def test_target_folders():
    t = mi.target_folder
    assert t([], "/", "INBOX") == "INBOX" and t(["\\sent"], "/", "Gesendet") == "Sent"
    assert t(["\\all"], "/", "[Gmail]/All Mail") is None and t(["\\important"], "/", "[Gmail]/Important") is None
    assert t(["\\noselect"], "/", "[Gmail]") is None
    assert t([], "/", "[Gmail]/Sent Mail") == "Sent" and t([], ".", "INBOX.Deleted Items") == "Trash"
    assert t([], ".", "INBOX.Projects.2026") == "Projects/2026"
    assert t([], "/", "Reports/v1.2") == "Reports/v1-2"                       # (Dovecot here doesn't take '.')
    assert t([], "/", "Junk E-mail") == "Junk" and t([], "/", "Customers") == "Customers"


def test_fetch_meta_and_flags():
    uid, flags, when = mi.parse_fetch_meta(b'7 (UID 42 FLAGS (\\Seen \\Flagged) INTERNALDATE "17-Jul-2025 02:44:25 -0700" RFC822.SIZE 9 BODY[] {9}')
    assert uid == 42 and flags == ["\\Seen", "\\Flagged"] and when and when > 1.7e9
    assert mi.maildir_flags(flags + ["\\Answered", "$Forwarded"]) == "FRS"


def test_store_writes_maildir(tmp_path, monkeypatch):
    imp = mi.Importer.__new__(mi.Importer)
    imp.uid, imp.gid, imp.host, imp.seq = os.getuid(), os.getgid(), "nas", 0
    for sub in ("cur", "new", "tmp"):
        (tmp_path / sub).mkdir()
    imp.store(str(tmp_path), b"Subject: hi\r\n\r\nbody\r\n", ["\\Seen"], 1700000000.0)
    f = list((tmp_path / "cur").iterdir())
    assert len(f) == 1 and f[0].name.endswith(":2,S") and ",S=21:" in f[0].name
    assert int(f[0].stat().st_mtime) == 1700000000 and not list((tmp_path / "tmp").iterdir())
