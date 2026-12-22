from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from payments.db import Base
from tests.conftest import AlembicConfigFactory, DatabaseFactory, run_alembic


def _schema_diff(conn: Connection) -> list[object]:
    return list(compare_metadata(MigrationContext.configure(conn), Base.metadata))


async def test_migrations_match_models_and_roll_back(
    database_factory: DatabaseFactory, alembic_config: AlembicConfigFactory
) -> None:
    url = await database_factory("payments_test_migrations")
    cfg = alembic_config(url)
    engine = create_async_engine(url)
    try:
        await run_alembic(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            diff = await conn.run_sync(_schema_diff)
            checks = set(
                (
                    await conn.execute(
                        text(
                            "SELECT conname FROM pg_constraint"
                            " WHERE conrelid = 'payments'::regclass AND contype = 'c'"
                        )
                    )
                ).scalars()
            )
            index_def = (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes"
                        " WHERE indexname = 'ix_outbox_unpublished'"
                    )
                )
            ).scalar_one()

        assert diff == [], f"models and migration differ: {diff}"
        assert checks == {
            "ck_payments_amount_positive",
            "ck_payments_currency_valid",
            "ck_payments_status_valid",
        }
        assert "WHERE (published_at IS NULL)" in index_def

        await run_alembic(command.downgrade, cfg, "base")

        async with engine.connect() as conn:
            tables = await conn.run_sync(lambda c: inspect(c).get_table_names())
        assert tables == ["alembic_version"]
    finally:
        await engine.dispose()
