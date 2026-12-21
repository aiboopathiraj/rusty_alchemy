from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    Session,
    mapped_column,
    relationship,
    select,
    sessionmaker,
)
from rusty_alchemy.ext.asyncio import (
    AsyncDatabase,
    async_sessionmaker,
    create_async_engine,
)
from rusty_alchemy.ext.fastapi import (
    async_db_dependency,
    async_paginate,
    async_session_dependency,
    db_dependency,
    paginate,
    session_dependency,
)


def test_fastapi_pagination_and_dependency_lifecycles() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Task(Base):
        __tablename__ = "tasks"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        done: Mapped[bool] = mapped_column(default=False)

    db = Database.memory()
    Base.metadata.create_all(db.engine)
    db.save_all([Task(title=f"Task {i}", done=(i % 2 == 0)) for i in range(1, 26)])

    page1 = db.paginate(Task, page=1, per_page=10)
    assert len(page1.items) == 10
    assert page1.total == 25 and page1.pages == 3
    assert page1.has_next is True and page1.has_prev is False

    page3 = paginate(db, select(Task).where(Task.done == True).order_by(Task.id.asc()), page=2, per_page=5)  # noqa: E712
    assert page3.total == 12 and page3.pages == 3
    assert [t.title for t in page3.items] == ["Task 12", "Task 14", "Task 16", "Task 18", "Task 20"]
    assert page3.to_dict()["page"] == 2

    t0 = page1.items[0]
    assert t0.model_dump()["title"] == "Task 1"

    # FastAPI sync dependency commits cleanly and rolls back on exception
    SessionLocal = sessionmaker(bind=db.engine)
    gen = session_dependency(SessionLocal)()
    sess = next(gen)
    sess.add(Task(title="Dep Task"))
    with pytest.raises(StopIteration):
        next(gen)
    assert db.find_one(Task, title="Dep Task") is not None

    gen_err = session_dependency(SessionLocal)()
    sess_err = next(gen_err)
    sess_err.add(Task(title="Rolled Back Dep"))
    with pytest.raises(ValueError):
        gen_err.throw(ValueError("abort request"))
    assert db.find_one(Task, title="Rolled Back Dep") is None

    db_gen = db_dependency(db)()
    tx_db = next(db_gen)
    assert isinstance(tx_db, Database)
    with pytest.raises(StopIteration):
        next(db_gen)
    db.close()


def test_async_fastapi_helpers(tmp_path: Path) -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Event(Base):
        __tablename__ = "events"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]

    db_file = tmp_path / "async_api.db"

    async def _run() -> None:
        async with AsyncDatabase(f"sqlite:///{db_file}") as adb:
            await adb.create_tables(Event)
            await adb.save_all([Event(name=f"E{i}") for i in range(15)])
            p = await adb.paginate(Event, page=2, per_page=6)
            assert len(p.items) == 6 and p.total == 15 and p.pages == 3

            async for tx_adb in async_db_dependency(adb)():
                await tx_adb.save(Event(name="TxEvent"))
            assert await adb.count(Event) == 16

        eng = create_async_engine(f"sqlite:///{db_file}")
        AsyncSessionLocal = async_sessionmaker(eng, expire_on_commit=False)
        async with AsyncSessionLocal() as session:
            p2 = await async_paginate(session, select(Event).order_by(Event.id.asc()), page=1, per_page=5)
            assert p2.total == 16 and len(p2.items) == 5

        dep = async_session_dependency(AsyncSessionLocal)()
        s = await anext(dep)
        s.add(Event(name="FastAPI Async"))
        with pytest.raises(StopAsyncIteration):
            await anext(dep)
        await eng.dispose()

    asyncio.run(_run())


def test_large_batch_in_chunking_and_multithread_wal_stress(tmp_path: Path) -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class ParentNode(Base):
        __tablename__ = "parent_nodes"
        id: Mapped[int] = mapped_column(primary_key=True)
        label: Mapped[str]
        children: Mapped[list[ChildNode]] = relationship(back_populates="parent")

    class ChildNode(Base):
        __tablename__ = "child_nodes"
        id: Mapped[int] = mapped_column(primary_key=True)
        value: Mapped[str]
        parent_id: Mapped[int | None] = mapped_column(default=None, foreign_key="parent_nodes.id")
        parent: Mapped[ParentNode | None] = relationship(back_populates="children")

    # 1. > 1,200 parent IDs exercises 3+ chunked IN queries in eager loading
    db = Database.memory()
    Base.metadata.create_all(db.engine)
    parents = [ParentNode(label=f"P{i}") for i in range(1205)]
    db.save_all(parents)
    children = [ChildNode(value=f"C{p.id}", parent_id=p.id) for p in parents]
    db.save_all(children)

    loaded = db.find(ParentNode, include=ParentNode.children, order_by=ParentNode.id.asc())
    assert len(loaded) == 1205
    assert loaded[0].children[0].value == "C1"
    assert loaded[-1].children[0].value == "C1205"
    db.close()

    # 2. 8-thread concurrent pooled WAL reads + writes
    wal_file = tmp_path / "wal_stress.db"
    wal_db = Database(f"sqlite:///{wal_file}", pool_size=8, max_overflow=8, wal_mode=True)
    Base.metadata.create_all(wal_db.engine)

    def _worker(tid: int) -> int:
        with Session(wal_db.engine) as s:
            for k in range(25):
                s.add(ParentNode(label=f"T{tid}-{k}"))
            s.commit()
        return wal_db.count(ParentNode)

    with ThreadPoolExecutor(max_workers=8) as pool:
        counts = list(pool.map(_worker, range(8)))

    assert max(counts) == 200
    assert wal_db.count(ParentNode) == 200
    wal_db.close()
