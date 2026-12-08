"""Office editing (office.py): JWT signing/checking, and saving an edited document back - over the file when
nobody else changed it, as a copy next to it when someone did."""
import os
import time

import pytest

from cairnstone import office


def test_jwt_roundtrip_and_tamper():
    t = office.jwt_encode({"a": 1, "exp": time.time() + 60}, "s3cretkey")
    assert office.jwt_decode(t, "s3cretkey")["a"] == 1
    with pytest.raises(ValueError):
        office.jwt_decode(t, "otherkey")
    head, body, sig = t.split(".")
    forged = office._b64(b'{"a":2}')
    with pytest.raises(ValueError):
        office.jwt_decode(f"{head}.{forged}.{sig}", "s3cretkey")
    with pytest.raises(ValueError):
        office.jwt_decode(office.jwt_encode({"exp": time.time() - 1}, "s3cretkey"), "s3cretkey")
    none_alg = office._b64(b'{"alg":"none"}') + "." + body + "."
    with pytest.raises(ValueError):
        office.jwt_decode(none_alg, "s3cretkey")


@pytest.fixture
def share(tmp_path, monkeypatch):
    root = tmp_path / "docs"
    root.mkdir()
    doc = root / "report.docx"
    doc.write_bytes(b"old")
    os.chmod(doc, 0o640)

    def resolve(user, path, write=False):
        return {"name": "docs", "path": str(root)}, str(root / path.split("/", 1)[1])
    monkeypatch.setattr(office.files, "resolve", resolve)
    monkeypatch.setattr(office, "_download", lambda url, fd: os.write(fd, b"new version"))
    return root, doc


def _session(doc):
    st = os.stat(doc)
    return {"user": "alice", "admin": False, "path": "docs/report.docx", "mtime_ns": st.st_mtime_ns, "size": st.st_size, "write": True}


def test_save_over_file(share):
    root, doc = share
    s = _session(doc)
    assert office._save(s, "http://x/cache/files/1/output.docx") == "docs/report.docx"
    assert doc.read_bytes() == b"new version"
    assert oct(os.stat(doc).st_mode & 0o777) == oct(0o640)          # (mode kept)
    assert s["size"] == len(b"new version")
    assert not [f for f in os.listdir(root) if f.startswith(".")]   # (no temp file left)


def test_changed_meanwhile_saves_copy(share):
    root, doc = share
    s = _session(doc)
    doc.write_bytes(b"someone else's change")
    path = office._save(s, "http://x/cache/files/1/output.docx")
    assert path != "docs/report.docx" and path.startswith("docs/report (alice ") and path.endswith(").docx")
    assert doc.read_bytes() == b"someone else's change"
    assert (root / path.split("/", 1)[1]).read_bytes() == b"new version"


def test_nginx_site():
    conf = office.nginx_site(ipv6=True)
    assert "listen 5002 ssl;" in conf and "listen [::]:5002 ssl;" in conf
    assert "proxy_pass http://127.0.0.1:8088;" in conf and "X-Forwarded-Proto https" in conf
