from __future__ import annotations

import pytest
from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    Session,
    String,
    Table,
    declared_attr,
    inspect,
    joinedload,
    mapped_column,
    relationship,
    select,
    selectinload,
)
from rusty_alchemy.ext.associationproxy import association_proxy


def test_composite_primary_keys_crud_and_session() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Membership(Base):
        __tablename__ = "memberships"
        user_id: Mapped[int] = mapped_column(primary_key=True)
        org_id: Mapped[int] = mapped_column(primary_key=True)
        role: Mapped[str] = mapped_column(default="member")

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    with pytest.raises(TypeError, match="missing required argument"):
        Membership(user_id=1)  # type: ignore[call-arg]

    m1 = db.save(Membership(user_id=1, org_id=10, role="owner"))
    m2 = db.save(Membership(user_id=1, org_id=20, role="viewer"))
    assert m1.role == "owner" and m2.role == "viewer"

    fetched = db.get(Membership, (1, 10))
    assert fetched is not None and fetched.role == "owner"
    fetched_dict = db.get(Membership, {"user_id": 1, "org_id": 20})
    assert fetched_dict is not None and fetched_dict.role == "viewer"

    fetched.role = "admin"
    db.save(fetched)
    assert db.get(Membership, (1, 10)).role == "admin"  # type: ignore[union-attr]

    # Session identity map + dirty update + delete using composite PK
    with Session(db.engine) as session:
        s1 = session.get(Membership, (1, 10))
        s2 = session.get(Membership, {"user_id": 1, "org_id": 10})
        assert s1 is s2 and s1 is not None
        assert len(inspect(s1).identity) == 2
        s1.role = "superadmin"
        session.commit()

    assert db.get(Membership, (1, 10)).role == "superadmin"  # type: ignore[union-attr]
    assert db.delete(db.get(Membership, (1, 20))) == 1  # type: ignore[arg-type]
    assert db.count(Membership) == 1
    db.close()


def test_single_query_joinedload_and_nested_selectinload() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Blog(Base):
        __tablename__ = "blogs"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        articles: Mapped[list[BlogPost]] = relationship(back_populates="blog")

    class BlogPost(Base):
        __tablename__ = "blog_posts"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        blog_id: Mapped[int | None] = mapped_column(default=None, foreign_key="blogs.id")
        blog: Mapped[Blog | None] = relationship(back_populates="articles")
        tags: Mapped[list[PostTag]] = relationship(back_populates="post")

    class PostTag(Base):
        __tablename__ = "post_tags"
        id: Mapped[int] = mapped_column(primary_key=True)
        label: Mapped[str]
        post_id: Mapped[int | None] = mapped_column(default=None, foreign_key="blog_posts.id")
        post: Mapped[BlogPost | None] = relationship(back_populates="tags")

    db = Database.memory()
    Base.metadata.create_all(db.engine)
    b1 = Blog(
        name="Systems",
        articles=[
            BlogPost(title="PyO3", tags=[PostTag(label="rust"), PostTag(label="ffi")]),
            BlogPost(title="SQLite", tags=[PostTag(label="db")]),
        ],
    )
    b2 = Blog(name="Empty")
    db.save_all([b1, b2])

    # Clear compile cache to verify joinedload runs strictly 1 query for Blog + articles
    db.engine.clear_compile_cache()
    blogs = db.scalars(
        select(Blog).options(joinedload(Blog.articles)).order_by(Blog.id.asc())
    ).all()
    _hits, misses, _entries = db.engine.compile_cache_stats()
    assert misses == 1
    assert [b.name for b in blogs] == ["Systems", "Empty"]
    assert [a.title for a in blogs[0].articles] == ["PyO3", "SQLite"]
    assert blogs[1].articles == []

    # Nested 2-hop eager loading via chained selectinload & string path
    nested = db.scalars(
        select(Blog)
        .options(selectinload(Blog.articles).selectinload(BlogPost.tags))
        .order_by(Blog.id.asc())
    ).all()
    assert [t.label for t in nested[0].articles[0].tags] == ["rust", "ffi"]
    assert [t.label for t in nested[0].articles[1].tags] == ["db"]
    assert nested[0].to_dict(include_relationships=True)["articles"][0]["tags"][0]["label"] == "rust"
    db.close()


def test_polymorphic_single_table_and_joined_table_inheritance() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    # Single-Table Inheritance
    class Staff(Base):
        __tablename__ = "staff"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        kind: Mapped[str]
        __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "staff"}

    class Manager(Staff):
        department: Mapped[str | None] = mapped_column(default=None, nullable=True)
        __mapper_args__ = {"polymorphic_identity": "manager"}

    class Intern(Staff):
        school: Mapped[str | None] = mapped_column(default=None, nullable=True)
        __mapper_args__ = {"polymorphic_identity": "intern"}

    # Joined-Table Inheritance
    class Vehicle(Base):
        __tablename__ = "vehicles"
        id: Mapped[int] = mapped_column(primary_key=True)
        make: Mapped[str]
        vtype: Mapped[str]
        __mapper_args__ = {"polymorphic_on": "vtype", "polymorphic_identity": "vehicle"}

    class Car(Vehicle):
        __tablename__ = "cars"
        id: Mapped[int] = mapped_column(primary_key=True, foreign_key="vehicles.id")
        doors: Mapped[int] = mapped_column(default=4)
        __mapper_args__ = {"polymorphic_identity": "car"}

    class Truck(Vehicle):
        __tablename__ = "trucks"
        id: Mapped[int] = mapped_column(primary_key=True, foreign_key="vehicles.id")
        payload_tons: Mapped[int] = mapped_column(default=5)
        __mapper_args__ = {"polymorphic_identity": "truck"}

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    # Verify STI save, base polymorphic hydration, and subclass filter
    db.save_all(
        [
            Staff(name="Sam"),
            Manager(name="Dana", department="Platform"),
            Intern(name="Eli", school="MIT"),
        ]
    )
    everyone = db.scalars(select(Staff).order_by(Staff.id.asc())).all()
    assert [type(x) for x in everyone] == [Staff, Manager, Intern]
    assert everyone[1].department == "Platform"
    assert everyone[2].school == "MIT"

    only_managers = db.scalars(select(Manager)).all()
    assert len(only_managers) == 1 and isinstance(only_managers[0], Manager)

    # Verify JTI multi-table save, query, update, and delete
    c1 = db.save(Car(make="Toyota", doors=2))
    t1 = db.save(Truck(make="Volvo", payload_tons=12))
    assert c1.id is not None and t1.id is not None

    fleet = db.scalars(select(Vehicle).order_by(Vehicle.id.asc())).all()
    assert [type(v) for v in fleet] == [Car, Truck]
    assert fleet[0].doors == 2 and fleet[1].payload_tons == 12

    cars = db.scalars(select(Car)).all()
    assert len(cars) == 1 and cars[0].make == "Toyota" and cars[0].doors == 2

    c1.make = "Lexus"
    c1.doors = 4
    db.save(c1)
    reloaded_car = db.get(Car, c1.id)
    assert reloaded_car is not None and reloaded_car.make == "Lexus" and reloaded_car.doors == 4

    assert db.delete(c1) == 1
    assert db.count(Car) == 0
    assert db.count(Vehicle) == 1
    db.close()


def test_mixins_declared_attr_association_proxy_and_reflection() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class AuditMixin:
        created_by: Mapped[str] = mapped_column(default="system")

        @declared_attr
        def rev(cls):
            return mapped_column(default=1)

    class KeywordLink(Base):
        __tablename__ = "keyword_links"
        id: Mapped[int] = mapped_column(primary_key=True)
        doc_id: Mapped[int | None] = mapped_column(default=None, foreign_key="docs.id")
        word: Mapped[str]
        doc: Mapped[Doc | None] = relationship(back_populates="kw_links")

    class Doc(AuditMixin, Base):
        @declared_attr.directive
        def __tablename__(cls):
            return "docs"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(80))
        kw_links: Mapped[list[KeywordLink]] = relationship(
            back_populates="doc", cascade="all, delete-orphan"
        )
        keywords = association_proxy(
            "kw_links", "word", creator=lambda w: KeywordLink(word=w)
        )

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    doc = Doc(title="RFC 1", keywords=["rust", "orm"])
    assert doc.created_by == "system" and doc.rev == 1
    assert list(doc.keywords) == ["rust", "orm"]

    doc.keywords.append("pyo3")
    doc.keywords.remove("orm")
    db.save(doc)

    loaded = db.find_one(Doc, id=doc.id, include="kw_links")
    assert loaded is not None
    assert list(loaded.keywords) == ["rust", "pyo3"]

    # Table reflection into a fresh MetaData
    db.execute("CREATE TABLE legacy_events (id INTEGER PRIMARY KEY, event_name TEXT NOT NULL)")
    db.execute("INSERT INTO legacy_events (event_name) VALUES (?)", ("boot",))

    reflected_md = MetaData()
    reflected_md.reflect(db.engine)
    assert "docs" in reflected_md.tables
    assert "legacy_events" in reflected_md.tables

    legacy_tbl = Table("legacy_events", MetaData(), autoload_with=db.engine)
    rows = db.execute(select(legacy_tbl.c.event_name)).scalars().all()
    assert rows == ["boot"]
    db.close()
