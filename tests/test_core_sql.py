import pytest

from rusty_alchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    IntegrityError,
    MetaData,
    ProgrammingError,
    String,
    Table,
    and_,
    create_engine,
    delete,
    func,
    insert,
    not_,
    or_,
    select,
    text,
    update,
)


def _setup_schema(engine):
    md = MetaData()
    # Define posts BEFORE users intentionally to test topological FK ordering in create_all/drop_all
    posts = Table(
        "posts",
        md,
        Column("id", Integer, primary_key=True),
        Column("title", String(120), nullable=False),
        Column("likes", Integer, default=0),
        Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    users = Table(
        "users",
        md,
        Column("id", Integer, primary_key=True),
        Column("name", String(50), nullable=False, index=True),
        Column("email", String(100), unique=True, nullable=False),
        Column("score", Float, default=1.5),
        Column("active", Boolean, default=True),
        Column("bio", String(255), nullable=True),
    )
    md.create_all(engine)
    return md, users, posts


def test_ddl_topological_order_and_drop_all(memory_engine) -> None:
    md, users, posts = _setup_schema(memory_engine)
    memory_engine.execute(insert(users).values(name="Alice", email="a@example.com"))
    memory_engine.execute(insert(posts).values(title="First", user_id=1))

    # Foreign keys enabled -> invalid user_id fails
    with pytest.raises(IntegrityError):
        memory_engine.execute(insert(posts).values(title="Orphan", user_id=999))

    md.drop_all(memory_engine)
    with pytest.raises(ProgrammingError):
        memory_engine.execute(select(users))


def test_crud_expressions_operators_and_returning(memory_engine) -> None:
    _, users, _ = _setup_schema(memory_engine)

    inserted = memory_engine.execute(
        insert(users)
        .values(name="Alice", email="alice@example.com", score=9.5, bio=None)
        .returning(users.c.id, users.c.name)
    ).one()
    assert inserted.id == 1
    assert inserted.name == "Alice"

    memory_engine.execute(
        insert(users),
        [
            {"name": "Bob", "email": "bob@example.com", "score": 5.0, "active": False, "bio": "100% Rust"},
            {"name": "Charlie", "email": "charlie@example.com", "score": 8.0, "active": True, "bio": "Likes_SQL"},
        ],
    )

    # Filter operators, NULL handling, LIKE escape safety
    res = memory_engine.execute(
        select(users.c.name)
        .where(
            or_(
                users.c.bio.is_(None),
                and_(users.c.score >= 5.0, users.c.bio.contains("100%")),
            )
        )
        .order_by(users.c.name.asc())
    ).scalars().all()
    assert res == ["Alice", "Bob"]

    # ilike, startswith, endswith, between, in_, empty in_
    assert memory_engine.execute(
        select(users.c.name).where(users.c.name.ilike("cha%"))
    ).scalar_one() == "Charlie"

    assert memory_engine.execute(
        select(users.c.name).where(users.c.bio.contains("_SQL"))
    ).scalar_one() == "Charlie"

    assert memory_engine.execute(
        select(users.c.name).where(users.c.score.between(7.0, 10.0)).order_by(users.c.score.desc())
    ).scalars().all() == ["Alice", "Charlie"]

    assert memory_engine.execute(
        select(users.c.name).where(users.c.name.in_(["Bob", "Charlie"])).order_by(users.c.name)
    ).scalars().all() == ["Bob", "Charlie"]

    # Empty IN list compiles safely without SQL error
    assert memory_engine.execute(
        select(users.c.name).where(users.c.id.in_([]))
    ).all() == []
    assert len(
        memory_engine.execute(select(users.c.name).where(users.c.id.not_in([]))).all()
    ) == 3

    # Update & Delete with RETURNING
    updated = memory_engine.execute(
        update(users)
        .where(not_(users.c.active == 1))
        .values(score=users.c.score + 2.5)
        .returning(users.c.name, users.c.score)
    ).one()
    assert updated.name == "Bob"
    assert updated.score == pytest.approx(7.5)

    deleted_name = memory_engine.execute(
        delete(users).where(users.c.name == "Bob").returning(users.c.name)
    ).scalar_one()
    assert deleted_name == "Bob"


def test_joins_aggregates_and_pagination(memory_engine) -> None:
    _, users, posts = _setup_schema(memory_engine)
    memory_engine.execute(
        insert(users),
        [
            {"name": "Alice", "email": "a@test.com"},
            {"name": "Bob", "email": "b@test.com"},
        ],
    )
    memory_engine.execute(
        insert(posts),
        [
            {"title": "Post 1", "likes": 10, "user_id": 1},
            {"title": "Post 2", "likes": 20, "user_id": 1},
            {"title": "Post 3", "likes": 5, "user_id": 2},
        ],
    )

    # Auto-inferred JOIN ON via ForeignKey
    rows = memory_engine.execute(
        select(users.c.name, func.count(posts.c.id).label("post_count"), func.sum(posts.c.likes).label("total_likes"))
        .join(posts)
        .group_by(users.c.id, users.c.name)
        .having(func.count(posts.c.id) >= 1)
        .order_by(func.sum(posts.c.likes).desc())
    ).mappings().all()

    assert rows == [
        {"name": "Alice", "post_count": 2, "total_likes": 30},
        {"name": "Bob", "post_count": 1, "total_likes": 5},
    ]

    # Limit & Offset (including offset without limit)
    paged = memory_engine.execute(
        select(posts.c.title).order_by(posts.c.id.asc()).limit(1).offset(1)
    ).scalars().all()
    assert paged == ["Post 2"]

    offset_only = memory_engine.execute(
        select(posts.c.title).order_by(posts.c.id.asc()).offset(2)
    ).scalars().all()
    assert offset_only == ["Post 3"]


def test_compile_cache_and_sql_injection_safety(memory_engine) -> None:
    _, users, _ = _setup_schema(memory_engine)
    memory_engine.clear_compile_cache()

    evil = "Alice'; DROP TABLE users; --"
    memory_engine.execute(insert(users).values(name=evil, email="evil@test.com"))
    memory_engine.clear_compile_cache()

    for email in ["evil@test.com", "nobody@test.com", "evil@test.com"]:
        memory_engine.execute(select(users).where(users.c.email == email))

    hits, misses, entries = memory_engine.compile_cache_stats()
    assert hits == 2
    assert misses == 1
    assert entries == 1

    # Table still exists and evil string was stored literally
    found = memory_engine.execute(
        select(users.c.name).where(users.c.name == evil)
    ).scalar_one()
    assert found == evil
    assert memory_engine.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
