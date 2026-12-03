"""Alerts on your phone or computer without any extra app or service: the web interface installs as an app (PWA)
and subscribes to Web Push. The NAS sends each alert, end-to-end encrypted (RFC 8291), to the browser maker's push
service (Google, Mozilla, Apple, Microsoft), which delivers it even while the app is closed. The push service sees
only the encrypted blob; the NAS identifies itself with its own key (VAPID, RFC 8292), made once.

Each administrator subscribes each of their devices themselves (Control Panel > Notifications > This device);
subscriptions belong to that user and are removed when the push service says the device is gone.
"""
import base64
import json
import os
import re
import secrets
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/push", tags=["push"])
DIR = os.path.join(STATE_DIR, "webpush")
KEY = os.path.join(DIR, "vapid.pem")
SUBS = os.path.join(DIR, "subscriptions.json")
LEVELS = {"info": 0, "warning": 1, "critical": 2}
# where browsers' push services live; nothing else is ever contacted (a subscription is just a URL)
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com",
              "web.push.apple.com", ".push.apple.com", ".notify.windows.com")
SUBJECT = "https://cynthology.github.io"
_LOCK = threading.Lock()
sent_dev: list[dict] = []          # (DEV: what would have been sent)


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- the NAS's own key (VAPID) ----------

def _key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with _LOCK:
        if not os.path.exists(KEY):
            os.makedirs(DIR, mode=0o700, exist_ok=True)
            k = ec.generate_private_key(ec.SECP256R1())
            fd = os.open(KEY + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            os.replace(KEY + ".tmp", KEY)
        with open(KEY, "rb") as f:
            return serialization.load_pem_private_key(f.read(), None)


def _raw_public(pub) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key() -> str:
    return b64u(_raw_public(_key().public_key()))


def vapid_header(endpoint: str, now: int | None = None) -> str:
    """Authorization: vapid t=<ES256 JWT for the push service's origin>, k=<our public key>."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    u = urllib.parse.urlsplit(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": (now or int(time.time())) + 12 * 3600, "sub": SUBJECT},
                           separators=(",", ":")).encode())
    k = _key()
    r, s = decode_dss_signature(k.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"vapid t={head}.{body}.{b64u(sig)}, k={b64u(_raw_public(k.public_key()))}"


# ---------- RFC 8291: the message, encrypted for this one device ----------

def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, server_key=None) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def hkdf(salt_, ikm, info, n):
        return HKDF(hashes.SHA256(), n, salt_, info).derive(ikm)
    ua_pub = unb64u(p256dh)
    secret = unb64u(auth)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub)
    as_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_pub = _raw_public(as_key.public_key())
    shared = as_key.exchange(ec.ECDH(), ua_key)
    ikm = hkdf(secret, shared, b"WebPush: info\x00" + ua_pub + as_pub, 32)
    salt = salt or os.urandom(16)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    rs = 4096
    if len(payload) > rs - 17:
        raise ValueError("message too long")
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)          # (one record, the last: padding delimiter 2)
    return salt + struct.pack(">IB", rs, len(as_pub)) + as_pub + ct


# ---------- subscriptions ----------

def load() -> list[dict]:
    try:
        with open(SUBS) as f:
            v = json.load(f)
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def save(items: list[dict]) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    write_json(SUBS, items, indent=1)


def allowed_endpoint(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and not u.username and u.port in (None, 443) and \
        any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


def send_one(sub: dict, message: dict, urgency: str = "normal", ttl: int = 86400) -> int:
    """Returns the push service's status (201 = accepted; 404/410 = the device is gone)."""
    body = encrypt(json.dumps(message).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    if DEV:
        sent_dev.append({"id": sub["id"], "message": message, "urgency": urgency})
        return 201
    if not allowed_endpoint(sub["endpoint"]):
        return 400
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl),
        "Urgency": urgency, "Authorization": vapid_header(sub["endpoint"])})
    try:
        with _open(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A push service never redirects; following one would send the message (and our signature) elsewhere."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


_open = urllib.request.build_opener(_NoRedirect).open


def send_all(level: str, title: str, detail: str) -> list[str]:
    """An alert to every subscribed device whose minimum level it reaches. Gone devices are forgotten."""
    subs = [s for s in load() if LEVELS.get(level, 1) >= LEVELS.get(s.get("min_level", "warning"), 1)]
    if not subs:
        return []
    msg = {"title": title, "body": detail[:500], "level": level, "time": int(time.time()), "tag": re.sub(r"\W+", "-", title)[:60]}
    gone, errors = [], []

    def one(s):
        try:
            st = send_one(s, msg, "high" if level == "critical" else "normal")
            if st in (404, 410):
                gone.append(s["id"])
            elif st >= 300:
                errors.append(f"{s.get('name') or s['id']}: push service answered {st}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{s.get('name') or s['id']}: {e}")
    threads = [threading.Thread(target=one, args=(s,)) for s in subs]
    for th in threads:
        th.start()
    for th in threads:
        th.join(20)
    if gone:
        with _LOCK:
            save([s for s in load() if s["id"] not in gone])
    return errors


# ---------- API ----------

class Keys(BaseModel):
    p256dh: str = Field(max_length=200, pattern=r"^[A-Za-z0-9_-]+={0,2}$")
    auth: str = Field(max_length=60, pattern=r"^[A-Za-z0-9_-]+={0,2}$")


class Subscribe(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys
    name: str = Field("", max_length=60)
    min_level: str = Field("warning", pattern="^(info|warning|critical)$")


class Change(BaseModel):
    name: str | None = Field(None, max_length=60)
    min_level: str | None = Field(None, pattern="^(info|warning|critical)$")


def _mine(user: dict) -> list[dict]:
    return [{k: s.get(k) for k in ("id", "name", "min_level", "created", "service")} for s in load() if s["user"] == user["user"]]


@router.get("")
def get_push(user=Depends(require_admin)):
    try:
        key = public_key()
    except ImportError:
        key = ""
    return {"public_key": key, "devices": _mine(user)}


@router.post("")
def subscribe(body: Subscribe, request: Request, user=Depends(require_admin)):
    if not allowed_endpoint(body.endpoint):
        raise HTTPException(400, "this browser's push service isn't one Cynthology knows (Google, Mozilla, Apple, Microsoft)")
    try:
        if len(unb64u(body.keys.p256dh)) != 65 or len(unb64u(body.keys.auth)) != 16:
            raise ValueError
        encrypt(b"x", body.keys.p256dh, body.keys.auth)                    # (a key that works)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "the browser's subscription keys aren't valid")
    host = (urllib.parse.urlsplit(body.endpoint).hostname or "").lower()
    service = next((n for h, n in (("google", "Google"), ("mozilla", "Mozilla"), ("apple", "Apple"), ("windows", "Microsoft")) if h in host), host)
    with _LOCK:
        items = [s for s in load() if s["endpoint"] != body.endpoint]       # (re-subscribing replaces)
        if sum(1 for s in items if s["user"] == user["user"]) >= 20:
            raise HTTPException(400, "20 devices per user at most - remove one first")
        sid = secrets.token_hex(6)
        items.append({"id": sid, "user": user["user"], "endpoint": body.endpoint, "keys": body.keys.model_dump(),
                      "name": body.name.strip() or service, "min_level": body.min_level, "created": int(time.time()), "service": service})
        save(items)
    return {"id": sid}


def _own(sid: str, user: dict) -> tuple[list[dict], dict]:
    items = load()
    s = next((x for x in items if x["id"] == sid and x["user"] == user["user"]), None)
    if not s:
        raise HTTPException(404, "no such device")
    return items, s


@router.put("/{sid}")
def change(sid: str, body: Change, user=Depends(require_admin)):
    with _LOCK:
        items, s = _own(sid, user)
        if body.name is not None:
            s["name"] = body.name.strip() or s["name"]
        if body.min_level is not None:
            s["min_level"] = body.min_level
        save(items)
    return {"ok": True}


@router.delete("/{sid}")
def unsubscribe(sid: str, user=Depends(require_admin)):
    with _LOCK:
        items, s = _own(sid, user)
        save([x for x in items if x is not s])
    return {"ok": True}


@router.post("/{sid}/test")
def test(sid: str, user=Depends(require_admin)):
    _, s = _own(sid, user)
    import socket
    try:
        st = send_one(s, {"title": f"Test from {socket.gethostname()}", "body": "Alerts from your NAS will arrive like this.",
                          "level": "info", "time": int(time.time()), "tag": "test"})
    except OSError as e:                      # (URLError, timeouts: the push service can't be reached)
        raise HTTPException(502, f"couldn't reach the push service: {getattr(e, 'reason', None) or e}")
    if st in (404, 410):
        with _LOCK:
            save([x for x in load() if x["id"] != sid])
        raise HTTPException(410, "this device has unsubscribed - turn alerts on again on it")
    if st >= 300:
        raise HTTPException(502, f"the push service answered {st}")
    return {"ok": True}
