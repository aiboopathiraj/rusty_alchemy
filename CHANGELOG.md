# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-21

### Added
- **CTEs (`WITH`):** `Select.cte(name)` (`CTE`) and `Select.with_cte(*ctes)` with automatic CTE discovery across `FROM`, `JOIN`, and expressions.
- **Window Functions:** `Expr.over(partition_by=..., order_by=...)` and `Column.over(...)` compiling to SQL `OVER (...)`.
- **SQLite Upserts:** `rusty_alchemy.dialects.sqlite.insert`, `Insert.excluded`, `.on_conflict_do_nothing()`, and `.on_conflict_do_update(index_elements=..., set_=..., where_=...)` for single and batch inserts.
- **Aliases & Self-Joins:** `aliased(Model | Table, name=...)` and `AliasedTable` preserving single-model ORM hydration.
- **SQL String Concatenation:** `Expr.concat()` and `Column.concat()` compiling to `||`.
- **Many-to-Many & Orphan Cascades:** `relationship(..., secondary=...)` with batched `include()` / `selectinload()` and association row sync, plus `cascade="all, delete-orphan"` across `Database` and `Session`.
- **Hybrid Attributes:** `rusty_alchemy.ext.hybrid` (`hybrid_property`, `hybrid_method`) usable in Python instances, `aliased()` queries, and SQL `WHERE` / `ORDER BY` expressions.
- **Lifecycle Hooks:** `rusty_alchemy.event` (`listens_for`, `listen`, `remove`, `contains`) supporting `before_insert`, `after_insert`, `before_update`, `after_update`, `before_delete`, `after_delete`, `after_commit`, and `after_rollback`.
- **Docs:** Added `docs/roadmap.md` and guides for CTEs, windows, upserts, M2M, cascades, hybrids, and events.

## [0.2.0] - 2026-12-20

### Added
- `rusty_alchemy.ext.asyncio`: `create_async_engine`, `AsyncEngine`, `AsyncConnection` (with `run_sync`), `AsyncSession`, `async_sessionmaker`, `AsyncAttrs`, and `AsyncDatabase`.
- SQLAlchemy submodule parity: `rusty_alchemy.sql`, `rusty_alchemy.schema`, `rusty_alchemy.engine` (`URL`, `make_url`), `rusty_alchemy.orm` (`sessionmaker`, `joinedload`, `subqueryload`, `orm.exc`).
- Additional Rust SQL expressions & schema features: `case()`, `cast()`, `distinct()`, `between()`, `exists()`, `null()`, `true()`, `false()`, `union()`, `union_all()`, `Select.scalar_subquery()`, `Select.exists()`, `in_(select(...))`, and `Index`.
- Additional types: `SmallInteger`, `Numeric`, `Date`, `Uuid`/`UUID` with Rust hydration, plus callable defaults (`default=uuid.uuid4`).
- `inspect()` support for `Engine`, `Database`, `Table`, `Model` classes, and instances.
- Enabled `pyo3/abi3-py310` for universal Python 3.10–3.14+ wheels.

## [0.1.0] - 2026-12-20

### Added
- Rust + PyO3 core engine with bundled SQLite (`rusqlite`), connection pooling, GIL-released execution, transactions, and savepoints.
- SQLAlchemy-style Core expression AST (`MetaData`, `Table`, `Column`, `ForeignKey`, `Index`, `select`, `insert`, `update`, `delete`, `func`, `and_`, `or_`, `not_`) with dialect compiler and structural SQL template cache.
- Python-first ORM (`Database`, `Model`, `Field`, `relationship`, `.include(...)`) with auto-generated `__init__`, `__repr__`, `to_dict()`, `from_dict()`, no `DetachedInstanceError`, and direct Rust-to-Python model hydration.
- SQLAlchemy 2.0 compatibility aliases (`create_engine`, `DeclarativeBase`, `Mapped`, `mapped_column`, `Session`).
- `.pyi` type stubs, `py.typed`, MkDocs documentation in `docs/`, test suites, and SQLAlchemy 2.0 benchmark script.
