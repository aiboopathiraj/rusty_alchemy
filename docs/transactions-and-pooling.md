# Transactions & Connection Pooling

## Context-Scoped Transactions (`db.transaction()`)

All `db.*` operations inside a `with db.transaction():` block automatically share the same connection and transaction—even across helper function calls—using Python `contextvars`. Nested `with db.transaction():` blocks automatically use SQL savepoints.

```python
with db.transaction():
    alice = db.save(User(name="Alice", email="a@example.com"))
    with db.transaction():  # Nested savepoint
        db.save(Post(title="Draft", user_id=alice.id))
    # Commits on clean exit; rolls back automatically on any exception
```

## Core Connection & Engine Transactions

```python
engine = create_engine("sqlite:///app.db", pool_size=8, max_overflow=16, wal_mode=True)

with engine.begin() as conn:
    sp = conn.begin_nested()
    conn.execute("INSERT INTO logs (msg) VALUES (?)", ("temp",))
    conn.rollback_savepoint(sp)
    conn.execute("INSERT INTO logs (msg) VALUES (?)", ("committed",))
```

## Pool Behavior
- **`:memory:` URLs:** Share one coordinated connection across checkouts so tables and data persist across `connect()` calls.
- **File URLs:** Managed by a thread-safe `parking_lot` + `Condvar` connection pool (`pool_size`, `max_overflow`) with `PRAGMA foreign_keys = ON`, `busy_timeout = 5000`, and `WAL` journal mode enabled by default. Any uncommitted transaction on a returned connection is rolled back automatically.
