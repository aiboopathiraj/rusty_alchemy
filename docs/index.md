# rusty_alchemy

`rusty_alchemy` is a **Python-DX-first**, **Rust-backed** alternative to SQLAlchemy.

It removes SQLAlchemy's daily ceremony (`DetachedInstanceError`, manual `__init__`/`__repr__`/`to_dict()`, `execute()` returning 1-tuples) while keeping expressive SQL power (`select`, joins, aggregates, transactions) and moving SQL compilation, caching, pooling, batch writes, and ORM hydration into Rust via PyO3.

## Why `rusty_alchemy`?

- **Zero boilerplate models:** Define models with standard Python type hints (`name: str`, `bio: str | None = None`, `age: int = 0`).
- **One entry point:** Use `Database("sqlite:///app.db")` or `Database.memory()` with `db.save()`, `db.save_all()`, `db.get()`, `db.find()`, and `db.delete()`.
- **No `DetachedInstanceError`:** Loaded models store plain Python attributes and remain readable after closing the database or transaction.
- **Safe by default:** Parameterized queries everywhere, identifier quoting in Rust, and SQLite `PRAGMA foreign_keys = ON` + WAL mode enabled automatically.
- **Rust performance:** Structural SQL compilation cache, GIL-released (`py.detach`) execution, single-pass batch inserts, and direct Rust-to-Python model hydration.
- **SQLAlchemy 2.0 compatibility:** Includes `create_engine`, `DeclarativeBase`, `Mapped[T]`, `mapped_column`, and `Session` when migrating existing code.
