# Example 06 — Async Notes App (`AsyncDatabase` & `AsyncSession`)

Covers both async styles:

- **High-level `AsyncDatabase`**: `await db.save()`, `asyncio.gather()` concurrent pooled reads, transactional rollback, and `await db.stream_scalars(...)`
- **SQLAlchemy 2.0 `ext.asyncio`**: `create_async_engine("sqlite+aiosqlite:///...")`, `async_sessionmaker`, `AsyncSession`, and `await session.stream(...)`

## Run

```bash
python examples/06_async_notes_app/main.py
```
