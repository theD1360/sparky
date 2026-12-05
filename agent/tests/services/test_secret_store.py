"""The JWT signing secret never falls back to a public default."""

import pytest
from jose import jwt

from services import secret_store
from services.secret_store import PUBLIC_DEFAULT_SECRETS, get_jwt_secret, reset_cache

GOOD = "k" * 48


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.setenv("SPARKY_DB_URL", f"sqlite:///{tmp_path / 'secrets.db'}")
    reset_cache()
    yield
    reset_cache()


def test_set_properly_is_used_as_is(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", GOOD)
    assert get_jwt_secret() == GOOD


def test_unset_generates_a_stable_secret():
    first = get_jwt_secret()
    assert len(first) >= 32
    assert first not in PUBLIC_DEFAULT_SECRETS
    assert get_jwt_secret() == first


def test_two_processes_share_the_generated_secret():
    first = get_jwt_secret()
    reset_cache()  # a fresh process: nothing cached, same database
    assert get_jwt_secret() == first


def test_first_writer_wins():
    a = secret_store._load_or_create("jwt_secret_key")
    b = secret_store._load_or_create("jwt_secret_key")
    assert a == b


@pytest.mark.parametrize("bad", sorted(PUBLIC_DEFAULT_SECRETS) + ["short", "  ", ""])
def test_public_default_short_or_blank_is_treated_as_unset(monkeypatch, bad):
    monkeypatch.setenv("JWT_SECRET_KEY", bad)
    secret = get_jwt_secret()
    assert secret != bad
    assert len(secret) >= 32


def test_token_signed_with_old_public_default_is_rejected():
    from services.auth_service import create_access_token, decode_token

    forged = jwt.encode(
        {"sub": "admin", "roles": ["admin"], "type": "access"},
        "your-secret-key-change-in-production",
        algorithm="HS256",
    )
    assert decode_token(forged) is None
    assert decode_token(create_access_token({"sub": "u"}))["sub"] == "u"


def test_unreachable_store_fails_closed(monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", "sqlite:////nonexistent-dir/x/y.db")
    monkeypatch.setattr(secret_store.time, "sleep", lambda _s: None)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        get_jwt_secret()
