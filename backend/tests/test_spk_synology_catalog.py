import io
import json
import urllib.parse

import pytest
from fastapi import HTTPException

from cynthology import spk


def test_vendor_catalog_uses_get_and_excludes_synology_packages(monkeypatch):
    entries = [
        {"dname": "GoodSync", "version": "12", "maintainer": "GoodSync", "link": "https://example.com/file.spk"},
        {"dname": "Emby Server", "version": "4", "distributor": "Emby LLC"},
        {"dname": "Git Server", "version": "2", "thirdparty": True, "distributor": "Synology Inc.", "maintainer": "Git"},
        {"dname": "Active Backup", "version": "3", "maintainer": "Synology Inc."},
        {"dname": "Unknown", "version": "1"},
    ]
    calls = []

    def fetch(req, timeout):
        calls.append(req)
        return io.BytesIO(json.dumps({"packages": entries}).encode())

    monkeypatch.setattr(spk, "_synology_catalog_cache", (0, []))
    monkeypatch.setattr(spk.urllib.request, "urlopen", fetch)

    result = spk.synology_catalog()
    assert result == {"packages": [
        {"name": "Emby Server", "version": "4", "publisher": "Emby LLC"},
        {"name": "GoodSync", "version": "12", "publisher": "GoodSync"},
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
