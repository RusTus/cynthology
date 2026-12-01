"""Encrypted VMware backups (VMware Backup > Settings > Encryption).

- A random 64-byte master key: 32 bytes for AES-256-GCM, 32 for naming the pieces (HMAC-SHA256 of their content -
  deduplication still works, and the names say nothing about what's in them, unlike a plain SHA-256).
- <folder>/repo.json holds the master key encrypted with a key derived from the password (scrypt) - with the
  password the backups can be opened anywhere (a new NAS, from an offsite copy). This NAS keeps the master key
  itself (root-only settings), so scheduled backups run without anyone typing it.
- A piece: b"CYN1" + 12-byte nonce + AES-GCM(content), its name as associated data (a piece can't be swapped for
  another). A manifest the same, bound to its VM and version.
"""
import base64
import hashlib
import hmac
import json
import os

MAGIC = b"CYN1"
OVERHEAD = len(MAGIC) + 12 + 16
SCRYPT = {"n": 1 << 15, "r": 8, "p": 1}


class BadPassword(Exception):
    pass


def _aes(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key)


def _kek(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=128 << 20, dklen=32)


def new_repo_file(password: str) -> tuple[dict, bytes]:
    """-> (repo.json's content, the master key)."""
    master = os.urandom(64)
    salt, nonce = os.urandom(16), os.urandom(12)
    kek = _kek(password, salt, **SCRYPT)
    return ({"format": "cynthology-vmware", "encrypted": True, "cipher": "aes-256-gcm", "kdf": "scrypt", **SCRYPT,
             "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode(),
             "key": base64.b64encode(_aes(kek).encrypt(nonce, master, b"cynthology-master")).decode(),
             "check": hmac.new(master[32:], b"cynthology-check", hashlib.sha256).hexdigest()[:16]}, master)


def unlock(repo_file: dict, password: str) -> bytes:
    """The master key from repo.json and the password (BadPassword if it's wrong)."""
    try:
        n, r, p = int(repo_file["n"]), int(repo_file["r"]), int(repo_file["p"])
        if not (1 << 14 <= n <= 1 << 20 and 1 <= r <= 16 and 1 <= p <= 4):
            raise ValueError("unusual key settings")
        kek = _kek(password, base64.b64decode(repo_file["salt"]), n, r, p)
        master = _aes(kek).decrypt(base64.b64decode(repo_file["nonce"]), base64.b64decode(repo_file["key"]), b"cynthology-master")
    except Exception as e:  # noqa: BLE001
        raise BadPassword("wrong password") from e
    if not matches(repo_file, master):
        raise BadPassword("wrong password")
    return master


def info_mac(repo_file: dict, master: bytes) -> str:
    """A MAC over every field of repo.json (with the master key): the wrapped key, the KDF settings and the
    "converted" flag can't be changed by someone who can write to the shared folder."""
    body = json.dumps({k: v for k, v in repo_file.items() if k != "mac"}, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(master[32:], b"cynthology-repo-json\0" + body, hashlib.sha256).hexdigest()


def seal_info(repo_file: dict, master: bytes) -> dict:
    return {**repo_file, "mac": info_mac(repo_file, master)}


def info_ok(repo_file: dict, master: bytes) -> bool:
    return matches(repo_file, master) and hmac.compare_digest(str(repo_file.get("mac", "")), info_mac(repo_file, master))


def matches(repo_file: dict, master: bytes) -> bool:
    return len(master) == 64 and hmac.compare_digest(
        hmac.new(master[32:], b"cynthology-check", hashlib.sha256).hexdigest()[:16], str(repo_file.get("check", "")))


def rewrap(repo_file: dict, master: bytes, new_password: str) -> dict:
    """repo.json with the same master key under a new password."""
    salt, nonce = os.urandom(16), os.urandom(12)
    kek = _kek(new_password, salt, **SCRYPT)
    return {**repo_file, **SCRYPT, "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode(),
            "key": base64.b64encode(_aes(kek).encrypt(nonce, master, b"cynthology-master")).decode()}


class Crypto:
    def __init__(self, master: bytes):
        if len(master) != 64:
            raise ValueError("bad key")
        self._aes = _aes(master[:32])
        self._id = master[32:]

    def name(self, data: bytes) -> str:
        return hmac.new(self._id, data, hashlib.sha256).hexdigest()

    def seal(self, label: str, data: bytes) -> bytes:
        nonce = os.urandom(12)
        return MAGIC + nonce + self._aes.encrypt(nonce, data, label.encode())

    def open(self, label: str, blob: bytes) -> bytes:
        """Decrypt (ValueError if it isn't ours or was changed)."""
        if not blob.startswith(MAGIC) or len(blob) < OVERHEAD:
            raise ValueError("not encrypted")
        try:
            return self._aes.decrypt(blob[4:16], blob[16:], label.encode())
        except Exception as e:  # noqa: BLE001
            raise ValueError("doesn't decrypt (damaged or changed)") from e

    def open_piece(self, name: str, blob: bytes) -> bytes:
        data = self.open(f"piece:{name}", blob)
        if not hmac.compare_digest(self.name(data), name):
            raise ValueError("doesn't match its name")
        return data

    def seal_manifest(self, uuid: str, ver: str, m: dict) -> bytes:
        return self.seal(f"manifest:{uuid}/{ver}", json.dumps(m, indent=1).encode())

    def open_manifest(self, uuid: str, ver: str, blob: bytes) -> dict:
        return json.loads(self.open(f"manifest:{uuid}/{ver}", blob))
