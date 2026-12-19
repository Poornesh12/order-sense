from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core import time as clock
from app.core.config import get_settings
from app.core.exceptions import UnauthenticatedError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)


def test_password_hash_roundtrip():
    hashed = hash_password("a-long-password")
    assert hashed != "a-long-password"
    assert verify_password("a-long-password", hashed)
    assert not verify_password("wrong-password", hashed)


def test_verify_without_hash_is_false():
    assert verify_password("anything", None) is False


def test_access_token_roundtrip():
    token, ttl = create_access_token(42, "manager")
    payload = decode_access_token(token)
    assert payload["sub"] == "42" and payload["role"] == "manager" and payload["type"] == "access"
    assert ttl == get_settings().access_token_ttl_min * 60


def test_expired_token_rejected():
    clock.freeze(datetime.now(UTC) - timedelta(hours=1))
    try:
        token, _ = create_access_token(1, "orderer")
    finally:
        clock.freeze(None)
    with pytest.raises(UnauthenticatedError):
        decode_access_token(token)


def test_wrong_signature_and_type_rejected():
    forged = jwt.encode({"sub": "1", "type": "access", "exp": 9999999999}, "x" * 40, algorithm="HS256")
    with pytest.raises(UnauthenticatedError):
        decode_access_token(forged)
    wrong_type = jwt.encode(
        {"sub": "1", "type": "refresh", "exp": 9999999999}, get_settings().jwt_secret, algorithm="HS256"
    )
    with pytest.raises(UnauthenticatedError):
        decode_access_token(wrong_type)


def test_refresh_tokens_are_random_and_hashed():
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b and len(a) >= 60
    assert hash_token(a) == hash_token(a) and len(hash_token(a)) == 64
