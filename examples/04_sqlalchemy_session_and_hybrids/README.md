# Example 04 — SQLAlchemy Session, Hybrid Properties & Lifecycle Events

Great for developers migrating from SQLAlchemy 2.0:

- `DeclarativeBase`, `Mapped`, `mapped_column`, `sessionmaker`, and `Session`
- Automatic identity map & dirty tracking on `session.commit()`
- `@hybrid_property` usable both as a Python property (`user.full_name`) and in SQL `WHERE` clauses (`User.full_name == "Alice Smith"`)
- `@event.listens_for` hooks (`before_insert` auto-generating slugs, plus `after_commit`)

## Run

```bash
python examples/04_sqlalchemy_session_and_hybrids/main.py
```
