# Quickstart

## Installation (From Source)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install maturin
maturin develop --release
```

## 5-Minute Tour

```python
from rusty_alchemy import Database, Field, Model, relationship, select

class User(Model):
    id: int | None = Field(primary_key=True, default=None)
    name: str = Field(index=True)
    email: str = Field(unique=True)
    posts: list["Post"] = relationship(back_populates="author")

class Post(Model):
    id: int | None = Field(primary_key=True, default=None)
    title: str
    user_id: int | None = Field(default=None, foreign_key="users.id")
    author: User | None = relationship(back_populates="posts")

with Database.memory() as db:
    db.create_tables()

    # Create & cascade save
    alice = db.save(
        User(
            name="Alice",
            email="alice@example.com",
            posts=[Post(title="Hello Rust"), Post(title="Fast ORM")],
        )
    )

    # Simple 1-liner reads
    user = db.get(User, alice.id)
    matches = db.find(User, name="Alice")

    # Fluent SQL + batched eager loading
    loaded = db.scalars(
        select(User).where(User.name == "Alice").include(User.posts)
    ).one()
    print(loaded.to_dict())
    print([p.title for p in loaded.posts])
```
