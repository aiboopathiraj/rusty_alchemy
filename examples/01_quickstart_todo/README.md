# Example 01 — Quickstart Todo App

Learn the simplest possible workflow in `rusty_alchemy`:

- Defining a model using regular Python type hints (`str`, `bool`, `int | None`)
- Opening an in-memory database with `Database.memory()`
- Creating tables with `db.create_tables(Todo)`
- Inserting, reading (`get`, `find`, `all`), updating, and deleting records
- Reading attributes safely even **after** `db.close()` (no `DetachedInstanceError`)

## Run

```bash
python examples/01_quickstart_todo/main.py
```
