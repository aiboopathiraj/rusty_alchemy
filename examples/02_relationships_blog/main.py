"""Beginner Example 02: Relationships, Eager Loading, Cascades, and association_proxy."""

from __future__ import annotations

from rusty_alchemy import (
    Column,
    Database,
    DeclarativeBase,
    ForeignKey,
    Integer,
    Mapped,
    MetaData,
    Table,
    joinedload,
    mapped_column,
    relationship,
    select,
)
from rusty_alchemy.ext.associationproxy import association_proxy


def main() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    article_tags = Table(
        "article_tags",
        Base.metadata,
        Column("article_id", Integer, ForeignKey("articles.id"), primary_key=True),
        Column("tag_id", Integer, ForeignKey("tags.id"), primary_key=True),
    )

    class Tag(Base):
        __tablename__ = "tags"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(unique=True)
        articles: Mapped[list[Article]] = relationship(
            secondary=article_tags, back_populates="tags"
        )

    class Author(Base):
        __tablename__ = "authors"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        articles: Mapped[list[Article]] = relationship(
            back_populates="author",
            cascade="all, delete-orphan",
        )

    class Article(Base):
        __tablename__ = "articles"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        author_id: Mapped[int | None] = mapped_column(default=None, foreign_key="authors.id")
        author: Mapped[Author | None] = relationship(back_populates="articles")
        tags: Mapped[list[Tag]] = relationship(secondary=article_tags, back_populates="articles")
        # Read/write tag names like ["python", "rust"] instead of Tag objects
        tag_names = association_proxy("tags", "name", creator=lambda name: Tag(name=name))

    with Database.memory() as db:
        Base.metadata.create_all(db.engine)

        # Save parent + child articles + M2M tags in one transaction
        alice = db.save(
            Author(
                name="Alice",
                articles=[
                    Article(title="Intro to Rust ORM", tag_names=["rust", "python"]),
                    Article(title="Async Queries", tag_names=["async"]),
                ],
            )
        )
        print("Saved author:", alice.name, "with", len(alice.articles), "articles")

        # Single-query LEFT OUTER JOIN eager load
        authors = db.scalars(
            select(Author).options(joinedload(Author.articles))
        ).all()
        print("Joined-loaded titles:", [a.title for a in authors[0].articles])

        # Load articles + M2M tags in 2 batched queries using .include()
        articles = db.find(Article, include=Article.tags, order_by=Article.id.asc())
        print("First article tag names:", list(articles[0].tag_names))

        # Remove an article from author.articles -> delete-orphan deletes it from DB
        authors[0].articles = [authors[0].articles[0]]
        db.save(authors[0])
        print("Articles left after orphan delete:", db.count(Article))


if __name__ == "__main__":
    main()
