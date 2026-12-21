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

## Batched Eager Loading (`.include()`) & Single-Query `joinedload`

Avoid N+1 queries with `.include(...)` / `selectinload(...)` (batched `IN` queries, automatically chunked for large key sets) or single-query `LEFT OUTER JOIN` loading via `joinedload(...)`:

```python
# 2 batched queries (or nested multi-hop loading):
authors = db.scalars(
    select(Author).options(selectinload(Author.articles).selectinload(Article.tags))
).all()

# Single-query LEFT OUTER JOIN with deduplicated parent hydration:
authors = db.scalars(select(Author).options(joinedload(Author.articles))).all()
```

Hydrated collections stay attached as plain Python lists/objects after `db.close()`. Also use `rusty_alchemy.ext.associationproxy.association_proxy` to project attributes directly through association collections.

## Lazy Loading & Closed-Database Safety

- Accessing `author.articles` while the `Database` is still open automatically loads and caches the related rows.
- Accessing an unloaded relationship after `db.close()` raises an explicit `OperationalError` reminding you to add `.include(...)`, rather than silently returning stale empty data.

## Many-to-Many (`secondary=`)

Define association tables using `Table` (or a `Model` / table name) and wire `relationship(..., secondary=...)`:

```python
from rusty_alchemy import Column, ForeignKey, Integer, Mapped, Table, mapped_column, relationship

user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id"), primary_key=True),
    Column("role_id", Integer, ForeignKey("roles.id"), primary_key=True),
)

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    roles: Mapped[list["Role"]] = relationship(secondary=user_roles, back_populates="users")
```

Saving `user` syncs association table rows cleanly (adding new links and removing unlinked rows), and `.include(User.roles)` / `selectinload(User.roles)` loads many-to-many collections in batched queries.

## Cascade & Delete-Orphan (`cascade=`)

Pass `cascade="all, delete-orphan"` to delete child rows when they are removed from a parent's collection or when the parent itself is deleted:

```python
children: Mapped[list["Child"]] = relationship(
    back_populates="parent",
    cascade="all, delete-orphan",
)
```

## Hybrid Properties & Lifecycle Events

Use `rusty_alchemy.ext.hybrid` (`hybrid_property`, `hybrid_method`) for computed properties that evaluate both in Python and inside SQL `select(...).where(...)`, and `rusty_alchemy.event.listens_for(...)` to hook into `before_insert`, `after_insert`, `before_update`, `after_update`, `before_delete`, `after_delete`, `after_commit`, and `after_rollback`.

