from __future__ import annotations

import pytest
from rusty_alchemy import (
    ArgumentError,
    Column,
    Database,
    DeclarativeBase,
    Integer,
    Mapped,
    MetaData,
    Table,
    aliased,
    func,
    mapped_column,
    select,
)
from rusty_alchemy.dialects.sqlite import insert as sqlite_insert


def _make_emp_model():
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Employee(Base):
        __tablename__ = "employees"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(unique=True)
        dept: Mapped[str]
        salary: Mapped[int]
        manager_id: Mapped[int | None] = mapped_column(
            nullable=True, foreign_key="employees.id"
        )

    return Base, Employee


def test_cte_single_and_chained():
    Base, Employee = _make_emp_model()
    db = Database.memory()
    Base.metadata.create_all(db.engine)
    db.save_all(
        [
            Employee(name="Alice", dept="eng", salary=120),
            Employee(name="Bob", dept="eng", salary=90),
            Employee(name="Carol", dept="sales", salary=110),
        ]
    )

    eng_cte = (
        select(Employee.id, Employee.name, Employee.salary)
        .where(Employee.dept == "eng")
        .cte("eng_staff")
    )
    rows = db.execute(
        select(eng_cte.c.name, eng_cte.salary)
        .where(eng_cte.c.salary >= 100)
        .order_by(eng_cte.salary.desc())
    ).all()
    assert [(r.name, r.salary) for r in rows] == [("Alice", 120)]

    # Chained explicit CTEs via .with_cte()
    high_paid = (
        select(Employee.dept, func.max(Employee.salary).label("top_sal"))
        .group_by(Employee.dept)
        .cte("dept_tops")
    )
    joined = (
        select(Employee.name, high_paid.c.top_sal)
        .with_cte(high_paid)
        .join(high_paid, (Employee.dept == high_paid.c.dept) & (Employee.salary == high_paid.c.top_sal))
        .order_by(Employee.name.asc())
    )
    compiled_sql, params = joined.compile()
    assert compiled_sql.startswith('WITH "dept_tops" AS (')
    assert params == []
    res = db.execute(joined).all()
    assert [(r.name, r.top_sal) for r in res] == [("Alice", 120), ("Carol", 110)]
    db.close()


def test_window_functions_partition_and_order():
    Base, Employee = _make_emp_model()
    db = Database.memory()
    Base.metadata.create_all(db.engine)
    db.save_all(
        [
            Employee(name="Alice", dept="eng", salary=120),
            Employee(name="Bob", dept="eng", salary=90),
            Employee(name="Carol", dept="sales", salary=110),
            Employee(name="Dave", dept="sales", salary=110),
        ]
    )

    stmt = select(
        Employee.name,
        Employee.dept,
        func.row_number()
        .over(partition_by=Employee.dept, order_by=Employee.salary.desc())
        .label("rn"),
        func.rank()
        .over(partition_by=[Employee.dept], order_by=[Employee.salary.desc(), Employee.name.asc()])
        .label("rk"),
        func.sum(Employee.salary).over(partition_by=Employee.dept).label("dept_total"),
        func.count().over().label("company_count"),
    ).order_by(Employee.dept.asc(), Employee.name.asc())

    rows = db.execute(stmt).mappings().all()
    by_name = {r["name"]: r for r in rows}
    assert by_name["Alice"]["rn"] == 1
    assert by_name["Alice"]["dept_total"] == 210
    assert by_name["Bob"]["rn"] == 2
    assert by_name["Carol"]["company_count"] == 4
    assert by_name["Dave"]["rk"] == 2
    db.close()


def test_sqlite_on_conflict_upserts_and_excluded():
    Base, Employee = _make_emp_model()
    db = Database.memory()
    Base.metadata.create_all(db.engine)

    # Do nothing on duplicate unique name
    stmt_ignore = (
        sqlite_insert(Employee)
        .values(name="Alice", dept="eng", salary=100)
        .on_conflict_do_nothing(index_elements=["name"])
    )
    db.execute(stmt_ignore)
    db.execute(
        sqlite_insert(Employee)
        .values(name="Alice", dept="hr", salary=999)
        .on_conflict_do_nothing(index_elements=[Employee.name])
    )
    alice = db.find_one(Employee, name="Alice")
    assert alice is not None and alice.dept == "eng" and alice.salary == 100

    # Conditional DO UPDATE using excluded + RETURNING
    ins_upd = sqlite_insert(Employee)
    stmt_upsert = (
        ins_upd.values(name="Alice", dept="eng", salary=140)
        .on_conflict_do_update(
            index_elements=[Employee.name],
            set_={"salary": ins_upd.excluded.salary, "dept": ins_upd.excluded.dept},
            where_=ins_upd.excluded.salary > Employee.salary,
        )
        .returning(Employee.id, Employee.salary)
    )
    row = db.execute(stmt_upsert).one()
    assert row.salary == 140

    # Conditional WHERE skips downgrade when new salary <= existing salary
    downgrade_stmt = (
        ins_upd.values(name="Alice", dept="eng", salary=50)
        .on_conflict_do_update(
            index_elements=["name"],
            set_={"salary": ins_upd.excluded.salary},
            where_=ins_upd.excluded.salary > Employee.salary,
        )
    )
    res_skip = db.execute(downgrade_stmt)
    assert res_skip.rowcount == 0
    assert db.find_one(Employee, name="Alice").salary == 140  # type: ignore[union-attr]

    # Batch executemany upsert
    batch_stmt = sqlite_insert(Employee)
    db.execute(
        batch_stmt.on_conflict_do_update(
            index_elements=["name"],
            set_={"salary": batch_stmt.excluded.salary, "dept": batch_stmt.excluded.dept},
        ),
        [
            {"name": "Alice", "dept": "platform", "salary": 155},
            {"name": "Zoe", "dept": "platform", "salary": 130},
        ],
    )
    assert db.find_one(Employee, name="Alice").dept == "platform"  # type: ignore[union-attr]
    assert db.find_one(Employee, name="Zoe").salary == 130  # type: ignore[union-attr]

    with pytest.raises(ArgumentError):
        sqlite_insert(Employee).values(name="Bad").on_conflict_do_update(set_={"dept": "x"})
    with pytest.raises(ArgumentError):
        sqlite_insert(Employee).values(name="Bad").on_conflict_do_update(index_elements=["name"])
    db.close()


def test_aliased_model_and_table_self_join():
    Base, Employee = _make_emp_model()
    db = Database.memory()
    Base.metadata.create_all(db.engine)

    cto = Employee(name="Maya", dept="exec", salary=300)
    db.save(cto)
    lead = Employee(name="Liam", dept="eng", salary=180, manager_id=cto.id)
    db.save(lead)
    dev = Employee(name="Noah", dept="eng", salary=140, manager_id=lead.id)
    db.save(dev)

    mgr = aliased(Employee, name="mgr")
    rows = db.execute(
        select(Employee.name, mgr.name.label("manager"))
        .join(mgr, Employee.manager_id == mgr.id, isouter=True)
        .order_by(Employee.id.asc())
    ).all()
    assert [(r.name, r.manager) for r in rows] == [
        ("Maya", None),
        ("Liam", "Maya"),
        ("Noah", "Liam"),
    ]

    # Single aliased(Model) still hydrates ORM Model instances
    eng_mgrs = db.scalars(select(mgr).where(mgr.dept == "exec")).all()
    assert len(eng_mgrs) == 1
    assert isinstance(eng_mgrs[0], Employee)
    assert eng_mgrs[0].name == "Maya"

    # Core Table alias self-join
    md = MetaData()
    nodes = Table("nodes", md, Column("id", Integer, primary_key=True), Column("parent_id", Integer))
    md.create_all(db.engine)
    db.execute(sqlite_insert(nodes), [{"id": 1, "parent_id": None}, {"id": 2, "parent_id": 1}])
    p = aliased(nodes, "p")
    core_rows = db.execute(
        select(nodes.c.id, p.c.id.label("pid")).join(p, nodes.c.parent_id == p.c.id)
    ).all()
    assert [(r.id, r.pid) for r in core_rows] == [(2, 1)]
    db.close()
