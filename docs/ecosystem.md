# FastAPI, Pydantic & Pagination Helpers (`rusty_alchemy.ext.fastapi`)

`rusty_alchemy.ext.fastapi` provides zero-dependency pagination and FastAPI/Litestar dependency factories alongside Pydantic-friendly model serialization.

## Pagination (`paginate` / `async_paginate`)

```python
from rusty_alchemy import Database, select
from rusty_alchemy.ext.fastapi import async_paginate, paginate

# Direct Database helper
page = db.paginate(User, page=1, per_page=20, active=True)
print(page.items, page.total, page.pages, page.has_next)

# Arbitrary filtered/ordered Select statement
page = paginate(db, select(User).where(User.age >= 18).order_by(User.id.asc()), page=2, per_page=10)
payload = page.to_dict(include_relationships=False)
```

## FastAPI / Litestar Dependency Factories

```python
from fastapi import Depends, FastAPI
from rusty_alchemy import Session, create_engine, sessionmaker
from rusty_alchemy.ext.fastapi import (
    async_db_dependency,
    async_session_dependency,
    db_dependency,
    session_dependency,
)

engine = create_engine("sqlite:///app.db")
SessionLocal = sessionmaker(bind=engine)
get_session = session_dependency(SessionLocal)  # auto-commits, rolls back on exception, closes

app = FastAPI()

@app.get("/users")
def list_users(session: Session = Depends(get_session)):
    return session.scalars(select(User)).all()
```

## Pydantic v2 Interop (`model_dump` & `from_attributes=True`)

- Loaded models expose plain Python attributes (scalar columns, `@hybrid_property`, loaded relationships, `association_proxy` lists), compatible with Pydantic `model_validate(user, from_attributes=True)` with no `DetachedInstanceError`.
- `user.model_dump(exclude_none=True, include_relationships=True)` mirrors Pydantic's serialization signature safely with built-in cycle detection.
