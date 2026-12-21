# Schema Migrations & CLI (`rusty_alchemy.migrate`)

`rusty_alchemy` includes built-in Alembic-style schema inspection, autogenerate migration diffing, reversible `upgrade`/`downgrade` scripts, and zero-file `db.migrate()`.

## Instant Schema Sync (Development & Prototyping)

```python
from rusty_alchemy import Database

db = Database("sqlite:///app.db")
db.migrate()  # Inspects live tables/columns/indexes and applies missing additions safely
```

## Versioned Migration Files (`Migrator`)

```python
from rusty_alchemy import Database, Migrator

db = Database("sqlite:///app.db")
migrator = Migrator(db, migrations_dir="migrations")

# Autogenerate next numbered migration (0001_..., 0002_...) by diffing live schema vs MetaData
migrator.makemigrations("create users table")

migrator.upgrade()        # Apply all pending migrations ("head")
migrator.current()        # -> "0001"
migrator.downgrade("-1")  # Step back 1 revision cleanly inside a transaction
```

### Supported `Op` Operations

Inside generated `upgrade(op)` / `downgrade(op)` functions:
- `op.create_table(...)` / `op.drop_table(...)`
- `op.add_column(...)` / `op.drop_column(...)`
- `op.rename_column(...)`
- `op.alter_column(table, col, type_=..., nullable=..., server_default=..., new_column_name=...)` (safe SQLite transactional table rebuild preserving existing rows and indexes)
- `op.create_index(...)` / `op.drop_index(...)`
- `op.execute(sql, params=None)`

## CLI Usage

```bash
rusty-alchemy migrate --url sqlite:///app.db --dir migrations init
rusty-alchemy migrate --url sqlite:///app.db --dir migrations --models app.models revision -m "init schema"
rusty-alchemy migrate --url sqlite:///app.db --dir migrations upgrade
rusty-alchemy migrate --url sqlite:///app.db --dir migrations current
rusty-alchemy migrate --url sqlite:///app.db --dir migrations downgrade -1
```

You can also invoke the CLI via `python -m rusty_alchemy.migrate ...`.
