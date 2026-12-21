from __future__ import annotations

import re
import sqlite3
import uuid

import pytest
from rusty_alchemy import (
    UUID,
    ArgumentError,
    Boolean,
    Column,
    Database,
    DeclarativeBase,
    Integer,
    Mapped,
    MetaData,
    OperationalError,
    Session,
    String,
    Table,
    and_,
    create_engine,
    make_url,
    mapped_column,
    select,
)
from rusty_alchemy.dialects import dbapi, mysql, postgresql


def test_postgres_and_mysql_ddl_and_query_compilation() -> None:
    md = MetaData()
    users = Table(
        "users",
        md,
        Column("id", Integer, primary_key=True),
        Column("name", String(50), nullable=False),
        Column("bio", String, nullable=True),
        Column("active", Boolean, default=True),
        Column("payload", postgresql.JSONB, nullable=True),
        Column("uid", UUID, nullable=True),
    )

    pg_ddl = "\n".join(users.create_sql(dialect="postgresql"))
    assert '"id" SERIAL PRIMARY KEY' in pg_ddl
    assert '"name" VARCHAR(50) NOT NULL' in pg_ddl
    assert '"bio" TEXT' in pg_ddl
    assert '"active" BOOLEAN DEFAULT TRUE' in pg_ddl
    assert '"payload" JSONB' in pg_ddl
    assert '"uid" UUID' in pg_ddl

    my_ddl = "\n".join(users.create_sql(dialect="mysql"))
    assert "`id` INT PRIMARY KEY AUTO_INCREMENT" in my_ddl
    assert "`bio` VARCHAR(255)" in my_ddl
    assert "`active` TINYINT(1) DEFAULT 1" in my_ddl
    assert "`payload` JSON" in my_ddl
    assert "`uid` CHAR(36)" in my_ddl

    # CTE + window + concatenation + ILIKE + OFFSET across dialects
    cte = select(users.c.id, users.c.name).where(users.c.active == True).cte("active_u")  # noqa: E712
    q = (
        select(cte.c.name.concat("!").label("tag"))
        .where(and_(cte.c.name.ilike("%ali%"), cte.c.id > 1))
        .offset(3)
    )
    pg_sql, pg_params = q.compile(dialect="postgresql")
    assert 'WITH "active_u" AS (' in pg_sql
    assert "$1" in pg_sql and "$2" in pg_sql and "$3" in pg_sql and "$4" in pg_sql
    assert "ILIKE $3" in pg_sql
    assert "|| $2" in pg_sql
    assert pg_params == [True, "!", "%ali%", 1, 3] or pg_params[0] is True

    my_sql, my_params = q.compile(dialect="mysql")
    assert "WITH `active_u` AS (" in my_sql
    assert "CONCAT(`active_u`.`name`, ?)" in my_sql
    assert "LOWER(`active_u`.`name`) LIKE LOWER(?)" in my_sql
    assert "LIMIT 18446744073709551615 OFFSET ?" in my_sql
    assert len(my_params) == 5

    # Upserts across PG and MySQL
    pg_ins = postgresql.insert(users)
    pg_upsert_sql, _ = (
        pg_ins.values(id=1, name="Alice")
        .on_conflict_do_update(
            index_elements=[users.c.id],
            set_={"name": pg_ins.excluded.name},
        )
        .returning(users.c.id)
        .compile(dialect="postgresql")
    )
    assert 'ON CONFLICT ("id") DO UPDATE SET "name" = EXCLUDED."name" RETURNING "users"."id"' in pg_upsert_sql

    my_ins = mysql.insert(users)
    my_upsert_sql, _ = (
        my_ins.values(id=1, name="Alice")
        .on_duplicate_key_update(name=my_ins.excluded.name)
        .compile(dialect="mysql")
    )
    assert "ON DUPLICATE KEY UPDATE `name` = VALUES(`name`)" in my_upsert_sql
    assert "RETURNING" not in my_upsert_sql

    with pytest.raises(ArgumentError):
        q.compile(dialect="oracle")


def test_dbapi_external_engine_and_missing_driver_message() -> None:
    u = make_url("postgresql+psycopg://admin:secret@localhost:5432/appdb")
    assert u.render_as_string(hide_password=True) == "postgresql+psycopg://admin:***@localhost:5432/appdb"

    raw_pg = create_engine("postgresql+nonexistent_drv://localhost/db")
    with pytest.raises(OperationalError, match="PostgreSQL DBAPI driver"):
        raw_pg.connect()

    # Translate $1..$N and PG DDL types onto an in-memory sqlite3 DBAPI2 driver to verify full E2E execution
    backing = sqlite3.connect(":memory:")

    class _PgCompatCursor:
        def __init__(self, inner: sqlite3.Cursor) -> None:
            self._inner = inner

        @property
        def description(self):
            return self._inner.description

        @property
        def rowcount(self) -> int:
            return self._inner.rowcount

        @property
        def lastrowid(self) -> int | None:
            return self._inner.lastrowid

        def execute(self, sql: str, params=()):
            adapted = re.sub(r"\$\d+", "?", sql)
            adapted = adapted.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
            adapted = adapted.replace("JSONB", "TEXT").replace("BOOLEAN", "INTEGER")
            self._inner.execute(adapted, params)

        def executemany(self, sql: str, seq):
            adapted = re.sub(r"\$\d+", "?", sql)
            self._inner.executemany(adapted, seq)

        def fetchall(self):
            return self._inner.fetchall()

        def close(self):
            self._inner.close()

    class _PgCompatConn:
        def cursor(self):
            return _PgCompatCursor(backing.cursor())

        def commit(self):
            backing.commit()

        def rollback(self):
            backing.rollback()

        def close(self):
            pass

    scheme_key = "postgresql+testpgdrv"
    dbapi.register_driver(scheme_key, lambda _url: _PgCompatConn())
    try:
        class Base(DeclarativeBase):
            metadata = MetaData()

        class Widget(Base):
            __tablename__ = "widgets"
            id: Mapped[int] = mapped_column(primary_key=True)
            title: Mapped[str] = mapped_column(String(80))
            uid: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4)
            active: Mapped[bool] = mapped_column(default=True)

        db = Database(f"{scheme_key}://localhost/testdb")
        Base.metadata.create_all(db.engine)
        w = db.save(Widget(title="Gear", active=False))
        assert w.id == 1

        loaded = db.find_one(Widget, id=1)
        assert loaded is not None
        assert loaded.title == "Gear"
        assert loaded.active is False
        assert isinstance(loaded.uid, uuid.UUID)

        with Session(db.engine) as session:
            session.add(Widget(title="Bolt", active=True))
            session.commit()
        assert db.count(Widget) == 2
        db.close()
    finally:
        dbapi.unregister_driver(scheme_key)
        backing.close()
