from __future__ import annotations

import asyncio

import pytest
from rusty_alchemy import Database, String, select
from rusty_alchemy.ext.asyncio import (
    AsyncAttrs,
    AsyncDatabase,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from rusty_alchemy.orm import DeclarativeBase, Mapped, mapped_column


class AsyncBase(AsyncAttrs, DeclarativeBase):
    pass


class AsyncNote(AsyncBase):
    __tablename__ = "async_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    body: Mapped[str]


def test_async_engine_session_and_run_sync() -> None:
    async def _run() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        assert engine.dialect_name == "sqlite"

        async with engine.begin() as conn:
            await conn.run_sync(AsyncBase.metadata.create_all)

        SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
        async with SessionLocal() as session:
            assert isinstance(session, AsyncSession)
            session.add(AsyncNote(title="Async", body="Hello PyO3"))
            await session.commit()

        async with SessionLocal() as session:
            note = (await session.scalars(select(AsyncNote).where(AsyncNote.title == "Async"))).one()
            assert note.body == "Hello PyO3"

            async with session.begin_nested():
                note.body = "Updated"
                await session.flush()

            await session.commit()

        async with SessionLocal() as session:
            refreshed = await session.get(AsyncNote, 1)
            assert refreshed is not None
            assert refreshed.body == "Updated"
            await session.delete(refreshed)
            await session.commit()
            assert await session.get(AsyncNote, 1) is None

        await engine.dispose()

    asyncio.run(_run())


def test_async_database_dx_and_rollback() -> None:
    async def _run() -> None:
        async with AsyncDatabase.memory() as db:
            await db.create_tables(AsyncNote)
            saved = await db.save(AsyncNote(title="First", body="Easy async"))
            assert saved.id == 1

            found = await db.find(AsyncNote, title="First")
            assert len(found) == 1
            assert found[0].body == "Easy async"

            with pytest.raises(RuntimeError):
                async with db.transaction():
                    await db.save(AsyncNote(title="Temp", body="Should rollback"))
                    raise RuntimeError("boom")

            assert await db.count(AsyncNote) == 1
            # Works identically alongside sync Database type import
            assert Database is not None

    asyncio.run(_run())
