"""Encryption at rest, password hashing, and signed session cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    """Encrypts sensitive API secrets stored in SQLite using Fernet."""

    PREFIX = "enc::"

    def __init__(self, key_path: Path) -> None:
        self.key_path = key_path
        self._key = self._load_or_create_key(key_path)
        self._fernet = Fernet(self._key)

    @staticmethod
    def _load_or_create_key(key_path: Path) -> bytes:
        key_path.parent.mkdir(parents=True, exist_ok=True)
        if key_path.exists():
            raw = key_path.read_bytes().strip()
            if raw:
                return raw
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return key

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        if plaintext.startswith(self.PREFIX):
            return plaintext
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return self.PREFIX + token

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        if not ciphertext.startswith(self.PREFIX):
            return ciphertext
        raw = ciphertext[len(self.PREFIX) :].encode("ascii")
        try:
            return self._fernet.decrypt(raw).decode("utf-8")
        except InvalidToken:
            return ""

    def sign_session(self, payload: Dict[str, Any], ttl_seconds: int = 86400 * 7) -> str:
        data = dict(payload)
        data["exp"] = int(time.time()) + ttl_seconds
        body = base64.urlsafe_b64encode(
            json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).decode("ascii")
        sig = hmac.new(self._key, body.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{body}.{sig}"

    def verify_session(self, token: str) -> Optional[Dict[str, Any]]:
        if not token or "." not in token:
            return None
        body, sig = token.rsplit(".", 1)
        expected = hmac.new(self._key, body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            raw = base64.urlsafe_b64decode(body.encode("ascii"))
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict) or int(data.get("exp", 0)) < int(time.time()):
            return None
        return data


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 200_000)
    return f"pbkdf2_sha256$200000${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
    except ValueError:
        return False
    salt, expected_hex = parts[2], parts[3]
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return hmac.compare_digest(digest.hex(), expected_hex)


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}***{value[-3:]}"
