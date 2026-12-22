import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from payments.config import Settings, get_settings
from payments.db import SessionFactory, create_async_db_engine, create_session_factory

ROOT = Path(__file__).resolve().parent.parent
TEST_DATABASE = "payments_test"
API_KEY = "test-api-key"

type DatabaseFactory = Callable[[str], Awaitable[str]]
type AlembicConfigFactory = Callable[[str], Config]


def make_alembic_config(database_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    return cfg


async def run_alembic(command_fn: Callable[..., None], cfg: Config, rev: str) -> None:
    await asyncio.to_thread(command_fn, cfg, rev)


async def count_rows(sessions: SessionFactory, model: type) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture(scope="session")
def alembic_config() -> AlembicConfigFactory:
    return make_alembic_config


@pytest.fixture(scope="session")
def database_factory() -> DatabaseFactory:
    base = make_url(get_settings().database_url)

    async def create(name: str) -> str:
        conn = await asyncpg.connect(
            user=base.username,
            password=base.password,
            host=base.host,
            port=base.port,
            database="postgres",
        )
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()
        return base.set(database=name).render_as_string(hide_password=False)

    return create


@pytest.fixture(scope="session")
async def database_url(database_factory: DatabaseFactory) -> str:
    url = await database_factory(TEST_DATABASE)
    await run_alembic(command.upgrade, make_alembic_config(url), "head")
    return url


@pytest.fixture(scope="session")
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_db_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def sessions(engine: AsyncEngine) -> SessionFactory:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE payments, outbox RESTART IDENTITY"))
    return create_session_factory(engine)


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(
        database_url=database_url,
        api_key=SecretStr(API_KEY),
        gateway_min_delay_s=0,
        gateway_max_delay_s=0,
    )
