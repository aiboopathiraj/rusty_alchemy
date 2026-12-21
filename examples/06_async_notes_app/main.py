"""Beginner Example 06: AsyncDatabase, Concurrent Queries, Streaming, and AsyncSession."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from rusty_alchemy import DeclarativeBase, Mapped, MetaData, String, mapped_column, select
from rusty_alchemy.ext.asyncio import (
    AsyncAttrs,
    AsyncDatabase,
    async_sessionmaker,
    create_async_engine,
)


async def run_async(db_path: Path) -> None:
    class AsyncBase(AsyncAttrs, DeclarativeBase):
        metadata = MetaData()

    class Note(AsyncBase):
        __tablename__ = "notes"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(100))
        pinned: Mapped[bool] = mapped_column(default=False)

    url = f"sqlite:///{db_path}"

    # 1. Effortless AsyncDatabase API
    async with AsyncDatabase(url, pool_size=4) as db:
        await db.create_tables(Note)
        await db.save_all(
            [
                Note(title="Buy coffee", pinned=True),
                Note(title="Write async endpoint"),
                Note(title="Benchmark Rust pool", pinned=True),
            ]
        )

        # Run independent queries concurrently across the Rust connection pool
        pinned, total = await asyncio.gather(
            db.find(Note, pinned=True),
            db.count(Note),
        )
        print("Pinned titles:", [n.title for n in pinned], "| Total notes:", total)

        # Stream large result sets incrementally
        streamed_titles: list[str] = []
        async for note in await db.stream_scalars(select(Note).order_by(Note.id.asc())):
            streamed_titles.append(note.title)
        print("Streamed titles:", streamed_titles)

    # 2. SQLAlchemy 2.0 AsyncEngine + AsyncSession style
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    async with SessionLocal() as session:
        session.add(Note(title="Added via AsyncSession"))
        await session.commit()

        count_rows = await (await session.stream(select(Note.id))).all()
        print("AsyncSession total rows:", len(count_rows))
    await engine.dispose()


def main(work_dir: Path | None = None) -> None:
    if work_dir is None:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run_async(Path(tmp) / "notes.db"))
        return
    asyncio.run(run_async(work_dir / "notes.db"))


if __name__ == "__main__":
    main()
