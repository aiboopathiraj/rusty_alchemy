from __future__ import annotations

import pytest
from rusty_alchemy import (
    Database,
    Field,
    Model,
    OperationalError,
    relationship,
    select,
    selectinload,
)


class Author(Model):
    __tablename__ = "rel_authors"

    id: int | None = Field(primary_key=True, default=None)
    name: str
    articles: list[Article] = relationship(back_populates="author")


class Article(Model):
    __tablename__ = "rel_articles"

    id: int | None = Field(primary_key=True, default=None)
    title: str
    author_id: int | None = Field(default=None, foreign_key="rel_authors.id", ondelete="CASCADE")
    author: Author | None = relationship(back_populates="articles")


def test_cascade_save_and_include_eager_loading() -> None:
    db = Database.memory()
    db.create_tables(Author, Article)

    alice = db.save(
        Author(
            name="Alice",
            articles=[Article(title="Rust 101"), Article(title="PyO3 Speed")],
        )
    )
    bob = db.save(Author(name="Bob", articles=[Article(title="SQLite Tips")]))
    assert alice.id is not None and bob.id is not None

    # Eager load with .include(...)
    authors = db.scalars(
        select(Author).include(Author.articles).order_by(Author.id.asc())
    ).all()
    assert len(authors) == 2
    assert [a.title for a in authors[0].articles] == ["Rust 101", "PyO3 Speed"]
    assert authors[0].articles[0].author.name == "Alice"
    assert [a.title for a in authors[1].articles] == ["SQLite Tips"]

    # Also test SQLAlchemy-style .options(selectinload(...)) and reverse many-to-one include
    articles = db.scalars(
        select(Article).options(selectinload(Article.author)).order_by(Article.id.asc())
    ).all()
    assert [a.author.name for a in articles] == ["Alice", "Alice", "Bob"]

    db.close()

    # Eager-loaded relationships stay completely accessible after db.close()
    assert authors[0].articles[1].title == "PyO3 Speed"
    assert articles[2].author.name == "Bob"


def test_lazy_load_open_vs_closed_db() -> None:
    db = Database.memory()
    db.create_tables(Author, Article)
    author = db.save(Author(name="LazyUser", articles=[Article(title="Loaded Lazily")]))

    fresh = db.get(Author, author.id)
    assert fresh is not None
    # Lazy load works seamlessly while db is open
    assert [a.title for a in fresh.articles] == ["Loaded Lazily"]

    # Unloaded instance after db.close() raises a clear actionable OperationalError
    fresh_unloaded = db.get(Author, author.id)
    db.close()
    with pytest.raises(OperationalError, match="include"):
        _ = fresh_unloaded.articles
