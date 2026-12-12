"""HS256 JSON Web Tokens using only the standard library."""

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Optional

ISSUER = "aiml-fake-news-detection"
AUDIENCE = "aiml-fake-news-api"
ALLOWED_ALGORITHMS = frozenset({"HS256"})  # pinned allowlist, never "none"
MAX_TOKEN_LENGTH = 4096
MAX_LIFETIME_SECONDS = 24 * 60 * 60  # hard cap however it was issued
CLOCK_SKEW_SECONDS = 60
_MAX_SUBJECT_ID = 9223372036854775807  # signed 64-bit (SQLite/Postgres)
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SUB_RE = re.compile(r"^[1-9][0-9]{0,18}$")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    """Strict base64url decode: rejects padding, whitespace and any"""
    if not text or not _B64URL_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("invalid base64url segment")
    return base64.b64decode(
        text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _is_int(value: Any) -> bool:
    # bool is a subclass of int; True/False are not valid timestamps.
    return isinstance(value, int) and not isinstance(value, bool)


def create_token(secret: str, user: dict[str, Any],
                 expiry_seconds: int = 3600,
                 now: Optional[int] = None) -> str:
    """Issue a signed token for a user dict with id/name/email."""
    issued = int(time.time()) if now is None else int(now)
    lifetime = int(expiry_seconds)
    if lifetime > MAX_LIFETIME_SECONDS:
        lifetime = MAX_LIFETIME_SECONDS
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": str(user["id"]),
        "name": user.get("name", ""),
        "email": user.get("email", ""),
        "iat": issued,
        "nbf": issued,
        "exp": issued + lifetime,
        "jti": secrets.token_hex(16),
    }
    signing_input = ".".join((
        _b64encode(json.dumps(header, separators=(",", ":")).encode()),
        _b64encode(json.dumps(payload, separators=(",", ":")).encode()),
    ))
    signature = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"),
        hashlib.sha256).digest()
    return signing_input + "." + _b64encode(signature)


def verify_token(secret: str, token: str,
                 now: Optional[int] = None) -> Optional[dict[str, Any]]:
    """Return the payload only if every check passes, else None."""
    if not secret or not isinstance(token, str):
        return None
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return None
    signing_input = parts[0] + "." + parts[1]
    try:
        supplied = _b64decode(parts[2])
        header_raw = _b64decode(parts[0])
        payload_raw = _b64decode(parts[1])
    except (ValueError, binascii.Error):
        return None
    if len(supplied) != hashlib.sha256().digest_size:
        return None
    expected = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"),
        hashlib.sha256).digest()
    if not hmac.compare_digest(expected, supplied):
        return None
    # Signature is valid; now the header/claims may be looked at.
    try:
        header = json.loads(header_raw)
        payload = json.loads(payload_raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None
    if set(header) - {"alg", "typ"}:
        return None  # no kid/jku/x5u/crit -- nothing to confuse key lookup
    if header.get("alg") not in ALLOWED_ALGORITHMS:
        return None
    if header.get("typ") != "JWT":
        return None
    if payload.get("iss") != ISSUER or payload.get("aud") != AUDIENCE:
        return None
    sub = payload.get("sub")
    if not isinstance(sub, str) or not _SUB_RE.match(sub):
        return None
    if int(sub) > _MAX_SUBJECT_ID:
        return None
    iat, nbf, exp = payload.get("iat"), payload.get("nbf"), payload.get("exp")
    if not (_is_int(iat) and _is_int(nbf) and _is_int(exp)):
        return None  # missing/float/string/bool timestamps are rejected
    if exp <= iat or exp - iat > MAX_LIFETIME_SECONDS:
        return None
    current = int(time.time()) if now is None else int(now)
    if current >= exp:
        return None  # expired
    if nbf > current + CLOCK_SKEW_SECONDS:
        return None  # not yet valid
    if iat > current + CLOCK_SKEW_SECONDS:
        return None  # issued in the future
    for field, limit in (("name", 100), ("email", 254)):
        value = payload.get(field, "")
        if not isinstance(value, str) or len(value) > limit:
            return None
    return payload
