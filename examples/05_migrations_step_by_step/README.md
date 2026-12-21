# Example 05 — Schema Migrations & `db.migrate()` Step by Step

Learn two ways to evolve database schemas safely without losing data:

1. **Instant Sync (`db.migrate()`)**: Great for quick local development — inspects live tables and adds missing tables/columns/indexes in one call.
2. **Versioned Migrations (`Migrator`)**: Generates numbered `0001_...`, `0002_...` files via `makemigrations()`, applies them with `upgrade()`, inspects `current()`, and rolls back with `downgrade()`.

## Run

```bash
python examples/05_migrations_step_by_step/main.py
```
