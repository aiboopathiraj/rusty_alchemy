"""Beginner Example 07: Composite PKs, Mixins, Polymorphic Inheritance, and Reflection."""

from __future__ import annotations

from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    declared_attr,
    mapped_column,
    select,
)


def main() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    # 1. Shared Mixin with @declared_attr
    class AuditMixin:
        @declared_attr
        def source(cls) -> str:
            return mapped_column(default="app")

    # 2. Composite Primary Key model
    class TeamRole(AuditMixin, Base):
        __tablename__ = "team_roles"
        team_id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(primary_key=True)
        role_name: Mapped[str]

    # 3. Single-Table Inheritance (Staff + Manager share "staff" table)
    class Staff(Base):
        __tablename__ = "staff"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        kind: Mapped[str]
        __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "staff"}

    class Manager(Staff):
        department: Mapped[str | None] = mapped_column(default=None, nullable=True)
        __mapper_args__ = {"polymorphic_identity": "manager"}

    # 4. Joined-Table Inheritance (Car stores extra columns in "cars" joined to "vehicles")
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

    with Database.memory() as db:
        Base.metadata.create_all(db.engine)

        # Composite PK save + tuple lookup
        db.save(TeamRole(team_id=1, user_id=42, role_name="maintainer"))
        membership = db.get(TeamRole, (1, 42))
        print("Composite PK lookup:", membership)

        # Polymorphic STI hydration
        db.save_all([Staff(name="Sam"), Manager(name="Dana", department="Data")])
        people = db.scalars(select(Staff).order_by(Staff.id.asc())).all()
        print("STI classes hydrated:", [type(p).__name__ for p in people])

        # Polymorphic JTI save & query
        db.save(Car(make="Honda", doors=4))
        cars = db.scalars(select(Car)).all()
        print("JTI car loaded:", cars[0].make, "doors =", cars[0].doors)

        # Reflect live database tables into a fresh MetaData
        reflected = MetaData()
        reflected.reflect(db.engine)
        print("Reflected tables:", sorted(reflected.tables.keys()))


if __name__ == "__main__":
    main()
