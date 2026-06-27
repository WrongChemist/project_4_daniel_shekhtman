"""
security.py
Password hashing and session token management.
Pre-hashes passwords with SHA-256 to avoid bcrypt's 72-byte limit.
"""

import hashlib
import base64
import bcrypt as _bcrypt

from passlib.hash import bcrypt
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)

# Signed cookie serializer
_serializer = URLSafeTimedSerializer(settings.app_secret_key)

_SESSION_SALT = "user-session"
_MAX_AGE = 60 * 60 * 24 * 7  # 7 days


def _prehash(plain: str) -> str:
    """
    SHA-256 hash the password and base64-encode the result.
    This produces a fixed 44-character ASCII string that is always
    under bcrypt's 72-byte limit, regardless of input length.
    Final [:72] truncation is a safety belt.
    """
    digest = hashlib.sha256(plain.encode("utf-8")).digest()
    encoded = base64.b64encode(digest).decode("ascii")
    return encoded[:72]


def hash_password(plain: str) -> str:
    prehashed = _prehash(plain).encode("utf-8")
    salt = _bcrypt.gensalt(rounds=12)
    return _bcrypt.hashpw(prehashed, salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    prehashed = _prehash(plain).encode("utf-8")
    return _bcrypt.checkpw(prehashed, hashed.encode("utf-8"))


def create_session_token(user_id: int) -> str:
    """Create a signed token encoding the user id."""
    return _serializer.dumps({"uid": user_id}, salt=_SESSION_SALT)


def decode_session_token(token: str) -> int | None:
    """Return user_id or None if the token is invalid or expired."""
    try:
        data = _serializer.loads(token, salt=_SESSION_SALT, max_age=_MAX_AGE)
        return data.get("uid")
    except (BadSignature, SignatureExpired):
        log.warning("Invalid or expired session token")
        return None
