"""Catalog apps that need HTTPS get nginx in front ("https"), published only on 127.0.0.1; ports are counted
right (also 127.0.0.1:port:port lines), so a port clash is caught before installing."""
from cairnstone import apps


def test_catalog_https_apps():
    c = apps.catalog()
    vw = c["vaultwarden"]
    assert '"127.0.0.1:8223:80"' in vw["compose"]                 # (never on the network unencrypted)
    assert apps.host_ports(vw) == {8222, 8223}
    site = apps.https_site(vw, ipv6=False)
    assert "listen 8222 ssl;" in site and "proxy_pass http://127.0.0.1:8223;" in site and "[::]" not in site
    assert "/etc/cairnstone/tls/key.pem" in site                   # (nginx holds the key, the app never sees it)
    assert "docker compose" in " ".join(apps._start_cmd(vw)) and "nginx -t" in apps._start_cmd(vw)[4]


def test_ports_and_shares():
    c = apps.catalog()
    assert apps.host_ports(c["paperless"]) == {8010}
    assert c["paperless"]["share_uids"] == {"scans": 61010}
    assert apps._start_cmd(c["audiobookshelf"])[:3] == ["docker", "compose", "-p"]
    for meta in c.values():                                         # every catalog compose fills cleanly
        out = apps.fill(meta["compose"], "s3cret", lambda n: f"/volume1/{n}", {f["key"]: "eng" for f in meta.get("fields", [])})
        assert "${" not in out.replace("${GPU}", "").replace("${GPU:compute}", ""), meta["id"]


def test_open_webui_is_served_over_https_so_the_microphone_works():
    import json, os
    ow = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "catalog", "openwebui.json")))
    assert ow["https"] == {"port": 3000, "upstream": 3001}
    assert '"127.0.0.1:3001:8080"' in ow["compose"] and '"3000:8080"' not in ow["compose"]
    site = apps.https_site(ow, ipv6=False)
    assert "listen 3000 ssl;" in site and "error_page 497 =301 https://" in site   # http:// bookmarks are sent to https


def test_open_webui_presets_legacy_function_calling():
    import json, os
    ow = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "catalog", "openwebui.json")))
    assert "'DEFAULT_MODEL_PARAMS={\"function_calling\":\"legacy\"}'" in ow["compose"]


def test_open_webui_sends_nothing_home():
    import json, os
    ow = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "catalog", "openwebui.json")))
    for v in ("ANONYMIZED_TELEMETRY=false", "DO_NOT_TRACK=true", "SCARF_NO_ANALYTICS=true", "ENABLE_COMMUNITY_SHARING=false", "ENABLE_VERSION_UPDATE_CHECK=false"):
        assert v in ow["compose"], v


def test_apps_behind_https_link_with_https():
    for meta in apps.catalog().values():                            # Login Portal, /go and Open use "scheme"
        if meta.get("https"):
            assert meta.get("scheme") == "https", meta["id"]
