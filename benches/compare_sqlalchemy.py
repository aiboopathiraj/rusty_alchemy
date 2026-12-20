"""Micro-benchmark comparing rusty_alchemy against SQLAlchemy 2.x on SQLite."""

from __future__ import annotations

import statistics
import time

import rusty_alchemy as ra
import sqlalchemy as sa
import sqlalchemy.orm as sa_orm


class SAUser(sa_orm.DeclarativeBase):
    pass


class UserSA(SAUser):
    __tablename__ = "users"
    id: sa_orm.Mapped[int] = sa_orm.mapped_column(primary_key=True)
    name: sa_orm.Mapped[str] = sa_orm.mapped_column(sa.String(64))
    email: sa_orm.Mapped[str] = sa_orm.mapped_column(sa.String(120))
    age: sa_orm.Mapped[int]
    active: sa_orm.Mapped[bool]


class UserRA(ra.Model):
    __tablename__ = "users"
    id: int | None = ra.Field(primary_key=True, default=None)
    name: str = ra.Field(ra.String(64))
    email: str = ra.Field(ra.String(120))
    age: int
    active: bool = True


def bench(label: str, fn, runs: int = 5) -> float:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    med = statistics.median(times)
    print(f"  {label:<38} {med:8.2f} ms")
    return med


def main() -> None:
    n_rows = 10_000
    dict_rows = [
        {
            "name": f"User {i}",
            "email": f"user{i}@example.com",
            "age": 20 + (i % 50),
            "active": i % 2 == 0,
        }
        for i in range(n_rows)
    ]

    print(f"Benchmarking SQLite (:memory:) with {n_rows:,} rows (median of 5 runs)")
    print(f"SQLAlchemy version: {sa.__version__}\n")

    # 1. Core Bulk Insert
    def run_sa_core_insert() -> None:
        eng = sa.create_engine("sqlite:///:memory:")
        SAUser.metadata.create_all(eng)
        with eng.begin() as conn:
            conn.execute(sa.insert(UserSA.__table__), dict_rows)
        eng.dispose()

    def run_ra_core_insert() -> None:
        eng = ra.create_engine("sqlite:///:memory:")
        UserRA.metadata.create_all(eng)
        eng.execute(ra.insert(UserRA), dict_rows)
        eng.dispose()

    sa_ins = bench("SQLAlchemy Core bulk insert (10k)", run_sa_core_insert)
    ra_ins = bench("rusty_alchemy Core bulk insert (10k)", run_ra_core_insert)
    print(f"  -> Speedup: {sa_ins / ra_ins:.2f}x\n")

    # Prepare persistent in-memory engines for read benchmarks
    sa_eng = sa.create_engine("sqlite:///:memory:")
    SAUser.metadata.create_all(sa_eng)
    with sa_eng.begin() as conn:
        conn.execute(sa.insert(UserSA.__table__), dict_rows)

    ra_db = ra.Database.memory()
    ra_db.create_tables(UserRA)
    ra_db.execute(ra.insert(UserRA), dict_rows)

    # 2. Core SELECT fetch-all
    def run_sa_core_select() -> None:
        with sa_eng.connect() as conn:
            rows = conn.execute(sa.select(UserSA.__table__)).all()
            assert len(rows) == n_rows

    def run_ra_core_select() -> None:
        rows = ra_db.execute(ra.select(UserRA.__table__)).tuples()
        assert len(rows) == n_rows

    sa_core_sel = bench("SQLAlchemy Core select all (10k)", run_sa_core_select)
    ra_core_sel = bench("rusty_alchemy Core select tuples (10k)", run_ra_core_select)
    print(f"  -> Speedup: {sa_core_sel / ra_core_sel:.2f}x\n")

    # 3. ORM Hydration (10k models)
    def run_sa_orm_select() -> None:
        with sa_orm.Session(sa_eng) as session:
            users = session.scalars(sa.select(UserSA)).all()
            assert len(users) == n_rows

    def run_ra_orm_select() -> None:
        users = ra_db.scalars(ra.select(UserRA)).all()
        assert len(users) == n_rows

    sa_orm_sel = bench("SQLAlchemy ORM scalars (10k models)", run_sa_orm_select)
    ra_orm_sel = bench("rusty_alchemy ORM hydrate (10k models)", run_ra_orm_select)
    print(f"  -> Speedup: {sa_orm_sel / ra_orm_sel:.2f}x\n")

    # 4. 1,000 repeated filtered lookups (cache + execution)
    def run_sa_point_lookups() -> None:
        with sa_orm.Session(sa_eng) as session:
            for i in range(1, 1001):
                u = session.scalars(sa.select(UserSA).where(UserSA.id == i)).one()
                assert u.id == i

    def run_ra_point_lookups() -> None:
        for i in range(1, 1001):
            u = ra_db.scalars(ra.select(UserRA).where(UserRA.id == i)).one()
            assert u.id == i

    sa_lookups = bench("SQLAlchemy 1,000 filtered queries", run_sa_point_lookups, runs=3)
    ra_lookups = bench("rusty_alchemy 1,000 filtered queries", run_ra_point_lookups, runs=3)
    print(f"  -> Speedup: {sa_lookups / ra_lookups:.2f}x\n")

    hits, misses, entries = ra_db.engine.compile_cache_stats()
    print(f"rusty_alchemy SQL compile cache: hits={hits}, misses={misses}, entries={entries}")

    sa_eng.dispose()
    ra_db.close()


if __name__ == "__main__":
    main()
