"""Universal Search: index, safe queries, contents, permissions."""
import os
import zipfile

import pytest

from cairnstone import search


def test_fts_query_is_safe():
    assert search.fts_query('tax 2024') == '"tax"* AND "2024"*'
    assert search.fts_query('"annual report" draft') == '"annual report" AND "draft"*'
    assert search.fts_query('a" OR body:x NEAR(') == '"a"* AND "OR"* AND "body"* AND "x"* AND "NEAR"*'
    assert search.fts_query('***') == ""


def test_name_tokens():
    assert "Tax Return 2024" in search._tokens("Tax_Return2024.pdf")


def test_index_and_search(tmp_path, monkeypatch):
    share = tmp_path / "docs"
    (share / "sub").mkdir(parents=True)
    (share / "sub" / "notes.txt").write_text("The quarterly budget is attached")
    (share / ".hidden").write_text("budget")
    with zipfile.ZipFile(share / "plan.docx", "w") as z:
        z.writestr("word/document.xml", "<w:t>Holiday</w:t><w:t>itinerary for Lisbon</w:t>")
    monkeypatch.setattr(search, "DB", str(tmp_path / "s.db"))
    monkeypatch.setattr(search, "CFG", str(tmp_path / "s.json"))
    monkeypatch.setattr(search, "indexed_shares", lambda: [{"name": "docs", "path": str(share)}])
    monkeypatch.setattr(search.shares_mod, "load", lambda: [{"name": "docs", "path": str(share)}, {"name": "hr", "path": "/x"}])
    r = search.update_index()
    assert r["total"] == 3                                      # (sub, notes.txt, plan.docx - not .hidden)
    user = {"user": "anna", "admin": False}
    monkeypatch.setattr(search.files, "access", lambda u, s: "rw" if s["name"] == "docs" else None)
    hits = search.search("budget", user=user)["results"]
    assert [h["name"] for h in hits] == ["notes.txt"] and "[[budget]]" in hits[0]["snippet"]
    assert search.search("lisbon", user=user)["results"][0]["name"] == "plan.docx"
    assert search.search("note", user=user)["results"][0]["path"] == "docs/sub/notes.txt"     # (prefix)
    assert search.search("lisbon", type="spreadsheet", user=user)["results"] == []
    # gone files leave the index
    os.remove(share / "sub" / "notes.txt")
    assert search.update_index()["removed"] == 1
    assert search.search("budget", user=user)["results"] == []


def test_indexer_never_follows_links(tmp_path, monkeypatch):
    share, outside = tmp_path / "pub", tmp_path / "etc"
    share.mkdir()
    outside.mkdir()
    (outside / "shadow.txt").write_text("root password hash topsecret")
    os.symlink(outside, share / "link")                    # (a user's link to a system folder)
    os.symlink(outside / "shadow.txt", share / "file-link.txt")
    monkeypatch.setattr(search, "DB", str(tmp_path / "s.db"))
    monkeypatch.setattr(search, "CFG", str(tmp_path / "s.json"))
    monkeypatch.setattr(search, "indexed_shares", lambda: [{"name": "pub", "path": str(share)}])
    monkeypatch.setattr(search.shares_mod, "load", lambda: [{"name": "pub", "path": str(share)}])
    monkeypatch.setattr(search.files, "access", lambda u, s: "rw")
    search.update_index()
    assert search.search("topsecret", user={"user": "x", "admin": False})["results"] == []
