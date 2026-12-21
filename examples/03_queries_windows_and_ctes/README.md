# Example 03 — Queries, Window Functions, CTEs, Self-Joins & Upserts

Demonstrates expressive SQL Core features compiled to parameterized SQL in Rust:

- Filtered `select()`, `group_by()`, and aggregates (`func.count`, `func.avg`)
- Common Table Expressions (`WITH ...`) using `.cte("name")`
- Window functions (`.over(partition_by=..., order_by=...)`)
- Self-joins with `aliased(Employee, name="mgr")`
- Atomic SQLite upserts (`dialects.sqlite.insert(...).on_conflict_do_update(...)`)

## Run

```bash
python examples/03_queries_windows_and_ctes/main.py
```
