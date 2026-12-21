# Roadmap

`rusty_alchemy` **1.0.0** is production-ready for SQLite, multi-dialect SQL/DDL compilation, ORM workflows, migrations, and async applications.

## Released Milestones (`0.1.0` → `1.0.0`)

### `0.1.0` & `0.2.0` — Core Engine, Declarative ORM & Async
- Rust (`PyO3` + bundled `rusqlite`) SQLite engine, `r2d2` connection pooling, savepoints, structural SQL cache, and direct Rust-to-Python hydration
- Declarative `Model` / `Field` + SQLAlchemy 2.0 `DeclarativeBase` / `Mapped` / `mapped_column` / `Session` / `sessionmaker`
- `ext.asyncio` (`create_async_engine`, `AsyncSession`, `async_sessionmaker`, `AsyncAttrs`, `AsyncDatabase`)

### `0.3.0` — Advanced SQL Core & Full ORM Power
- CTEs (`.cte()`, `.with_cte()`), window functions (`.over()`), SQLite `ON CONFLICT` upserts (`excluded`), and `aliased()`
- Many-to-many `relationship(..., secondary=...)`, `cascade="all, delete-orphan"`, `hybrid_property` / `hybrid_method`, and `event.listens_for`

### `0.4.0`–`1.0.0` — Migrations, Multi-Dialect, Deep ORM Graphs & Ecosystem
- **Schema Migrations & CLI (`rusty_alchemy.migrate`, `rusty-alchemy`)**: `Migrator`, `Op` (`alter_column` table rebuild), live schema diffing/autogenerate, `db.migrate()`, and CLI commands
- **Concurrent Async & Streaming (`ext.asyncio`)**: parallel pooled reads, `AsyncResultStream` (`stream`, `stream_scalars`, `partitions`), `run_sync` on `AsyncSession`, and `expire_on_commit`
- **Multi-Dialect Compiler & DBAPI2 Bridge**: `PostgreSQL` (`$1`, `ILIKE`, `SERIAL`, `JSONB`, `UUID`, `EXCLUDED`), `MySQL` (`` `ident` ``, `AUTO_INCREMENT`, `CONCAT`, `ON DUPLICATE KEY UPDATE`), dialect-scoped compile cache, and PEP 249 `ExternalEngine` driver support
- **Deep ORM & Introspection**: Composite primary keys, single-query `LEFT OUTER JOIN` `joinedload`, nested dotted `.include("a.b")`, Single-Table & Joined-Table Polymorphic Inheritance (`__mapper_args__`), Mixins & `@declared_attr`, `association_proxy`, and `MetaData.reflect` / `Table(..., autoload_with=...)`
- **Ecosystem & Stability**: `rusty_alchemy.ext.fastapi` (`Page`, `paginate`, `async_paginate`, sync/async FastAPI dependencies), `Model.model_dump(include_relationships=...)`, chunked `IN` loading (>500 IDs), multi-threaded WAL concurrency tests, and stable `1.0.0` release

## Post-`1.0.0` Ideas
- Optional native pure-Rust async PostgreSQL & MySQL wire backends behind Cargo feature flags (`sqlx` / `tokio`)
- Full Alembic `env.py` script migration importer and SQL Server / DuckDB dialect modules
