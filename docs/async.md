# Async Support (`ext.asyncio` & `AsyncDatabase`)

`rusty_alchemy` provides full async support mirroring `sqlalchemy.ext.asyncio`, plus an easy `AsyncDatabase` wrapper.

## SQLAlchemy `ext.asyncio` Compatibility

Both `sqlite+aiosqlite://...` and `sqlite://...` URLs work out of the box—Rust handles the SQLite driver internally and releases the Python GIL during every database call.

```python
import asyncio
from rusty_alchemy import String, select
from rusty_alchemy.ext.asyncio import (
    AsyncAttrs,
    async_sessionmaker,
    create_async_engine,
)
from rusty_alchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(AsyncAttrs, DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))

async def main() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    async with SessionLocal() as session:
        session.add(User(name="Alice"))
        await session.commit()

        user = (await session.scalars(select(User).where(User.name == "Alice"))).one()
        print(user)

    await engine.dispose()

asyncio.run(main())
```

## Effortless `AsyncDatabase`

```python
from rusty_alchemy import AsyncDatabase, Field, Model

class Note(Model):
    id: int | None = Field(primary_key=True, default=None)
    title: str

async def run() -> None:
    async with AsyncDatabase.memory() as db:
        await db.create_tables(Note)
        await db.save(Note(title="Fast async ORM"))
        notes = await db.find(Note, title="Fast async ORM")

## Concurrent Queries & Streaming (`stream`, `stream_scalars`)

Reads outside an active `transaction()` execute concurrently across the GIL-free Rust connection pool, and large query results can be streamed cleanly via `AsyncResultStream`:

```python
import asyncio

results = await asyncio.gather(
    db.find(Note, title="Alpha"),
    db.count(Note),
)

async for note in await db.stream_scalars(select(Note).order_by(Note.id)):
    print(note.title)

stream = await session.stream(select(Note.id))
async for chunk in stream.partitions(100):
    print(len(chunk))
```
