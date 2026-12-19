import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.core.config import Settings
from app.core.dependencies import CurrentUser
from app.core.logging import redact
from app.crud.scope import scope_to_routes
from app.models import Route


def user(route_ids, perms=("order:view",)):
    return CurrentUser(1, "a@b.c", "Ada Lovelace", "orderer", frozenset(perms), route_ids)


def compile_sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_can_and_first_name():
    u = user(frozenset({1}))
    assert u.can("order:view") and not u.can("order:place")
    assert u.first_name == "Ada"


def test_scope_adds_in_clause_for_non_admin():
    sql = compile_sql(scope_to_routes(select(Route), user(frozenset({3, 1})), Route.id))
    assert "routes.id IN (1, 3)" in sql


def test_scope_no_filter_for_admin():
    sql = compile_sql(scope_to_routes(select(Route), user(None), Route.id))
    assert "WHERE" not in sql


def test_scope_empty_routes_matches_nothing():
    sql = compile_sql(scope_to_routes(select(Route), user(frozenset()), Route.id))
    assert "false" in sql.lower()


def test_weak_secret_rejected_outside_local():
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(app_env="prod", database_url="postgresql+asyncpg://x/y", jwt_secret="short")
    Settings(app_env="local", database_url="postgresql+asyncpg://x/y", jwt_secret="short")


def test_missing_required_settings_named(monkeypatch):
    from app.core import config

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setattr(config.Settings, "model_config", {**config.Settings.model_config, "env_file": None})
    config.get_settings.cache_clear()
    try:
        with pytest.raises(config.ConfigError) as exc:
            config.get_settings()
        assert "DATABASE_URL" in str(exc.value) and "JWT_SECRET" in str(exc.value)
    finally:
        config.get_settings.cache_clear()


def test_redaction():
    line = 'login password="hunter2" Authorization: Bearer abc.def token=xyz'
    out = redact(line)
    assert "hunter2" not in out and "abc.def" not in out and "xyz" not in out
    assert "eyJ" not in redact("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.abcdefghijklmnop")
