import hashlib
import secrets
import uuid
from datetime import timedelta

import bcrypt
import jwt

from app.core.config import get_settings
from app.core.exceptions import UnauthenticatedError
from app.core.time import now

BCRYPT_ROUNDS = 12
_ALGORITHM = "HS256"
# bcrypt hash of a random throwaway value: verifying against it keeps the timing of
# "unknown email" close to "wrong password".
_DUMMY_HASH = bcrypt.hashpw(b"ordersense-dummy-password", bcrypt.gensalt(BCRYPT_ROUNDS))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time: always runs one bcrypt check, even when there is no user."""
    target = password_hash.encode() if password_hash else _DUMMY_HASH
    matched = bcrypt.checkpw(password.encode(), target)
    return matched and password_hash is not None


def create_access_token(user_id: int, role: str) -> tuple[str, int]:
    settings = get_settings()
    issued = now()
    ttl = timedelta(minutes=settings.access_token_ttl_min)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": issued,
        "exp": issued + ttl,
        "jti": uuid.uuid4().hex,
        "type": "access",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=_ALGORITHM), int(ttl.total_seconds())


def decode_access_token(token: str) -> dict:
    try:
        # Time claims are checked below against the app clock (core.time.now), so the whole domain uses
        # one notion of "now" and tests can freeze it.
        payload = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "exp", "type"], "verify_exp": False, "verify_iat": False},
        )
    except jwt.PyJWTError:
        raise UnauthenticatedError("Invalid or expired token") from None
    if payload.get("type") != "access":
        raise UnauthenticatedError("Invalid token type")
    if not isinstance(payload["exp"], int | float) or payload["exp"] <= now().timestamp():
        raise UnauthenticatedError("Invalid or expired token")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
