"""The package extractor preserves regular files and internal links as data."""
import io
import os
import tarfile

from cynthology import spk


def test_payload_keeps_executables_and_internal_links(tmp_path):
    archive = tmp_path / "payload.tar"
    with tarfile.open(archive, "w") as tar:
        member = tarfile.TarInfo("program")
        member.mode = 0o6755
        member.uid = 989
        member.gid = 989
        member.size = 4
        tar.addfile(member, io.BytesIO(b"data"))
        alias = tarfile.TarInfo("alias")
        alias.type = tarfile.SYMTYPE
        alias.linkname = "program"
        tar.addfile(alias)

    dest = tmp_path / "extracted"
    spk._safe_extract(str(archive), str(dest))

    assert (dest / "alias").read_bytes() == b"data"
    assert (dest / "alias").is_symlink()
    status = (dest / "program").stat()
    assert status.st_mode & 0o7777 == 0o755
    assert (status.st_uid, status.st_gid) == (os.geteuid(), os.getegid())
