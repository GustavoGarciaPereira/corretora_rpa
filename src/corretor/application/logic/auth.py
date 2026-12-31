from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
PASSWORD_HASH_PREFIX = "scrypt"
MIN_OPERATOR_PASSWORD_LENGTH = 10
SESSION_TOKEN_VERSION = 1
SESSION_CLOCK_SKEW_SECONDS = 60


@dataclass(frozen=True)
class OperatorSession:
    username: str
    issued_at: int
    expires_at: int


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def check_operator_password_strength(password: str) -> str | None:
    """Retorna mensagem de erro ou None quando a senha atende ao mínimo."""
    if len(password) < MIN_OPERATOR_PASSWORD_LENGTH:
        return f"a senha deve ter pelo menos {MIN_OPERATOR_PASSWORD_LENGTH} caracteres"
    return None


def hash_password(password: str) -> str:
    if not password:
        raise ValueError("senha vazia")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return (
        f"{PASSWORD_HASH_PREFIX}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
        f"${_b64encode(salt)}${_b64encode(derived)}"
    )


def is_valid_password_hash(encoded: str | None) -> bool:
    if not encoded:
        return False
    parts = encoded.split("$")
    if len(parts) != 6 or parts[0] != PASSWORD_HASH_PREFIX:
        return False
    try:
        n, r, p = (int(part) for part in parts[1:4])
        salt = _b64decode(parts[4])
        derived = _b64decode(parts[5])
    except (ValueError, TypeError):
        return False
    if (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
        return False
    return len(salt) >= 8 and len(derived) == SCRYPT_DKLEN


def verify_password(password: str, encoded_hash: str) -> bool:
    if not password or not is_valid_password_hash(encoded_hash):
        return False
    parts = encoded_hash.split("$")
    salt = _b64decode(parts[4])
    expected = _b64decode(parts[5])
    try:
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=SCRYPT_DKLEN,
            maxmem=SCRYPT_MAXMEM,
        )
    except ValueError:
        return False
    return secrets.compare_digest(candidate, expected)


def credential_version(password_hash: str) -> str:
    """Identifica a senha atual para invalidar tokens antigos na troca de senha."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def verify_operator_credentials(
    username: str,
    password: str,
    expected_username: str,
    expected_password_hash: str,
) -> bool:
    username_ok = bool(expected_username) and secrets.compare_digest(
        username.strip().encode("utf-8"), expected_username.encode("utf-8")
    )
    password_ok = verify_password(password, expected_password_hash)
    return bool(username_ok and password_ok)


def _timestamp(now: datetime | None) -> int:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return int(current.timestamp())


def create_session_token(
    username: str,
    password_hash: str,
    session_secret: str,
    *,
    ttl_seconds: int,
    now: datetime | None = None,
) -> str:
    if not username or not session_secret:
        raise ValueError("usuário e segredo de sessão são obrigatórios")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds deve ser positivo")
    issued_at = _timestamp(now)
    payload = {
        "v": SESSION_TOKEN_VERSION,
        "sub": username,
        "iat": issued_at,
        "exp": issued_at + int(ttl_seconds),
        "cv": credential_version(password_hash),
    }
    raw_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded_payload = _b64encode(raw_payload)
    signature = hmac.new(
        session_secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{encoded_payload}.{_b64encode(signature)}"


def verify_session_token(
    token: str | None,
    session_secret: str,
    password_hash: str,
    expected_username: str,
    *,
    now: datetime | None = None,
) -> OperatorSession | None:
    if not token or len(token) > 2048 or not session_secret:
        return None
    parts = token.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    encoded_payload, encoded_signature = parts
    expected_signature = hmac.new(
        session_secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    try:
        supplied_signature = _b64decode(encoded_signature)
    except (ValueError, TypeError):
        return None
    if not secrets.compare_digest(expected_signature, supplied_signature):
        return None
    try:
        payload = json.loads(_b64decode(encoded_payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("v") != SESSION_TOKEN_VERSION:
        return None
    username = payload.get("sub")
    issued_at = payload.get("iat")
    expires_at = payload.get("exp")
    version = payload.get("cv")
    if not isinstance(username, str) or not isinstance(issued_at, int):
        return None
    if not isinstance(expires_at, int) or not isinstance(version, str):
        return None
    if not expected_username or not secrets.compare_digest(
        username.encode("utf-8"), expected_username.encode("utf-8")
    ):
        return None
    if not secrets.compare_digest(version, credential_version(password_hash)):
        return None
    current = _timestamp(now)
    if expires_at <= current:
        return None
    if issued_at > current + SESSION_CLOCK_SKEW_SECONDS:
        return None
    return OperatorSession(username=username, issued_at=issued_at, expires_at=expires_at)


__all__ = [
    "MIN_OPERATOR_PASSWORD_LENGTH",
    "OperatorSession",
    "check_operator_password_strength",
    "create_session_token",
    "credential_version",
    "hash_password",
    "is_valid_password_hash",
    "verify_operator_credentials",
    "verify_password",
    "verify_session_token",
]
