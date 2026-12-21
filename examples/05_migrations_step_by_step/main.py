"""Beginner Example 05: Live Schema Diffing, db.migrate(), and Versioned Migrator."""

from __future__ import annotations

import tempfile
from pathlib import Path

from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    Migrator,
    diff_schema,
    inspect,
    mapped_column,
)


def main(work_dir: Path | None = None) -> None:
    if work_dir is None:
        with tempfile.TemporaryDirectory() as tmp:
            main(Path(tmp))
        return

    mig_dir = work_dir / "migrations"
    db = Database(f"sqlite:///{work_dir / 'app.db'}")
    try:
        migrator = Migrator(db, migrations_dir=mig_dir)

        # Schema v1: initial Users table
        class BaseV1(DeclarativeBase):
            metadata = MetaData()

        class UserV1(BaseV1):
            __tablename__ = "users"
            id: Mapped[int] = mapped_column(primary_key=True)
            name: Mapped[str]

        # Generate and apply migration 0001
        mig1 = migrator.makemigrations("create users table", metadata=BaseV1.metadata)
        print("Created migration:", mig1.name)
        print("Applied:", migrator.upgrade(), "| Current revision:", migrator.current())

        db.execute('INSERT INTO "users" ("name") VALUES (?)', ("Alice",))

        # Schema v2: add `role` column with a default and an index
        class BaseV2(DeclarativeBase):
            metadata = MetaData()

        class UserV2(BaseV2):
            __tablename__ = "users"
            id: Mapped[int] = mapped_column(primary_key=True)
            name: Mapped[str]
            role: Mapped[str] = mapped_column(default="member", index=True)

        diff = diff_schema(db, BaseV2.metadata)
        print("Detected new columns:", [col.name for _, col in diff.add_columns])

        mig2 = migrator.makemigrations("add user role", metadata=BaseV2.metadata)
        print("Created migration:", mig2.name)
        print("Applied:", migrator.upgrade(), "| Current revision:", migrator.current())
        print(
            "Live columns now:",
            [c["name"] for c in inspect(db).get_columns("users")],
        )

        # Roll back migration 0002 cleanly
        print("Rolled back:", migrator.downgrade("-1"), "| Current revision:", migrator.current())
    finally:
        db.close()


if __name__ == "__main__":
    main()
