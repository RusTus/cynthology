"""Synology's own (encrypted) packages get a clear answer instead of an unpacking error."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import spk  # noqa: E402


def test_encrypted_synology_package_is_explained(tmp_path):
    f = tmp_path / "Node.js_v22.spk"
    f.write_bytes(b"\x5a\xad\xbe\xef" + os.urandom(2000))
    with pytest.raises(HTTPException) as e:
        spk._stage(str(f))
    assert "only DSM can open" in e.value.detail
    assert not f.exists()


def test_decoder_output_uses_normal_staging_and_catalog_identity(tmp_path, monkeypatch):
    import io
    import tarfile

    monkeypatch.setattr(spk, "STAGING", str(tmp_path))
    monkeypatch.setattr(spk, "DEV", False)
    monkeypatch.setattr(spk, "SPK_DECODER", "/bin/sh")  # executable exists; the worker is simulated
    monkeypatch.setattr(spk, "_privilege", lambda *args: ("sc-goodsync", "sc-goodsync", False))

    def decode(source, dest):
        assert os.path.isfile(source)
        info = b'package="GoodSync"\nversion="12"\narch="x86_64"\n'
        with tarfile.open(dest, "w") as tar:
            member = tarfile.TarInfo("INFO")
            member.size = len(info)
            tar.addfile(member, io.BytesIO(info))

    monkeypatch.setattr(spk, "_decode_spk", decode)
    for package in ("Other", "GoodSync"):
        source = tmp_path / "encrypted.spk"
        source.write_bytes(b"\x4e\xad\xbe\xef")
        if package == "Other":
            with pytest.raises(HTTPException, match="metadata does not match"):
                spk._stage(str(source), expected=(package, "12"))
            assert not list(tmp_path.iterdir())
        else:
            staged = spk._stage(str(source), expected=(package, "12"))
            assert staged["info"]["package"] == "GoodSync"
            assert [path.name for path in tmp_path.iterdir()] == [staged["staging"]]
