# Architecture & Contributor Guide

`rusty_alchemy` is split into a **thin Python DX layer** (`python/rusty_alchemy/`) and a **Rust native core** (`src/`).

## Module Breakdown

- `src/dialect/`: `Dialect` trait for identifier quoting, parameter placeholders, and `RETURNING` support (`SqliteDialect` in v0.1).
- `src/schema/`: `MetaData`, `Table`, `Column`, `ForeignKey`, topological dependency sorting, and DDL generation (`ddl.rs`).
- `src/sql/`: AST (`ExprNode`, `Select`, `Insert`, `Update`, `Delete`), parameter-safe compiler (`compiler.rs`), and structural SQL template cache (`cache.rs`).
- `src/engine/`: URL parser (`url.rs`), thread-safe connection pool (`pool.rs`), GIL-released (`py.detach`) query/batch execution.
- `src/result.rs`: `Result`, `Row`, `ScalarResult`, `MappingResult`.
- `src/hydrator.rs`: Fast Rust-to-Python ORM instance allocation & direct `__dict__` population (`hydrate_models`), bypassing Python `__init__` and descriptor overhead on reads.
- `python/rusty_alchemy/`:
  - `model.py`: `Model`, `Field`, `Mapped`, `relationship`, non-data column descriptors.
  - `db.py`: `Database`, `ContextVar`-scoped `transaction()`, `save`, `save_all`, `get`, `find`, `include` eager loading.
  - `compat.py`: `DeclarativeBase`, `mapped_column`, `Session` with identity map & dirty tracking.

## Why It's Fast

1. **Structural compile cache:** Repeated queries with different bind values reuse compiled SQL strings in Rust without re-walking or re-formatting ASTs.
2. **GIL release:** Connection checkout, SQLite `prepare`, parameter binding, and stepping run inside `py.detach(...)`.
3. **Single-pass batch inserts:** `save_all()` and `execute(insert(t), rows)` extract Python data and step a single prepared statement inside Rust.
4. **Direct Rust hydration:** `hydrate_models` pre-interns `PyString` column names once and writes directly to Python `__dict__`.
