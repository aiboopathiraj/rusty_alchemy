from __future__ import annotations

from pathlib import Path

from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    Migrator,
    String,
    diff_schema,
    inspect,
    mapped_column,
)
from rusty_alchemy.cli import main as cli_main


def test_migrator_autogenerate_upgrade_downgrade_and_alter_column(tmp_path: Path) -> None:
    db_file = tmp_path / "app.db"
    mig_dir = tmp_path / "migrations"
    url = f"sqlite:///{db_file}"

    # V1 schema
    class BaseV1(DeclarativeBase):
        metadata = MetaData()

    class AccountV1(BaseV1):
        __tablename__ = "accounts"
        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(40), unique=True)

    db = Database(url)
    migrator = Migrator(db, migrations_dir=mig_dir)
    mig1 = migrator.makemigrations("create accounts", metadata=BaseV1.metadata)
    assert mig1.exists()
    assert migrator.current() is None

    applied = migrator.upgrade()
    assert applied == ["0001"]
    assert migrator.current() == "0001"
    assert inspect(db).has_table("accounts")

    db.execute('INSERT INTO "accounts" ("username") VALUES (?)', ("alice",))

    # V2 schema adds indexed email column + profiles table
    class BaseV2(DeclarativeBase):
        metadata = MetaData()

    class AccountV2(BaseV2):
        __tablename__ = "accounts"
        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(40), unique=True)
        role: Mapped[str] = mapped_column(default="member", index=True)

    class AuditLog(BaseV2):
        __tablename__ = "audit_logs"
        id: Mapped[int] = mapped_column(primary_key=True)
        account_id: Mapped[int] = mapped_column(foreign_key="accounts.id")

    diff = diff_schema(db, BaseV2.metadata)
    assert not diff.is_empty
    assert [t.name for t in diff.create_tables] == ["audit_logs"]
    assert [c.name for _, c in diff.add_columns] == ["role"]

    mig2 = migrator.makemigrations("add role and audit_logs", metadata=BaseV2.metadata)
    assert mig2.name.startswith("0002_")
    assert migrator.upgrade() == ["0002"]
    assert migrator.current() == "0002"
    assert inspect(db).has_table("audit_logs")
    row = db.execute('SELECT username, role FROM "accounts"').one()
    assert (row.username, row.role) == ("alice", "member")

    # Manual alter_column rebuild migration preserves existing data
    mig3 = migrator.makemigrations("alter username nullable", autogenerate=False)
    mig3.write_text(
        'revision = "0003"\n'
        'down_revision = "0002"\n'
        'message = "alter username"\n'
        "def upgrade(op):\n"
        '    op.alter_column("accounts", "username", new_column_name="handle", nullable=True)\n'
        "def downgrade(op):\n"
        '    op.alter_column("accounts", "handle", new_column_name="username", nullable=False)\n',
        encoding="utf-8",
    )
    assert migrator.upgrade() == ["0003"]
    cols_after = {c["name"]: c for c in inspect(db).get_columns("accounts")}
    assert "handle" in cols_after and cols_after["handle"]["nullable"] is True
    assert db.execute('SELECT handle FROM "accounts"').scalar_one() == "alice"

    # Downgrade step-by-step and full revert to base
    assert migrator.downgrade("-1") == ["0003"]
    assert migrator.current() == "0002"
    assert "username" in {c["name"] for c in inspect(db).get_columns("accounts")}

    assert migrator.downgrade("base") == ["0002", "0001"]
    assert migrator.current() is None
    assert not inspect(db).has_table("accounts")
    db.close()


def test_db_migrate_instant_sync_and_cli(tmp_path: Path, capsys) -> None:
    db_file = tmp_path / "sync.db"
    mig_dir = tmp_path / "cli_migs"

    class Base(DeclarativeBase):
        metadata = MetaData()

    class Item(Base):
        __tablename__ = "items"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]

    db = Database(f"sqlite:///{db_file}")
    diff1 = db.migrate(Item)
    assert not diff1.is_empty
    assert inspect(db).has_table("items")

    # Calling migrate again with no changes is a no-op
    diff2 = db.migrate(Item)
    assert diff2.is_empty

    # CLI commands work end-to-end
    assert cli_main(["migrate", "--url", f"sqlite:///{db_file}", "--dir", str(mig_dir), "init"]) == 0
    assert (
        cli_main(
            [
                "migrate",
                "--url",
                f"sqlite:///{db_file}",
                "--dir",
                str(mig_dir),
                "revision",
                "-m",
                "custom",
                "--no-autogenerate",
            ]
        )
        == 0
    )
    mig_files = list(mig_dir.glob("0001_*.py"))
    assert len(mig_files) == 1
    mig_files[0].write_text(
        'revision = "0001"\n'
        'down_revision = None\n'
        'message = "custom"\n'
        "from rusty_alchemy import Column, Integer\n"
        "def upgrade(op):\n"
        '    op.add_column("items", Column("qty", Integer, nullable=False, default=1))\n'
        "def downgrade(op):\n"
        '    op.drop_column("items", "qty")\n',
        encoding="utf-8",
    )
    assert cli_main(["migrate", "--url", f"sqlite:///{db_file}", "--dir", str(mig_dir), "upgrade"]) == 0
    assert cli_main(["migrate", "--url", f"sqlite:///{db_file}", "--dir", str(mig_dir), "current"]) == 0
    out = capsys.readouterr().out
    assert "0001" in out
    assert "qty" in {c["name"] for c in inspect(db).get_columns("items")}
    db.close()
