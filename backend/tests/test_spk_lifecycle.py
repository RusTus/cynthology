"""Exercise a minimal, simulated SPK lifecycle against disposable package directories."""
import io
import tarfile

import pytest
from fastapi import HTTPException

from cynthology import spk


def _archive(path, version, arch="x86_64"):
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as tar:
        member = tarfile.TarInfo("marker")
        content = version.encode()
        member.size = len(content)
        tar.addfile(member, io.BytesIO(content))
    with tarfile.open(path, "w") as tar:
        info = f'package="Git"\nversion="{version}"\narch="{arch}"\nstartable="no"\n'.encode()
        for name, content in (("INFO", info), ("package.tgz", payload.getvalue())):
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))


def test_uppercase_package_keeps_identity_through_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(spk, "DEV", True)
    monkeypatch.setattr(spk, "PKG_DIR", str(tmp_path / "packages"))
    monkeypatch.setattr(spk, "STAGING", str(tmp_path / "staging"))
    monkeypatch.setattr(spk, "_volume", lambda: str(tmp_path / "volume1"))
    monkeypatch.setattr("pwd.getpwnam", _missing)
    monkeypatch.setattr("grp.getgrnam", _missing)
    monkeypatch.setattr(spk.pkgweb, "apply_package", lambda *args, **kwargs: None)
    monkeypatch.setattr(spk.pkgweb, "remove_package", lambda *args, **kwargs: None)
    base = tmp_path / "packages" / "Git"
    for version in ("2.39.1-1079", "2.39.2-1080"):
        archive = tmp_path / "Git.spk"
        _archive(archive, version)
        staged = spk._stage(str(archive))
        assert staged["problems"] == []
        result = spk.install(spk.Install(staging=staged["staging"]))
        assert result["package"] == "Git"
        assert (base / "target" / "marker").read_text() == version
        if version == "2.39.1-1079":
            (base / "var" / "keep").write_text("user data")
    assert (base / "var" / "keep").read_text() == "user data"
    spk.uninstall("Git", keep_data=True)
    assert not base.exists()
    assert (tmp_path / "volume1" / "@appdata" / "Git" / "keep").exists()


def _missing(name):
    raise KeyError(name)


def test_incompatible_architecture_is_enforced_at_install(tmp_path, monkeypatch):
    monkeypatch.setattr(spk, "STAGING", str(tmp_path / "staging"))
    monkeypatch.setattr("pwd.getpwnam", _missing)
    monkeypatch.setattr("grp.getgrnam", _missing)
    archive = tmp_path / "Git.spk"
    _archive(archive, "1", arch="armv7")
    staged = spk._stage(str(archive))
    assert "built for armv7" in staged["problems"][0]
    with pytest.raises(HTTPException, match="built for armv7"):
        spk.install(spk.Install(staging=staged["staging"]))
