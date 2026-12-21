from pathlib import Path

import pytest
from rusty_alchemy import (
    ArgumentError,
    IntegrityError,
    MultipleResultsFound,
    NoResultFound,
    OperationalError,
    ProgrammingError,
    create_engine,
)


def test_engine_memory_url_and_basic_query(memory_engine) -> None:
    assert memory_engine.dialect_name == "sqlite"
    assert memory_engine.url == "sqlite:///:memory:"

    memory_engine.execute(
        "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, price REAL)"
    )
    res = memory_engine.execute(
        "INSERT INTO items (name, price) VALUES (?, ?)", ("Widget", 9.99)
    )
    assert res.rowcount == 1
    assert res.lastrowid == 1

    rows = memory_engine.execute("SELECT id, name, price FROM items").all()
    assert len(rows) == 1
    row = rows[0]
    assert row[0] == 1
    assert row["name"] == "Widget"
    assert row.price == pytest.approx(9.99)
    assert tuple(row) == (1, "Widget", pytest.approx(9.99))
    assert row._mapping == {"id": 1, "name": "Widget", "price": 9.99}


def test_named_parameters_and_bool_int_distinction(memory_engine) -> None:
    memory_engine.execute(
        "CREATE TABLE flags (id INTEGER PRIMARY KEY, label TEXT, active INTEGER)"
    )
    memory_engine.execute(
        "INSERT INTO flags (label, active) VALUES (:label, :active)",
        {"label": "beta", "active": True},
    )
    val = memory_engine.execute("SELECT active FROM flags WHERE label = ?", ("beta",)).scalar_one()
    assert val == 1


def test_result_helpers_one_first_scalars_mappings(memory_engine) -> None:
    memory_engine.execute("CREATE TABLE nums (n INTEGER)")
    memory_engine.executemany("INSERT INTO nums (n) VALUES (?)", [(10,), (20,), (30,)])

    assert memory_engine.execute("SELECT n FROM nums ORDER BY n").scalars().all() == [10, 20, 30]
    assert memory_engine.execute("SELECT n FROM nums ORDER BY n").first()["n"] == 10
    assert memory_engine.execute("SELECT n FROM nums WHERE n = ?", (20,)).scalar_one() == 20
    assert memory_engine.execute("SELECT n FROM nums WHERE n = ?", (999,)).scalar_one_or_none() is None
    assert memory_engine.execute("SELECT n FROM nums ORDER BY n").mappings().all() == [
        {"n": 10},
        {"n": 20},
        {"n": 30},
    ]

    with pytest.raises(NoResultFound):
        memory_engine.execute("SELECT n FROM nums WHERE n = ?", (999,)).one()

    with pytest.raises(MultipleResultsFound):
        memory_engine.execute("SELECT n FROM nums").one()


def test_error_mapping_and_foreign_keys_enabled(memory_engine) -> None:
    memory_engine.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
    memory_engine.execute(
        "CREATE TABLE children (id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL REFERENCES parents(id))"
    )

    with pytest.raises(IntegrityError):
        memory_engine.execute("INSERT INTO children (parent_id) VALUES (?)", (999,))

    with pytest.raises(ProgrammingError):
        memory_engine.execute("SELECT * FROM does_not_exist")

    with pytest.raises(ArgumentError):
        create_engine("invalid://url")

    with pytest.raises(ArgumentError):
        create_engine("oracle://localhost/db")

    pg_eng = create_engine("postgresql://localhost/db")
    assert pg_eng.dialect_name == "postgresql"
    my_eng = create_engine("mysql://localhost/db")
    assert my_eng.dialect_name == "mysql"


def test_file_engine_persists_across_connections(tmp_path: Path) -> None:
    db_file = tmp_path / "persist.db"
    eng1 = create_engine(f"sqlite:///{db_file}")
    eng1.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)")
    eng1.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("hello", "world"))
    eng1.dispose()

    eng2 = create_engine(f"sqlite:///{db_file}")
    assert eng2.execute("SELECT v FROM kv WHERE k = ?", ("hello",)).scalar_one() == "world"
    with eng2.connect() as conn:
        assert not conn.closed
    assert conn.closed
    eng2.dispose()

    with pytest.raises(OperationalError):
        eng2.connect()
