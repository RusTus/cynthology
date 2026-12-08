"""Mail Server: generated configuration (Postfix, Dovecot, SOGo, maps) and the settings checks."""
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cairnstone import mailserver as m  # noqa: E402

C = {**m.DEFAULTS, "enabled": True, "domain": "example.com", "hostname": "mail.example.com", "pool_id": 1,
     "aliases": {"info": ["alice", "bob"], "admin": ["alice"], "ghost": ["nobody"]}, "db_password": "pw'x"}


def test_postfix_is_never_an_open_relay():
    main = m.postfix_main(C, "/volume1/@mail")
    assert "reject_unauth_destination" in main and "permit_mynetworks" in main
    assert "virtual_mailbox_domains = example.com" in main and "myhostname = mail.example.com" in main
    assert "smtpd_tls_auth_only = yes" in main and "relayhost" not in main
    sub = dict((svc, opts) for svc, _, opts in m.postfix_master())
    for svc in ("submission/inet", "submissions/inet", f"127.0.0.1:{m.LOCAL_SUBMIT}/inet"):
        o = sub[svc]
        assert "smtpd_sender_restrictions=reject_sender_login_mismatch" in o            # (nobody sends as someone else)
        assert "smtpd_client_restrictions=permit_sasl_authenticated,reject" in o
    assert "smtpd_tls_security_level=encrypt" in sub["submission/inet"]


def test_relay_settings():
    c = {**C, "relay": {"host": "smtp.provider.com", "port": 587, "user": "me", "password": "secret"}}
    main = m.postfix_main(c, "/v")
    assert "relayhost = [smtp.provider.com]:587" in main and "smtp_sasl_auth_enable = yes" in main and "secret" not in main


def test_maps_and_aliases():
    mp = m.maps(C)
    assert mp["cyn-mailboxes"] == "admin@example.com OK\nalice@example.com OK\nbob@example.com OK\n"
    assert "info@example.com alice@example.com, bob@example.com" in mp["cyn-aliases"]
    assert "ghost" not in mp["cyn-aliases"]                                       # (nobody to deliver to)
    assert not any(ln.startswith("admin@") for ln in mp["cyn-aliases"].splitlines())   # (a user's own name isn't an alias)
    assert "postmaster@example.com admin@example.com" in mp["cyn-aliases"]
    assert "info@example.com alice, bob" in mp["cyn-senders"] and "bob@example.com bob" in mp["cyn-senders"]
    only = {**C, "all_users": False, "users": ["bob"]}
    assert m.maps(only)["cyn-mailboxes"] == "bob@example.com OK\n"


def test_dovecot_and_sogo():
    d = m.dovecot_conf(C, "/volume1/@mail", (999, 998))
    assert "passdb pam" in d and "passwd_file_path = /etc/dovecot/cyn-users" in d and "ssl = required" in d
    assert "first_valid_uid = 999" in d and "last_valid_uid = 999" in d
    assert m.dovecot_users(C, "/volume1/@mail").splitlines()[1] == "alice:::::/volume1/@mail/alice::"
    s = m.sogo_conf(C, 3307)
    assert "@127.0.0.1:3307/sogo" in s and "userPasswordAlgorithm = crypt" in s and f"127.0.0.1:{m.LOCAL_SUBMIT}" in s
    assert 'WOPort = "127.0.0.1:20000"' in s


def test_settings_validation(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(m, "DIR", str(tmp_path))
    monkeypatch.setattr(m, "CFG", str(tmp_path / "config.json"))
    app = FastAPI()
    app.include_router(m.router)
    app.dependency_overrides[m.require_admin] = lambda: {"user": "admin", "admin": True}
    c = TestClient(app)
    base = {"domain": "example.com", "pool_id": 1}
    assert c.put("/api/mail/settings", json={**base, "domain": "exa mple.com"}).status_code == 400
    assert c.put("/api/mail/settings", json={**base, "domain": "example.com\nmydestination = x"}).status_code == 400
    assert c.put("/api/mail/settings", json={**base, "relay_host": "smtp.p.com\nx"}).status_code == 400
    assert c.put("/api/mail/settings", json={**base, "relay_host": "smtp.p.com", "relay_user": "a\nb"}).status_code == 400
    assert c.put("/api/mail/settings", json={**base, "aliases": {"alice": ["bob"]}}).status_code == 400   # (a user's name)
    assert c.put("/api/mail/settings", json={**base, "aliases": {"info": ["nobody"]}}).status_code == 400
    r = c.put("/api/mail/settings", json={**base, "relay_host": "smtp.p.com", "relay_user": "u", "relay_password": "s3cret"})
    assert r.status_code == 200 and r.json()["relay"]["has_password"] and "s3cret" not in r.text and "db_password" not in r.text
    assert c.get("/api/mail").json()["config"]["domain"] == "example.com"
    assert "s3cret" not in c.get("/api/mail").text


def test_webmail_locations_only_when_on(monkeypatch):
    monkeypatch.setattr(m, "config", lambda: {**C, "enabled": False})
    assert m.nginx_lines() == []
    monkeypatch.setattr(m, "config", lambda: C)
    lines = "\n".join(m.nginx_lines())
    assert "location ^~ /SOGo " in lines and "/Microsoft-Server-ActiveSync" in lines and "/.well-known/caldav" in lines


def test_spam_filter_config():
    main = m.postfix_main(C, "/v")
    assert "inet:127.0.0.1:11332" in main                                          # (Rspamd milter before OpenDKIM)
    assert "11332" not in m.postfix_main({**C, "spam": False}, "/v")
    f = m.rspamd_files(C)
    assert m.REDIS_SOCK in f["redis.conf"] and "6379" not in f["redis.conf"]       # (its own Redis, never port 6379)
    assert "add_header = 6" in f["actions.conf"].replace(".0", "") and "reject = 15" in f["actions.conf"].replace(".0", "")
    assert "clamav" not in f.get("antivirus.conf", "")
    assert "clamd.ctl" in m.rspamd_files({**C, "virus": True})["antivirus.conf"]
    strict = m.rspamd_files({**C, "spam_level": "strict"})["actions.conf"]
    assert "add_header = 4.5" in strict and "reject = 10" in strict
    assert "bind_socket" in f["worker-controller.inc"] and "127.0.0.1:11334" in f["worker-controller.inc"]
    d = m.dovecot_conf(C, "/volume1/@mail", (999, 998))
    assert "imapsieve_from Junk" in d and "learn_spam" in d and "sieve_pipe_bin_dir" in d
    assert "imapsieve" not in m.dovecot_conf({**C, "spam": False}, "/volume1/@mail", (999, 998))
    assert "Trash" in m.SIEVE_FILES["learn-ham.sieve"]                              # (deleting junk isn't "this is good mail")


def test_apple_profile():
    import plistlib
    x = m.apple_profile("bob", "bob@example.com", "mail.example.com", "nas.example.com", True)
    p = plistlib.loads(x.encode())
    kinds = [q["PayloadType"] for q in p["PayloadContent"]]
    assert kinds == ["com.apple.mail.managed", "com.apple.caldav.account", "com.apple.carddav.account"]
    mail = p["PayloadContent"][0]
    assert mail["IncomingMailServerHostName"] == "mail.example.com" and mail["IncomingMailServerUsername"] == "bob"
    assert "IncomingPassword" not in mail                                          # (never a password in the file)
    assert p["PayloadContent"][1]["CalDAVPrincipalURL"] == "https://nas.example.com/SOGo/dav/bob/"
    assert p["PayloadUUID"] == plistlib.loads(m.apple_profile("bob", "bob@example.com", "mail.example.com", "", True).encode())["PayloadUUID"]
    assert len(plistlib.loads(m.apple_profile("bob", "bob@example.com", "mail.example.com", "", True).encode())["PayloadContent"]) == 1
    evil = m.apple_profile("bob", "bob@ex<ample.com", "m&x", "", False)
    plistlib.loads(evil.encode())                                                  # (escaped: still valid XML)
