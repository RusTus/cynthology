import hashlib
import io
import json
import urllib.parse

import pytest
from fastapi import HTTPException

from cynthology import spk


def test_vendor_catalog_uses_get_and_excludes_synology_packages(monkeypatch):
    entries = [
        {"package": "fixture", "dname": "GoodSync", "version": "12", "maintainer": "GoodSync", "link": "https://example.com/file.spk"},
        {"package": "fixture", "dname": "Emby Server", "version": "4", "distributor": "Emby LLC"},
        {"package": "fixture", "dname": "Git Server", "version": "2", "thirdparty": True, "distributor": "Synology Inc.", "maintainer": "Git"},
        {"package": "fixture", "dname": "Active Backup", "version": "3", "maintainer": "Synology Inc."},
        {"package": "fixture", "dname": "Unknown", "version": "1"},
    ]
    calls = []

    def fetch(req, timeout):
        calls.append(req)
        return io.BytesIO(json.dumps({"packages": entries}).encode())

    monkeypatch.setattr(spk, "_synology_catalog_cache", (0, []))
    monkeypatch.setattr(spk.urllib.request, "urlopen", fetch)

    result = spk.synology_catalog()
    assert result == {"packages": [
        {"name": "Emby Server", "version": "4", "publisher": "Emby LLC", "package": "fixture", "downloadable": False},
        {"name": "GoodSync", "version": "12", "publisher": "GoodSync", "package": "fixture", "downloadable": False},
    ]}
    assert spk.synology_catalog() == result
    (request,) = calls
    assert request.get_method() == "GET"
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
    assert query["unique"] == ["synology_geminilake_920+"]


def test_invalid_synology_catalog_returns_gateway_error(monkeypatch):
    monkeypatch.setattr(spk, "_synology_catalog_cache", (0, []))
    monkeypatch.setattr(spk.urllib.request, "urlopen", lambda *args, **kwargs: io.BytesIO(b'{"packages":{}}'))

    with pytest.raises(HTTPException) as error:
        spk.synology_catalog()

    assert error.value.status_code == 502

@pytest.mark.parametrize("verified", [True, False])
def test_contributor_download_verifies_before_staging(tmp_path, monkeypatch, verified):
    data = b"package bytes"
    offer = {"package": "GoodSync", "version": "12", "size": len(data),
             "sha256": hashlib.sha256(data if verified else b"different").hexdigest(),
             "link": "https://global.synologydownload.com/download/Package/spk/GoodSync/test.spk"}
    monkeypatch.setattr(spk, "_synology_offers", lambda: [offer])
    monkeypatch.setattr(spk, "STAGING", str(tmp_path))

    class CDN:
        def open(self, request, timeout):
            assert request.full_url == offer["link"]
            return io.BytesIO(data)

    monkeypatch.setattr(spk.urllib.request, "build_opener", lambda handler: CDN())
    calls = []
    monkeypatch.setattr(spk, "_stage", lambda path, *, expected: calls.append(expected) or {"staging": "test"})
    selection = spk.SynologyPrepare(package="GoodSync", version="12")
    if verified:
        assert spk.prepare_synology(selection) == {"staging": "test"}
        assert calls == [("GoodSync", "12")]
    else:
        with pytest.raises(HTTPException, match="SHA-256"):
            spk.prepare_synology(selection)
        assert calls == []
    assert not list(tmp_path.iterdir())
