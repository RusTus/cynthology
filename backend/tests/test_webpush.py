"""Web Push: messages encrypted per RFC 8291 (decrypted here as a browser would), VAPID signed (RFC 8292),
only browser push services contacted, devices belong to their user, gone devices forgotten."""
import json
import os
import struct

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402
from cryptography.hazmat.primitives.kdf.hkdf import HKDF  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import notify, webpush as wp  # noqa: E402

ADMIN = {"user": "chris", "admin": True}


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(wp, "DIR", str(tmp_path))
    monkeypatch.setattr(wp, "KEY", str(tmp_path / "vapid.pem"))
    monkeypatch.setattr(wp, "SUBS", str(tmp_path / "subs.json"))
    wp.sent_dev.clear()
    return tmp_path


def browser():
    """A browser's side: its key pair and auth secret, as in a PushSubscription."""
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = os.urandom(16)
    return k, wp.b64u(pub), wp.b64u(auth)


def decrypt(body: bytes, k, p256dh: str, auth: str) -> bytes:
    """RFC 8291 section 3, the receiving side, written from the RFC (independent of webpush.encrypt)."""
    salt, rs, idlen = body[:16], *struct.unpack(">IB", body[16:21])
    as_pub = body[21:21 + idlen]
    ct = body[21 + idlen:]
    assert rs == 4096 and len(ct) <= rs
    shared = k.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = HKDF(hashes.SHA256(), 32, wp.unb64u(auth), b"WebPush: info\x00" + wp.unb64u(p256dh) + as_pub).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    pt = AESGCM(cek).decrypt(nonce, ct, None)
    assert pt.endswith(b"\x02")
    return pt[:-1]


def test_encrypted_for_the_device_only():
    k, p256dh, auth = browser()
    msg = json.dumps({"title": "Drive sda is failing", "body": "Replace it soon."}).encode()
    body = wp.encrypt(msg, p256dh, auth)
    assert msg not in body and decrypt(body, k, p256dh, auth) == msg
    k2, p2, a2 = browser()
    with pytest.raises(Exception):
        decrypt(body, k2, p2, a2)                    # (another device can't read it)
    assert wp.encrypt(msg, p256dh, auth) != body      # (fresh key and salt every time)


def test_vapid_signature_verifies(st):
    h = wp.vapid_header("https://fcm.googleapis.com/fcm/send/abc", now=1_000_000)
    t, k = h.removeprefix("vapid t=").split(", k=")
    head, body, sig = t.split(".")
    claims = json.loads(wp.unb64u(body))
    assert claims == {"aud": "https://fcm.googleapis.com", "exp": 1_000_000 + 12 * 3600, "sub": wp.SUBJECT}
    assert json.loads(wp.unb64u(head))["alg"] == "ES256"
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), wp.unb64u(k))
    raw = wp.unb64u(sig)
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    assert k == wp.public_key()                       # (the same key, kept)
    assert oct(os.stat(wp.KEY).st_mode & 0o777) == "0o600"


def test_only_push_services():
    ok = ["https://fcm.googleapis.com/fcm/send/x", "https://updates.push.services.mozilla.com/wpush/v2/x",
          "https://web.push.apple.com/QGx", "https://db5p.notify.windows.com/w/?token=x"]
    bad = ["http://fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "https://evil.com/fcm.googleapis.com",
           "https://192.168.1.1/x", "https://localhost/x", "https://user@fcm.googleapis.com/x", "https://push.apple.com.evil.com/x"]
    assert all(wp.allowed_endpoint(u) for u in ok) and not any(wp.allowed_endpoint(u) for u in bad)


def test_subscribe_send_and_forget(st, monkeypatch):
    k, p256dh, auth = browser()
    with pytest.raises(HTTPException):
        wp.subscribe(wp.Subscribe(endpoint="https://evil.example/x", keys=wp.Keys(p256dh=p256dh, auth=auth)), None, ADMIN)
    with pytest.raises(HTTPException):
        wp.subscribe(wp.Subscribe(endpoint="https://fcm.googleapis.com/fcm/send/a", keys=wp.Keys(p256dh=p256dh[:20], auth=auth)), None, ADMIN)
    sid = wp.subscribe(wp.Subscribe(endpoint="https://fcm.googleapis.com/fcm/send/a", keys=wp.Keys(p256dh=p256dh, auth=auth),
                                    name="Pixel", min_level="warning"), None, ADMIN)["id"]
    other = wp.subscribe(wp.Subscribe(endpoint="https://web.push.apple.com/b", keys=wp.Keys(p256dh=p256dh, auth=auth),
                                      min_level="critical"), None, {"user": "dana", "admin": True})["id"]
    assert [d["name"] for d in wp.get_push(ADMIN)["devices"]] == ["Pixel"]        # (each sees their own)
    assert wp.get_push(ADMIN)["devices"][0]["service"] == "Google"
    with pytest.raises(HTTPException):
        wp.unsubscribe(other, ADMIN)                                                 # (not theirs)
    # an alert goes to the devices whose level it reaches, encrypted, through notify
    monkeypatch.setattr(notify, "load", lambda: [])
    notify.push("warning", "Volume 1 is 91% full", "Only 3 TB left.")
    assert [m["id"] for m in wp.sent_dev] == [sid] and wp.sent_dev[0]["message"]["title"] == "Volume 1 is 91% full"
    wp.sent_dev.clear()
    notify.push("critical", "Volume 1 is degraded", "A drive failed.")
    assert sorted(m["id"] for m in wp.sent_dev) == sorted([sid, other]) and wp.sent_dev[0]["urgency"] == "high"
    # the push service says a device is gone: it is forgotten
    monkeypatch.setattr(wp, "send_one", lambda s, m, urgency="normal", ttl=86400: 410 if s["id"] == sid else 201)
    assert wp.send_all("critical", "x", "y") == []
    assert [s["id"] for s in wp.load()] == [other]
    with pytest.raises(HTTPException) as e:
        wp.test(sid, ADMIN)                                                          # (gone)
    assert e.value.status_code == 404


def test_message_reaches_browser_intact(st, monkeypatch):
    """What send_one posts is exactly what a browser decrypts back to the alert."""
    k, p256dh, auth = browser()
    posted = {}
    monkeypatch.setattr(wp, "DEV", False)

    class R:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def urlopen(req, timeout):
        posted.update(url=req.full_url, body=req.data, headers=dict(req.header_items()))
        return R()
    monkeypatch.setattr(wp, "_open", urlopen)
    sub = {"id": "x", "endpoint": "https://updates.push.services.mozilla.com/wpush/v2/abc", "keys": {"p256dh": p256dh, "auth": auth}}
    assert wp.send_one(sub, {"title": "Backup failed", "body": "nightly"}, "high") == 201
    assert posted["headers"]["Content-encoding"] == "aes128gcm" and posted["headers"]["Urgency"] == "high"
    assert posted["headers"]["Authorization"].startswith("vapid t=")
    assert json.loads(decrypt(posted["body"], k, p256dh, auth)) == {"title": "Backup failed", "body": "nightly"}
    assert wp.send_one({**sub, "endpoint": "https://10.0.0.1/x"}, {"title": "x"}) == 400        # (never contacted)


def test_redirect_not_followed():
    import urllib.error
    import urllib.request
    h = wp._NoRedirect()
    req = urllib.request.Request("https://fcm.googleapis.com/x", data=b"x", method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        h.redirect_request(req, None, 307, "x", {}, "https://10.0.0.1/steal")
    assert e.value.code == 307
