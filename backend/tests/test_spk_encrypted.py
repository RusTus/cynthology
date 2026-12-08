"""Synology's own (encrypted) packages get a clear answer instead of an unpacking error."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import spk  # noqa: E402


def test_encrypted_synology_package_is_explained(tmp_path):
    f = tmp_path / "Node.js_v22.spk"
    f.write_bytes(b"\x5a\xad\xbe\xef" + os.urandom(2000))
    with pytest.raises(HTTPException) as e:
        spk._stage(str(f))
    assert "only DSM can open" in e.value.detail
    assert not f.exists()
