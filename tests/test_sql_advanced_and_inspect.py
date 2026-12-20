from __future__ import annotations

import datetime
import uuid

import pytest
from rusty_alchemy import (
    Database,
    Date,
    Field,
    Index,
    Integer,
    Model,
    Numeric,
    SmallInteger,
    String,
    Uuid,
    between,
    case,
    cast,
    distinct,
    exists,
    false,
    func,
    inspect,
    null,
    select,
    true,
    union,
    union_all,
)
from rusty_alchemy.engine import URL, make_url
from rusty_alchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from rusty_alchemy.orm.exc import NoResultFound as OrmNoResultFound
from rusty_alchemy.schema import Column, MetaData, Table
from rusty_alchemy.sql import select as sql_select


class TypedEvent(Model):
    __tablename__ = "typed_events"

    id: int | None = Field(primary_key=True, default=None)
    code: int = Field(SmallInteger)
    amount: float = Field(Numeric(10, 2))
    event_date: datetime.date = Field(Date)
    external_id: uuid.UUID = Field(Uuid, default=uuid.uuid4)
    label: str = Field(String(50), index=True)


class CompatRecord(DeclarativeBase):
    __tablename__ = "compat_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))


def test_advanced_sql_expressions_and_unions() -> None:
    db = Database.memory()
    db.create_tables(TypedEvent)

    e1 = db.save(
        TypedEvent(
            code=1,
            amount=10.5,
            event_date=datetime.date(2026, 12, 20),
            label="alpha",
        )
    )
    e2 = db.save(
        TypedEvent(
            code=5,
            amount=99.0,
            event_date=datetime.date(2026, 12, 21),
            label="beta",
        )
    )
    assert isinstance(e1.external_id, uuid.UUID)
    assert isinstance(e1.event_date, datetime.date)

    loaded = db.get(TypedEvent, e1.id)
    assert loaded is not None
    assert loaded.external_id == e1.external_id
    assert loaded.event_date == datetime.date(2026, 12, 20)

    # case(), cast(), distinct(), between(), null(), true(), false()
    tier_expr = case(
        (TypedEvent.amount >= 50.0, "high"),
        else_="standard",
    ).label("tier")
    rows = db.execute(
        select(
            TypedEvent.label,
            tier_expr,
            cast(TypedEvent.amount, Integer).label("int_amt"),
        )
        .where(between(TypedEvent.code, 1, 10))
        .order_by(TypedEvent.id.asc())
    ).mappings().all()
    assert rows == [
        {"label": "alpha", "tier": "standard", "int_amt": 10},
        {"label": "beta", "tier": "high", "int_amt": 99},
    ]

    assert db.scalar(select(func.count(distinct(TypedEvent.label)))) == 2
    assert db.scalar(select(null())) is None
    assert db.scalar(select(true())) == 1
    assert db.scalar(select(false())) == 0

    # in_(select(...)), exists(select(...)), scalar_subquery()
    sub = select(TypedEvent.id).where(TypedEvent.label == "beta")
    in_sub = db.scalars(select(TypedEvent).where(TypedEvent.id.in_(sub))).all()
    assert [x.id for x in in_sub] == [e2.id]

    has_beta = db.scalar(select(exists(select(TypedEvent.id).where(TypedEvent.label == "beta"))))
    assert has_beta == 1

    max_amt_sub = select(func.max(TypedEvent.amount)).scalar_subquery()
    top = db.scalars(select(TypedEvent).where(TypedEvent.amount == max_amt_sub)).one()
    assert top.label == "beta"

    # union() and union_all()
    q1 = sql_select(TypedEvent.label).where(TypedEvent.code == 1)
    q2 = sql_select(TypedEvent.label).where(TypedEvent.code == 1)
    assert db.execute(union(q1, q2)).scalars().all() == ["alpha"]
    assert db.execute(union_all(q1, q2)).scalars().all() == ["alpha", "alpha"]

    db.close()


def test_schema_index_inspector_sessionmaker_and_url() -> None:
    url = make_url("sqlite:///:memory:")
    assert isinstance(url, URL)
    assert "sqlite" in str(url)

    md = MetaData()
    tbl = Table(
        "insp_items",
        md,
        Column("id", Integer, primary_key=True),
        Column("a", String(20)),
        Column("b", String(20)),
        Index("ix_insp_ab", Column("a", String(20)), Column("b", String(20)), unique=True),
    )
    assert tbl.name == "insp_items"

    db = Database.memory()
    md.create_all(db.engine)
    db.create_tables(CompatRecord)

    inspector = inspect(db)
    assert inspector.has_table("insp_items")
    assert "compat_records" in inspector.get_table_names()
    col_names = [c["name"] for c in inspector.get_columns("insp_items")]
    assert col_names == ["id", "a", "b"]
    assert inspector.get_pk_constraint("insp_items")["constrained_columns"] == ["id"]
    idx_names = [ix["name"] for ix in inspector.get_indexes("insp_items")]
    assert "ix_insp_ab" in idx_names

    # Model & instance inspect()
    mapper = inspect(CompatRecord)
    assert mapper.local_table.name == "compat_records"
    rec = db.save(CompatRecord(name="first"))
    state = inspect(rec)
    assert state.identity == (1,)
    assert state.persistent is True
    assert state.detached is False

    # sessionmaker + orm.exc
    SessionLocal = sessionmaker(bind=db.engine)
    with SessionLocal() as session:
        assert session.scalar(select(CompatRecord).where(CompatRecord.id == 1)).name == "first"
        with pytest.raises(OrmNoResultFound):
            session.scalars(select(CompatRecord).where(CompatRecord.name == "missing")).one()

    db.close()
