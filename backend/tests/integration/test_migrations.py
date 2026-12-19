from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

from alembic import command
from app.models import Base
from tests.integration.conftest import alembic_config, run_alembic


async def test_autogenerate_finds_no_differences(engine):
    async with engine.connect() as conn:
        diff = await conn.run_sync(
            lambda c: compare_metadata(
                MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata
            )
        )
    assert diff == []


ORDERER_PERMS_SQL = text(
    "SELECT p.code FROM permissions p "
    "JOIN role_permissions rp ON rp.permission_id = p.id "
    "JOIN roles r ON r.id = rp.role_id WHERE r.code = 'orderer' ORDER BY p.code"
)


async def test_reference_data_present(engine):
    async with engine.connect() as conn:
        roles = (await conn.execute(text("SELECT code FROM roles ORDER BY code"))).scalars().all()
        perms = (await conn.execute(ORDERER_PERMS_SQL)).scalars().all()
    assert roles == ["admin", "manager", "orderer"]
    assert perms == [
        "assistant:use",
        "catalog:view",
        "order:cancel",
        "order:edit",
        "order:place",
        "order:view",
    ]


async def test_round_trip_and_idempotent_upgrade(engine):
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    await run_alembic(engine, command.downgrade, "base")
    async with engine.connect() as conn:
        tables = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' "
                    "AND table_name <> 'alembic_version'"
                )
            )
        ).scalar()
    assert tables == 0
    await run_alembic(engine, command.upgrade, "head")
    await run_alembic(engine, command.upgrade, "head")  # second run is a no-op
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar() == head
