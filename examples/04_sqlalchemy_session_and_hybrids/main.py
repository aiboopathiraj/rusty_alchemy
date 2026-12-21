"""Beginner Example 04: SQLAlchemy Session, Hybrid Properties, and Event Hooks."""

from __future__ import annotations

from rusty_alchemy import (
    DeclarativeBase,
    Mapped,
    MetaData,
    Session,
    create_engine,
    event,
    hybrid_property,
    mapped_column,
    select,
    sessionmaker,
)


def main() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Member(Base):
        __tablename__ = "members"
        id: Mapped[int] = mapped_column(primary_key=True)
        first_name: Mapped[str]
        last_name: Mapped[str]
        handle: Mapped[str] = mapped_column(default="")

        @hybrid_property
        def full_name(self) -> str:
            return f"{self.first_name} {self.last_name}"

        @full_name.expression
        def full_name(cls):
            return cls.first_name.concat(" ").concat(cls.last_name)

    events_seen: list[str] = []

    @event.listens_for(Member, "before_insert")
    def populate_handle(_mapper, _conn, target: Member) -> None:
        if not target.handle:
            target.handle = f"@{target.first_name.lower()}.{target.last_name.lower()}"
        events_seen.append("before_insert")

    @event.listens_for(Session, "after_commit")
    def log_commit(_session: Session) -> None:
        events_seen.append("after_commit")

    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        SessionLocal = sessionmaker(bind=engine)

        # Insert via Session + auto-handle hook
        with SessionLocal() as session:
            alice = Member(first_name="Alice", last_name="Smith")
            session.add(alice)
            session.commit()

        # Query via hybrid_property SQL expression + verify dirty update tracking
        with SessionLocal() as session:
            found = session.scalars(
                select(Member).where(Member.full_name == "Alice Smith")
            ).one()
            print("Python property:", found.full_name, "| Handle:", found.handle)

            found.last_name = "Taylor"
            session.commit()  # Dirty tracker detects change automatically!

        with SessionLocal() as session:
            updated = session.scalars(select(Member)).one()
            print("After dirty commit:", updated.full_name)
            print("Events fired:", events_seen)
    finally:
        event.clear_all()
        engine.dispose()


if __name__ == "__main__":
    main()
