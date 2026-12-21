from __future__ import annotations

from collections.abc import Iterator

import pytest
from rusty_alchemy import (
    Column,
    Database,
    DeclarativeBase,
    ForeignKey,
    Integer,
    Mapped,
    MetaData,
    Session,
    Table,
    aliased,
    event,
    hybrid_property,
    mapped_column,
    relationship,
    select,
    selectinload,
)
from rusty_alchemy.ext.hybrid import hybrid_method


@pytest.fixture(autouse=True)
def _cleanup_events() -> Iterator[None]:
    event.clear_all()
    yield
    event.clear_all()


def test_many_to_many_secondary_save_include_and_delete():
    class Base(DeclarativeBase):
        metadata = MetaData()

    user_roles = Table(
        "user_roles",
        Base.metadata,
        Column("user_id", Integer, ForeignKey("users.id"), primary_key=True),
        Column("role_id", Integer, ForeignKey("roles.id"), primary_key=True),
    )

    class Role(Base):
        __tablename__ = "roles"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(unique=True)
        users: Mapped[list[User]] = relationship(secondary=user_roles, back_populates="roles")

    class User(Base):
        __tablename__ = "users"
        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str]
        roles: Mapped[list[Role]] = relationship(secondary=user_roles, back_populates="users")

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    admin = Role(name="admin")
    editor = Role(name="editor")
    viewer = Role(name="viewer")
    alice = User(username="alice", roles=[admin, editor])
    bob = User(username="bob", roles=[editor, viewer])
    db.save_all([alice, bob])

    # Verify M2M eager include
    loaded = db.find(User, include=selectinload(User.roles), order_by=User.id.asc())
    assert [r.name for r in loaded[0].roles] == ["admin", "editor"]
    assert [r.name for r in loaded[1].roles] == ["editor", "viewer"]

    # Update alice roles -> removes admin association, adds viewer, keeps admin in roles table
    alice.roles = [editor, viewer]
    db.save(alice)
    reloaded = db.find_one(User, id=alice.id)
    assert reloaded is not None
    assert sorted(r.name for r in reloaded.roles) == ["editor", "viewer"]
    assert db.find_one(Role, name="admin") is not None

    # Delete user cleans join rows without integrity error
    assert db.delete(alice) == 1
    assert db.execute(select(user_roles)).all() != []
    assert db.find_one(User, id=alice.id) is None

    # Test SQLAlchemy Session M2M flow too
    with Session(db.engine) as session:
        charlie = User(username="charlie", roles=[db.find_one(Role, name="admin")])  # type: ignore[list-item]
        session.add(charlie)
        session.commit()

    with Session(db.engine) as session:
        c = session.scalars(select(User).include("roles").where(User.username == "charlie")).one()
        assert [r.name for r in c.roles] == ["admin"]
        c.roles.append(session.scalars(select(Role).where(Role.name == "viewer")).one())
        session.commit()

    assert sorted(r.name for r in db.find_one(User, username="charlie").roles) == ["admin", "viewer"]  # type: ignore[union-attr]
    db.close()


def test_cascade_delete_orphan_database_and_session():
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Parent(Base):
        __tablename__ = "parents"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        children: Mapped[list[Child]] = relationship(
            back_populates="parent",
            cascade="all, delete-orphan",
        )

    class Child(Base):
        __tablename__ = "children"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        parent_id: Mapped[int | None] = mapped_column(default=None, foreign_key="parents.id")
        parent: Mapped[Parent | None] = relationship(back_populates="children")

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    p = Parent(name="P1", children=[Child(title="c1"), Child(title="c2"), Child(title="c3")])
    db.save(p)
    assert db.count(Child) == 3

    # Remove c2 -> orphan is deleted on save
    p.children = [p.children[0], p.children[2]]
    db.save(p)
    assert [c.title for c in db.find(Child, order_by=Child.id.asc())] == ["c1", "c3"]

    # Mutate collection in Session -> orphan deleted on commit
    with Session(db.engine) as session:
        sp = session.scalars(select(Parent).include(Parent.children).where(Parent.id == p.id)).one()
        sp.children.pop()
        sp.children.append(Child(title="c4"))
        session.commit()

    assert [c.title for c in db.find(Child, order_by=Child.id.asc())] == ["c1", "c4"]

    # Deleting parent cascades child deletes cleanly
    db.delete(p)
    assert db.count(Parent) == 0
    assert db.count(Child) == 0
    db.close()


def test_hybrid_property_and_method_with_aliased():
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Person(Base):
        __tablename__ = "people"
        id: Mapped[int] = mapped_column(primary_key=True)
        first_name: Mapped[str]
        last_name: Mapped[str]
        budget: Mapped[int] = mapped_column(default=100)

        @hybrid_property
        def full_name(self) -> str:
            return f"{self.first_name} {self.last_name}"

        @full_name.setter
        def full_name(self, value: str) -> None:
            first, last = value.split(" ", 1)
            self.first_name = first
            self.last_name = last

        @full_name.expression
        def full_name(cls):
            return cls.first_name.concat(" ").concat(cls.last_name)

        @hybrid_property
        def double_budget(self) -> int:
            return self.budget * 2

        @hybrid_method
        def within_budget(self, cap: int) -> bool:
            return self.budget <= cap

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    p1 = Person(full_name="Alice Smith", budget=50)
    p2 = Person(first_name="Bob", last_name="Jones", budget=150)
    db.save_all([p1, p2])

    assert p1.full_name == "Alice Smith"
    assert p1.double_budget == 100
    assert p1.within_budget(80) is True

    found = db.scalars(select(Person).where(Person.full_name == "Alice Smith")).one()
    assert found.id == p1.id

    high = db.scalars(select(Person).where(Person.double_budget > 200)).one()
    assert high.first_name == "Bob"

    affordable = db.scalars(select(Person).where(Person.within_budget(100))).one()
    assert affordable.first_name == "Alice"

    p_alias = aliased(Person, name="pa")
    via_alias = db.execute(select(p_alias.id).where(p_alias.full_name == "Bob Jones")).scalar_one()
    assert via_alias == p2.id

    p1.full_name = "Alice Cooper"
    assert (p1.first_name, p1.last_name) == ("Alice", "Cooper")
    db.close()


def test_orm_and_session_lifecycle_events():
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Article(Base):
        __tablename__ = "articles"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        slug: Mapped[str] = mapped_column(default="")

    log: list[tuple[str, object]] = []

    @event.listens_for(Article, "before_insert")
    def on_before_insert(mapper, conn, target):
        target.slug = target.title.lower().replace(" ", "-")
        log.append(("before_insert", target.title))

    @event.listens_for(Article, "after_insert")
    def on_after_insert(mapper, conn, target):
        log.append(("after_insert", target.id))

    @event.listens_for(Article, "before_update")
    def on_before_update(mapper, conn, target):
        target.slug = target.title.lower().replace(" ", "-")
        log.append(("before_update", target.id))

    @event.listens_for(Article, "after_update")
    def on_after_update(mapper, conn, target):
        log.append(("after_update", target.slug))

    @event.listens_for(Article, "before_delete")
    def on_before_delete(mapper, conn, target):
        log.append(("before_delete", target.id))

    @event.listens_for(Article, "after_delete")
    def on_after_delete(mapper, conn, target):
        log.append(("after_delete", target.id))

    @event.listens_for(Session, "after_commit")
    def on_session_commit(session):
        log.append(("after_commit", True))

    @event.listens_for(Session, "after_rollback")
    def on_session_rollback(session):
        log.append(("after_rollback", True))

    db = Database.memory()
    Base.metadata.create_all(db.engine)

    # Database save / update / delete hooks
    a = Article(title="Hello Rust")
    db.save(a)
    assert a.slug == "hello-rust"
    a.title = "Rust V3"
    db.save(a)
    assert a.slug == "rust-v3"
    db.delete(a)

    assert log == [
        ("before_insert", "Hello Rust"),
        ("after_insert", 1),
        ("before_update", 1),
        ("after_update", "rust-v3"),
        ("before_delete", 1),
        ("after_delete", 1),
    ]

    log.clear()
    with Session(db.engine) as session:
        b = Article(title="Session Post")
        session.add(b)
        session.commit()
        b.title = "Updated Post"
        session.commit()
        session.delete(b)
        session.commit()

    assert ("after_commit", True) in log
    assert ("after_update", "updated-post") in log
    assert ("after_delete", b.id) in log

    log.clear()
    with Session(db.engine) as session:
        session.add(Article(title="Will Rollback"))
        session.rollback()
    assert ("after_rollback", True) in log
    assert ("after_commit", True) not in log

    assert event.contains(Article, "before_insert", on_before_insert)
    event.remove(Article, "before_insert", on_before_insert)
    assert not event.contains(Article, "before_insert", on_before_insert)
    db.close()
