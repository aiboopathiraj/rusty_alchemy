from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest

from rusty_alchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select


def _make_accounts(engine):
    md = MetaData()
    accounts = Table(
        "accounts",
        md,
        Column("id", Integer, primary_key=True),
        Column("owner", String(64), nullable=False),
        Column("balance", Integer, nullable=False),
    )
    md.create_all(engine)
    return accounts


def test_transaction_commit_and_rollback_on_error(memory_engine) -> None:
    accounts = _make_accounts(memory_engine)

    with memory_engine.begin() as conn:
        conn.execute(insert(accounts).values(owner="Alice", balance=100))

    assert memory_engine.execute(select(accounts.c.balance)).scalar_one() == 100

    with pytest.raises(RuntimeError):
        with memory_engine.begin() as conn:
            conn.execute(insert(accounts).values(owner="Bob", balance=200))
            raise RuntimeError("abort!")

    # Bob was rolled back
    assert memory_engine.execute(select(accounts.c.owner)).scalars().all() == ["Alice"]


def test_savepoints(memory_engine) -> None:
    accounts = _make_accounts(memory_engine)

    with memory_engine.begin() as conn:
        conn.execute(insert(accounts).values(owner="Alice", balance=100))
        sp = conn.begin_nested()
        conn.execute(insert(accounts).values(owner="Temp", balance=0))
        conn.rollback_savepoint(sp)

        sp2 = conn.begin_nested()
        conn.execute(insert(accounts).values(owner="Kept", balance=50))
        conn.release_savepoint(sp2)

    owners = memory_engine.execute(select(accounts.c.owner).order_by(accounts.c.id)).scalars().all()
    assert owners == ["Alice", "Kept"]


def test_bulk_insert_and_multithreaded_file_pool(tmp_path: Path) -> None:
    db_path = tmp_path / "pooled.db"
    engine = create_engine(f"sqlite:///{db_path}", pool_size=4, max_overflow=4)
    accounts = _make_accounts(engine)

    rows = [{"owner": f"user_{i}", "balance": i} for i in range(1000)]
    ids = engine.execute(insert(accounts).returning(accounts.c.id), rows).scalars().all()
    assert len(ids) == 1000
    assert ids[0] == 1
    assert ids[-1] == 1000

    def read_worker(idx: int) -> int:
        with engine.connect() as conn:
            return conn.execute(
                select(accounts.c.balance).where(accounts.c.owner == f"user_{idx}")
            ).scalar_one()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(read_worker, range(0, 100)))

    assert results == list(range(0, 100))
    idle, checked_out = engine.pool_status()
    assert checked_out == 0
    assert idle >= 1
    engine.dispose()
