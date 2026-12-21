# `rusty_alchemy` Beginner Examples

Self-contained, runnable example projects showing every feature of `rusty_alchemy` in plain Python. Each example runs in isolation with zero external setup required.

## Example Index

| # | Folder | What You Will Learn |
| :--- | :--- | :--- |
| 01 | [01_quickstart_todo](01_quickstart_todo/README.md) | `Database`, `Model`, `Field`, CRUD (`save`, `get`, `find`, `delete`), `to_dict()`, zero `DetachedInstanceError` |
| 02 | [02_relationships_blog](02_relationships_blog/README.md) | One-to-many, many-to-many (`secondary=`), `.include()` / `joinedload()`, `delete-orphan`, `association_proxy` |
| 03 | [03_queries_windows_and_ctes](03_queries_windows_and_ctes/README.md) | `select`, `join`, `group_by`, window functions (`.over()`), CTEs (`.cte()`), `aliased()`, SQLite `ON CONFLICT` upserts |
| 04 | [04_sqlalchemy_session_and_hybrids](04_sqlalchemy_session_and_hybrids/README.md) | `DeclarativeBase`, `Mapped`, `Session`, dirty tracking, `@hybrid_property`, `@event.listens_for` lifecycle hooks |
| 05 | [05_migrations_step_by_step](05_migrations_step_by_step/README.md) | Instant `db.migrate()`, `diff_schema()`, versioned `Migrator` (`makemigrations`, `upgrade`, `downgrade`, `alter_column`) |
| 06 | [06_async_notes_app](06_async_notes_app/README.md) | `AsyncDatabase`, `create_async_engine`, `AsyncSession`, `asyncio.gather` concurrency, `stream_scalars()` |
| 07 | [07_inheritance_and_composite_keys](07_inheritance_and_composite_keys/README.md) | Composite primary keys, STI & JTI inheritance (`__mapper_args__`), Mixins, `@declared_attr`, `MetaData.reflect` |
| 08 | [08_fastapi_web_api](08_fastapi_web_api/README.md) | Pagination (`db.paginate`, `Page`), `model_dump()`, and FastAPI `session_dependency` / `db_dependency` |

## Running Any Example

```bash
python examples/01_quickstart_todo/main.py
```
