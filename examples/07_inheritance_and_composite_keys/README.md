# Example 07 — Composite Keys, Polymorphic Inheritance, Mixins & Reflection

Explores advanced modeling features step by step:

- **Composite Primary Keys**: Multiple `primary_key=True` fields (`db.get(Model, (k1, k2))`)
- **Mixins & `@declared_attr`**: Reuse shared columns across models cleanly
- **Single-Table Inheritance**: Shared table hydrated directly into `Staff` / `Manager`
- **Joined-Table Inheritance**: Parent + child tables joined automatically (`Vehicle` / `Car`)
- **Schema Reflection**: Read existing SQLite tables dynamically with `MetaData.reflect`

## Run

```bash
python examples/07_inheritance_and_composite_keys/main.py
```
