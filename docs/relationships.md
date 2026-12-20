# Relationships

Define one-to-many and many-to-one relationships using `relationship()` and `foreign_key=`.

```python
from __future__ import annotations
from rusty_alchemy import Database, Field, Model, relationship, select

class Author(Model):
    id: int | None = Field(primary_key=True, default=None)
    name: str
    articles: list["Article"] = relationship(back_populates="author")

class Article(Model):
    id: int | None = Field(primary_key=True, default=None)
    title: str
    author_id: int | None = Field(default=None, foreign_key="authors.id", ondelete="CASCADE")
    author: Author | None = relationship(back_populates="articles")
```

## Batched Eager Loading (`.include()`)

Avoid N+1 queries with `.include(...)` (or SQLAlchemy-style `.options(selectinload(...))`):

```python
authors = db.scalars(select(Author).include(Author.articles)).all()
```

This runs **2 queries total**:
1. `SELECT ... FROM authors`
2. `SELECT ... FROM articles WHERE author_id IN (?, ?, ...)`

Hydrated collections stay attached as plain Python lists/objects after `db.close()`.

## Lazy Loading & Closed-Database Safety

- Accessing `author.articles` while the `Database` is still open automatically loads and caches the related rows.
- Accessing an unloaded relationship after `db.close()` raises an explicit `OperationalError` reminding you to add `.include(...)`, rather than silently returning stale empty data.
