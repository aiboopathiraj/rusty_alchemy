# Roadmap

`rusty_alchemy` is developed iteratively to bring full SQLAlchemy 2.0 compatibility with Rust-backed execution speed and Python-first developer ergonomics.

## Completed Milestones

### `0.1.0` & `0.2.0` — Core Engine, Declarative ORM & Async
- Rust (`PyO3` + bundled `rusqlite`) SQLite engine, GIL-released connection pooling, and savepoints
- Structural SQL compile cache + direct Rust-to-Python ORM hydration (zero `DetachedInstanceError`)
- Declarative `Model` / `Field` and SQLAlchemy 2.0 `DeclarativeBase` / `Mapped` / `mapped_column` / `Session` / `sessionmaker`
- `ext.asyncio` (`create_async_engine`, `AsyncSession`, `async_sessionmaker`, `AsyncDatabase`)
- Full Core expressions (`select`, `insert`, `update`, `delete`, `join`, `outerjoin`, `union`, `scalar_subquery`, `exists`, `case`, `cast`, `returning`)

### `0.3.0` — Advanced SQL Core & Full ORM Power
- **CTEs:** `Select.cte(name)`, `.with_cte(...)`, implicit CTE discovery
- **Window functions:** `.over(partition_by=..., order_by=...)` across `func.*` and columns
- **SQLite Upserts:** `rusty_alchemy.dialects.sqlite.insert`, `.on_conflict_do_nothing()`, `.on_conflict_do_update()`, and `Insert.excluded` (single and batch)
- **Self-joins & Aliases:** `aliased(Model | Table, name=...)` preserving ORM hydration
- **Many-to-Many:** `relationship(..., secondary=...)` with batched `include()` / `selectinload()` and association row sync
- **Cascade Orphan Deletion:** `cascade="all, delete-orphan"` across `Database` and `Session`
- **Hybrid Attributes:** `rusty_alchemy.ext.hybrid` (`hybrid_property`, `hybrid_method`)
- **Lifecycle Events:** `rusty_alchemy.event` (`listens_for`, `listen`, `remove`, `contains`) for `before_insert`, `after_insert`, `before_update`, `after_update`, `before_delete`, `after_delete`, `after_commit`, and `after_rollback`

## Upcoming Milestones

### `0.4.0` — Schema Migrations & Native Async Driver
- Alembic-style schema inspection & autogenerate migration diffs (`rusty_alchemy.migrate`)
- Native async Rust driver / non-blocking Tokio SQLite & connection pool adapter

### `0.5.0` — Multi-Dialect Rust Backends (PostgreSQL & MySQL)
- Dialect compiler abstraction for PostgreSQL (`$1, $2`) and MySQL (`%s`)
- Native Rust `sqlx` / `tokio-postgres` backend plugins behind Cargo feature flags

### `0.6.0` — Deep ORM Graphs & Ecosystem Parity
- Single-query `joinedload` SQL emission, polymorphic / joined-table inheritance, and composite primary keys
- Plug-and-play FastAPI, Pydantic, and Litestar integration helpers
