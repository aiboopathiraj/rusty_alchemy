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


def test_async_concurrent_pool_and_streaming(tmp_path) -> None:
    db_file = tmp_path / "async_concurrent.db"

    async def _run() -> None:
        async with AsyncDatabase(f"sqlite:///{db_file}", pool_size=4) as db:
            await db.create_tables(AsyncNote)
            await db.save_all(
                [AsyncNote(title=f"Item {i}", body=f"Body {i}") for i in range(10)]
            )

            # Concurrent non-transactional queries via asyncio.gather
            results = await asyncio.gather(
                db.find(AsyncNote, title="Item 0"),
                db.find(AsyncNote, title="Item 5"),
                db.count(AsyncNote),
            )
            assert results[0][0].body == "Body 0"
            assert results[1][0].body == "Body 5"
            assert results[2] == 10

            # Streaming async iterator & partitions
            streamed: list[str] = []
            async for note in await db.stream_scalars(
                select(AsyncNote).order_by(AsyncNote.id.asc())
            ):
                streamed.append(note.title)
            assert streamed == [f"Item {i}" for i in range(10)]

            batched: list[int] = []
            stream_res = await db.stream(select(AsyncNote.id).order_by(AsyncNote.id.asc()))
            async for chunk in stream_res.partitions(4):
                batched.append(len(chunk))
            assert batched == [4, 4, 2]

        async_engine = create_async_engine(f"sqlite:///{db_file}")
        SessionLocal = async_sessionmaker(async_engine, expire_on_commit=True)
        async with SessionLocal() as session:
            titles: list[str] = []
            async for row in await session.stream_scalars(
                select(AsyncNote).order_by(AsyncNote.id.asc())
            ):
                titles.append(row.title)
            assert len(titles) == 10
            await session.run_sync(lambda conn: conn.execute("SELECT 1"))
            await session.commit()
        await async_engine.dispose()

    asyncio.run(_run())
