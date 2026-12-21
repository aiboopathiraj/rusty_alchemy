# rusty_alchemy

**An easier-than-SQLAlchemy, Rust-backed database toolkit and ORM for Python powered by PyO3.**

`rusty_alchemy` pairs a clean, zero-boilerplate Python Developer Experience (`Database`, `Model`, `Field`, type-annotated defaults, no `DetachedInstanceError`) with a Rust core (`rusqlite` bundled SQLite, structural SQL compile cache, GIL-released connection pool, single-pass batch writes, and direct Rust-to-Python model hydration).

---

## Why `rusty_alchemy`?

| Pain Point in SQLAlchemy | How `rusty_alchemy` Simplifies It |
| :--- | :--- |
| Boilerplate (`create_engine` + `DeclarativeBase` + `Session`) | Single `db = Database("sqlite:///app.db")` (or `Database.memory()`) + `db.create_tables()` |
| `session.execute(select(User)).all()` returns 1-tuples `[(User,)]` | `db.find(User, ...)` / `db.all(User)` / `db.get(User, 1)` return `User` objects directly |
| `DetachedInstanceError` after closing a session | Hydrated models store plain Python attributes—read them anywhere after `db.close()` |
| Manual `__init__`, `__repr__`, `to_dict()` on every model | Auto-generated typed `__init__`, `__repr__`, `to_dict()`, `from_dict()`, `model_copy()`, `==` |
| Verbose `mapped_column(String(50), nullable=False)` everywhere | Plain Python type hints (`name: str`, `bio: str \| None = None`, `age: int = 0`) + `Field(...)` |
| SQLite `PRAGMA foreign_keys = OFF` default | `PRAGMA foreign_keys = ON` and WAL mode enabled automatically |
| Slow Python ORM hydration & AST recompilation | Rust structural SQL cache + direct `hydrate_models()` into Python `__dict__` |

*Already using SQLAlchemy 2.0?* Drop-in aliases (`create_engine`, `DeclarativeBase`, `Mapped`, `mapped_column`, `Session`, `selectinload`) are included so you can migrate gradually.

---

## Quickstart

### Effortless Everyday Mode

```python
from rusty_alchemy import Database, Field, Model, relationship, select

class User(Model):
    id: int | None = Field(primary_key=True, default=None)
    name: str = Field(index=True)
    email: str = Field(unique=True)
    posts: list["Post"] = relationship(back_populates="author")

class Post(Model):
    id: int | None = Field(primary_key=True, default=None)
    title: str
    user_id: int | None = Field(default=None, foreign_key="users.id", ondelete="CASCADE")
    author: User | None = relationship(back_populates="posts")

with Database.memory() as db:
    db.create_tables()

    # Save parent + children in one transaction
    alice = db.save(
        User(
            name="Alice",
            email="alice@example.com",
            posts=[Post(title="Hello Rust"), Post(title="Fast ORM")],
        )
    )

    # 1-liner CRUD
    user = db.get(User, alice.id)
    matches = db.find(User, name="Alice")

    # Fluent SQL + batched eager loading (2 queries total, zero N+1)
    loaded = db.scalars(
        select(User).where(User.name == "Alice").include(User.posts)
    ).one()

print(loaded)            # User(id=1, name='Alice', email='alice@example.com')
print(loaded.to_dict())  # {'id': 1, 'name': 'Alice', 'email': 'alice@example.com'}
# Still readable after `db` is closed — no DetachedInstanceError!
print([p.title for p in loaded.posts])
```

### SQLAlchemy 2.0 Compatibility & Async Mode

```python
from rusty_alchemy import ForeignKey, String, create_engine, select
from rusty_alchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from rusty_alchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

class Base(DeclarativeBase):
    pass

class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(60))

# Sync
engine = create_engine("sqlite:///:memory:")
Base.metadata.create_all(engine)
SessionLocal = sessionmaker(engine)
with SessionLocal() as session:
    session.add(Account(owner="Alice"))
    session.commit()
    acc = session.scalars(select(Account).where(Account.owner == "Alice")).one()

# Async (supports sqlite+aiosqlite:// URLs out of the box)
async_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)
```

Available SQLAlchemy-compatible submodules: `rusty_alchemy.orm`, `rusty_alchemy.ext.asyncio`, `rusty_alchemy.ext.hybrid`, `rusty_alchemy.ext.associationproxy`, `rusty_alchemy.ext.fastapi`, `rusty_alchemy.migrate`, `rusty_alchemy.dialects`, `rusty_alchemy.event`, `rusty_alchemy.sql`, `rusty_alchemy.schema`, `rusty_alchemy.engine`, `rusty_alchemy.types`, and `rusty_alchemy.exc`.

---

## Measured Benchmarks (vs. SQLAlchemy 2.1.10)

Measured via [`benches/compare_sqlalchemy.py`](benches/compare_sqlalchemy.py) on SQLite (`:memory:`, 10,000 rows, Python 3.13.7, macOS x86_64, release build, median of 5 runs / 3 runs for the 1,000-query loop):

| Benchmark | SQLAlchemy 2.1.10 | `rusty_alchemy` 1.0.0 | Speedup |
| :--- | ---: | ---: | ---: |
| Core bulk insert (10,000 rows) | 33.93 ms | 18.21 ms | **1.86x** |
| Core `SELECT` fetch-all (10,000 tuples) | 33.77 ms | 10.85 ms | **3.11x** |
| ORM `scalars(select(User)).all()` (10,000 models) | 85.01 ms | 16.65 ms | **5.11x** |
| 1,000 repeated filtered queries (compile cache) | 295.04 ms | 42.42 ms | **6.96x** |

---

## Development & Testing

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install maturin pytest ruff sqlalchemy

# Build Rust extension
maturin develop --release

# Run Rust lints & tests
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test

# Run Python test suite & benchmark
pytest
python benches/compare_sqlalchemy.py
```

---

## Documentation

Full guides live in [`docs/`](docs/index.md), and runnable step-by-step projects live in [`examples/`](examples/README.md):
- [Beginner Example Projects](docs/examples.md)
- [Quickstart](docs/quickstart.md)
- [Models & Fields](docs/models-and-fields.md)
- [Queries & Expressions](docs/queries-and-expressions.md)
- [Relationships](docs/relationships.md)
- [Migrations & CLI](docs/migrations.md)
- [Multi-Dialect SQL](docs/dialects.md)
- [Transactions & Pooling](docs/transactions-and-pooling.md)
- [Async Support](docs/async.md)
- [FastAPI & Ecosystem](docs/ecosystem.md)
- [Migration from SQLAlchemy](docs/migration-from-sqlalchemy.md)
- [Architecture](docs/architecture.md)
- [Roadmap](docs/roadmap.md)

---

## Contributing & License

Contributions are very welcome! See [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [SECURITY.md](SECURITY.md).

Dual-licensed under either of:
- [MIT License](LICENSE-MIT)
- [Apache License, Version 2.0](LICENSE-APACHE)
