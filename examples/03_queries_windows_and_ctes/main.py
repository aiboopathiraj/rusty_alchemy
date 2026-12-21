"""Beginner Example 03: Joins, Window Functions, CTEs, Aliases, and SQLite Upserts."""

from __future__ import annotations

from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    aliased,
    func,
    mapped_column,
    select,
)
from rusty_alchemy.dialects.sqlite import insert as sqlite_insert


def main() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Employee(Base):
        __tablename__ = "employees"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(unique=True)
        dept: Mapped[str]
        salary: Mapped[int]
        manager_id: Mapped[int | None] = mapped_column(default=None, foreign_key="employees.id")

    with Database.memory() as db:
        Base.metadata.create_all(db.engine)

        maya = db.save(Employee(name="Maya", dept="eng", salary=200))
        db.save_all(
            [
                Employee(name="Liam", dept="eng", salary=150, manager_id=maya.id),
                Employee(name="Noah", dept="eng", salary=130, manager_id=maya.id),
                Employee(name="Sara", dept="sales", salary=140),
            ]
        )

        # 1. Window function: rank employees within each department
        win_stmt = select(
            Employee.name,
            Employee.dept,
            func.row_number()
            .over(partition_by=Employee.dept, order_by=Employee.salary.desc())
            .label("dept_rank"),
            func.sum(Employee.salary).over(partition_by=Employee.dept).label("dept_payroll"),
        ).order_by(Employee.dept.asc(), Employee.salary.desc())
        print("Window rankings:", [r._asdict() for r in db.execute(win_stmt).all()])

        # 2. Common Table Expression (CTE)
        eng_only = select(Employee.name, Employee.salary).where(Employee.dept == "eng").cte("eng")
        top_eng = db.execute(select(eng_only.c.name).where(eng_only.c.salary >= 150)).scalars().all()
        print("Top engineering staff from CTE:", top_eng)

        # 3. Self-join with aliased()
        mgr = aliased(Employee, name="mgr")
        org_chart = db.execute(
            select(Employee.name, mgr.name.label("manager"))
            .join(mgr, Employee.manager_id == mgr.id, isouter=True)
            .order_by(Employee.id.asc())
        ).all()
        print("Org chart:", [(r.name, r.manager) for r in org_chart])

        # 4. Atomic SQLite upsert (INSERT or UPDATE on unique conflict)
        ins = sqlite_insert(Employee)
        upsert_stmt = ins.values(name="Liam", dept="eng", salary=165).on_conflict_do_update(
            index_elements=[Employee.name],
            set_={"salary": ins.excluded.salary},
        )
        db.execute(upsert_stmt)
        print("Updated Liam salary via upsert:", db.find_one(Employee, name="Liam").salary)  # type: ignore[union-attr]


if __name__ == "__main__":
    main()
