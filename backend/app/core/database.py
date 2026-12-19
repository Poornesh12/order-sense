from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


class DatabaseSessionManager:
    """Owns one engine and its session factory."""

    def __init__(self, url: str, application_name: str, **engine_kwargs):
        kwargs = {"pool_size": 5, "max_overflow": 10, "pool_pre_ping": True, "pool_recycle": 1800}
        kwargs.update(engine_kwargs)
        self.engine: AsyncEngine = create_async_engine(
            url, connect_args={"server_settings": {"application_name": application_name}}, **kwargs
        )
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        session = self.sessionmaker()
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def close(self) -> None:
        await self.engine.dispose()


_writer: DatabaseSessionManager | None = None
_reader: DatabaseSessionManager | None = None


def init_db(application_name: str = "ordersense-api") -> None:
    global _writer, _reader
    settings = get_settings()
    if _writer is None:
        _writer = DatabaseSessionManager(settings.database_url, application_name)
    if _reader is None:
        _reader = DatabaseSessionManager(settings.reader_url, f"{application_name}-reader")


def writer() -> DatabaseSessionManager:
    if _writer is None:
        init_db()
    assert _writer is not None
    return _writer


def reader() -> DatabaseSessionManager:
    if _reader is None:
        init_db()
    assert _reader is not None
    return _reader


async def close_db() -> None:
    global _writer, _reader
    for manager in (_writer, _reader):
        if manager is not None:
            await manager.close()
    _writer = _reader = None


async def get_db_session() -> AsyncIterator[AsyncSession]:
    async with writer().session() as session:
        yield session


async def get_read_db_session() -> AsyncIterator[AsyncSession]:
    async with reader().session() as session:
        yield session


DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ReadDBSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]


@asynccontextmanager
async def transaction(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """The one way services open a unit of work: commits on success, rolls back on any error.

    Works whether or not the session has already auto-begun (e.g. after a read in a router).
    """
    if session.in_transaction():
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
    else:
        async with session.begin():
            yield session
