"""The restic program handed to computers is only used if its checksum list carries restic's release signature."""
import os
import shutil

import pytest
from fastapi import HTTPException

from cairnstone import pcbackup

HERE = os.path.dirname(__file__)
KEY = os.path.join(HERE, "..", "..", "rootfs", "usr", "share", "cairnstone", "restic-release.gpg")
pytestmark = pytest.mark.skipif(not shutil.which("gpgv"), reason="needs gpgv")


def _files():
    d = os.path.join(HERE, "data", "restic-0.18.1-SHA256SUMS")
    return open(d, "rb").read(), open(d + ".asc", "rb").read()


def test_genuine_list_is_accepted(monkeypatch):
    monkeypatch.setattr(pcbackup, "RESTIC_KEY", KEY)
    pcbackup._verify_signature(*_files())


def test_changed_list_is_refused(monkeypatch):
    monkeypatch.setattr(pcbackup, "RESTIC_KEY", KEY)
    sums, sig = _files()
    with pytest.raises(HTTPException):
        pcbackup._verify_signature(sums.replace(b"0", b"1", 1), sig)
    with pytest.raises(HTTPException):
        pcbackup._verify_signature(sums, b"not a signature")
