# Beginner Example Projects

Every major feature of `rusty_alchemy` includes a standalone, heavily commented beginner project under [`examples/`](../examples/README.md). Each script runs with zero external setup required.

| # | Project | Concepts Covered |
| :--- | :--- | :--- |
| 01 | [01_quickstart_todo](../examples/01_quickstart_todo/README.md) | `Database`, `Model`, `Field`, CRUD (`save`, `get`, `find`, `delete`), `to_dict()`, zero `DetachedInstanceError` |
| 02 | [02_relationships_blog](../examples/02_relationships_blog/README.md) | 1-to-Many, Many-to-Many (`secondary=`), `joinedload`, `.include()`, `delete-orphan`, `association_proxy` |
| 03 | [03_queries_windows_and_ctes](../examples/03_queries_windows_and_ctes/README.md) | `select`, `join`, window functions (`.over()`), CTEs (`.cte()`), `aliased()`, SQLite `ON CONFLICT` upserts |
| 04 | [04_sqlalchemy_session_and_hybrids](../examples/04_sqlalchemy_session_and_hybrids/README.md) | `DeclarativeBase`, `Mapped`, `Session`, dirty tracking, `@hybrid_property`, `@event.listens_for` |
| 05 | [05_migrations_step_by_step](../examples/05_migrations_step_by_step/README.md) | `diff_schema()`, `Migrator`, `makemigrations()`, `upgrade()`, `current()`, `downgrade()` |
| 06 | [06_async_notes_app](../examples/06_async_notes_app/README.md) | `AsyncDatabase`, `asyncio.gather()` concurrency, `stream_scalars()`, `create_async_engine`, `AsyncSession` |
| 07 | [07_inheritance_and_composite_keys](../examples/07_inheritance_and_composite_keys/README.md) | Composite primary keys, Mixins, `@declared_attr`, STI & JTI inheritance, `MetaData.reflect` |
| 08 | [08_fastapi_web_api](../examples/08_fastapi_web_api/README.md) | FastAPI `session_dependency`, `paginate()`, `Page.to_dict()`, `model_dump()` |

## Run Locally

```bash
python examples/01_quickstart_todo/main.py
python examples/02_relationships_blog/main.py
python examples/03_queries_windows_and_ctes/main.py
python examples/04_sqlalchemy_session_and_hybrids/main.py
python examples/05_migrations_step_by_step/main.py
python examples/06_async_notes_app/main.py
python examples/07_inheritance_and_composite_keys/main.py
python examples/08_fastapi_web_api/main.py
```
