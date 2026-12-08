"""File Station's email viewer: headers, HTML with pictures sent inside it, attachments; nothing active gets through."""
import os
from email.message import EmailMessage

os.environ["CYN_DEV"] = "1"

from cairnstone import files, preview  # noqa: E402


def _msg(tmp_path):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Date"] = "Parts for the saw", "Sales <sales@example.com>", "Shop <shop@example.org>", "Thu, 15 Jun 2023 10:09:00 +0000"
    m.set_content("plain version")
    m.add_alternative('<meta http-equiv="refresh" content="0;url=https://tracker.example.net/"><p>Hello <img src="cid:logo1"></p>'
                      '<img src="https://tracker.example.net/pixel.gif">', subtype="html")
    m.get_payload()[1].add_related(b"\x89PNG fake", maintype="image", subtype="png", cid="<logo1>")
    m.add_attachment(b"%PDF-1.4 quote", maintype="application", subtype="pdf", filename="quote.pdf")
    fwd = EmailMessage()
    fwd["Subject"] = "inner"
    fwd.set_content("forwarded text")
    m.add_attachment(fwd)
    p = tmp_path / "a.eml"
    p.write_bytes(bytes(m))
    return p


def test_message_is_shown_safely(tmp_path, monkeypatch):
    p = _msg(tmp_path)
    monkeypatch.setattr(files, "resolve", lambda user, path: ({"path": str(tmp_path), "name": "t"}, str(p)))
    r = preview.eml("/t/a.eml", user={"name": "u"})
    assert r["subject"] == "Parts for the saw" and "sales@example.com" in r["from"] and r["text"].strip() == "plain version"
    assert "data:image/png;base64," in r["html"] and "cid:logo1" not in r["html"]          # (the picture sent inside it)
    assert "<meta" not in r["html"].lower() and "refresh" not in r["html"]                  # (no refresh to a web page)
    assert "https://tracker.example.net/pixel.gif" in r["html"]                             # (left for the page's CSP to block)
    names = {a["name"]: a for a in r["attachments"]}
    assert abs(names["quote.pdf"]["size"] - len(b"%PDF-1.4 quote")) <= 4 and not names["quote.pdf"]["inline"]
    q = preview.eml_part("/t/a.eml", names["quote.pdf"]["index"], user={"name": "u"})
    assert q.body == b"%PDF-1.4 quote" and q.media_type == "application/octet-stream"
    assert "attachment" in q.headers["content-disposition"] and "sandbox" in q.headers["content-security-policy"]
    fwd = next(a for a in r["attachments"] if a["type"] == "message/rfc822")
    body = preview.eml_part("/t/a.eml", fwd["index"], user={"name": "u"}).body
    assert b"forwarded text" in body and body.startswith(b"Subject: inner") and fwd["name"] == "inner.eml"   # (the message itself)


def test_sanitizer_drops_everything_active():
    from cairnstone import emlworker
    evil = ('<me<meta>ta http-equiv=refresh content="0;url=https://evil/t"><ba<base>se href=https://evil/>'
            '<link rel="dns-prefetch" href="//rcpt.track.evil"><script>alert(1)</script>'
            '<a href="https://evil.example/" rel="opener" style="position:fixed">View invoice</a>'
            '<a href="javascript:alert(1)">x</a><img src="x" onerror="alert(1)"><form action="https://evil"><input></form>'
            '<iframe src="https://evil"></iframe><svg><script>alert(2)</script></svg><style>@import url(https://evil/c.css);</style>'
            '<p style="background:url(https://evil/p.gif)">hi</p>')
    out = emlworker.sanitize(evil, lambda ref: None)
    low = out.lower()
    for bad in ("<meta", "<base", "<link", "<script", "onerror", "javascript:", "<form", "<iframe", "<svg", "@import", 'rel="opener"'):
        assert bad not in low, (bad, out)
    assert '<a href="https://evil.example/"' in out and 'rel="noopener noreferrer"' in out and 'target="_blank"' in out
    assert "&lt;" not in out.split("View invoice")[0][-5:]                     # (text stays text)


def test_mime_bomb_is_refused_quickly(tmp_path, monkeypatch):
    import time
    p = tmp_path / "bomb.eml"
    p.write_bytes(b"Content-Type: multipart/mixed; boundary=b\r\n\r\n" + b"--b\r\n\r\n" * 200000 + b"--b--\r\n")
    monkeypatch.setattr(files, "resolve", lambda user, path: ({"path": str(tmp_path), "name": "t"}, str(p)))
    t0 = time.time()
    try:
        r = preview.eml("/t/bomb.eml", user={"name": "u"})
        assert len(r["attachments"]) <= preview_cap()
    except Exception as e:  # noqa: BLE001 - (refused or capped, never stuck)
        assert getattr(e, "status_code", 0) in (413, 422, 504)
    assert time.time() - t0 < 45


def preview_cap():
    from cairnstone import emlworker
    return emlworker.MAX_PARTS
