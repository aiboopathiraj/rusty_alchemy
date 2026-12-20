from rusty_alchemy import ForeignKey, String, create_engine, select
from rusty_alchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "compat_teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)


class Member(Base):
    __tablename__ = "compat_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60))
    team_id: Mapped[int] = mapped_column(ForeignKey("compat_teams.id"))


def test_sqlalchemy2_style_declarative_and_session() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        t1 = Team(name="Core")
        session.add(t1)
        session.flush()
        assert t1.id == 1

        m1 = Member(username="alice", team_id=t1.id)
        m2 = Member(username="bob", team_id=t1.id)
        session.add_all([m1, m2])
        session.commit()

    with Session(engine) as session:
        # session.execute(select(Model)) returns 1-tuples just like SQLAlchemy 2.0
        rows = session.execute(select(Member).order_by(Member.id)).all()
        assert len(rows) == 2
        assert rows[0][0].username == "alice"

        # session.scalars(...) returns models directly + dirty tracking updates on commit
        alice = session.scalars(select(Member).where(Member.username == "alice")).one()
        alice.username = "alice_updated"
        session.commit()

    with Session(engine) as session:
        refetched = session.get(Member, 1)
        assert refetched is not None
        assert refetched.username == "alice_updated"

        session.delete(refetched)
        session.commit()
        assert session.get(Member, 1) is None

    engine.dispose()
