from __future__ import annotations

from typing import Any

from rusty_alchemy._core import Connection, Engine, Table
from rusty_alchemy.db import Database
from rusty_alchemy.exc import ArgumentError
from rusty_alchemy.model import Model


class Inspector:
    """SQLAlchemy-compatible runtime schema inspector for Engine/Connection/Database."""

    def __init__(self, bind: Engine | Connection | Database) -> None:
        if isinstance(bind, Database):
            self._bind: Engine | Connection = bind.engine
        else:
            self._bind = bind

    def get_table_names(self) -> list[str]:
        rows = self._bind.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).scalars().all()
        return list(rows)

    def has_table(self, table_name: str) -> bool:
        row = self._bind.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).first()
        return row is not None

    def get_columns(self, table_name: str) -> list[dict[str, Any]]:
        safe_name = table_name.replace('"', '""')
        rows = self._bind.execute(f'PRAGMA table_info("{safe_name}")').all()
        return [
            {
                "name": r[1],
                "type": r[2],
                "nullable": not bool(r[3]),
                "default": r[4],
                "primary_key": int(r[5]),
            }
            for r in rows
        ]

    def get_pk_constraint(self, table_name: str) -> dict[str, Any]:
        cols = [c["name"] for c in self.get_columns(table_name) if c["primary_key"] > 0]
        return {"constrained_columns": cols}

    def get_foreign_keys(self, table_name: str) -> list[dict[str, Any]]:
        safe_name = table_name.replace('"', '""')
        rows = self._bind.execute(f'PRAGMA foreign_key_list("{safe_name}")').all()
        return [
            {
                "referred_table": r[2],
                "constrained_columns": [r[3]],
                "referred_columns": [r[4]],
                "onupdate": r[5],
                "ondelete": r[6],
            }
            for r in rows
        ]

    def get_indexes(self, table_name: str) -> list[dict[str, Any]]:
        safe_name = table_name.replace('"', '""')
        rows = self._bind.execute(f'PRAGMA index_list("{safe_name}")').all()
        indexes = []
        for r in rows:
            idx_name = r[1]
            safe_idx = idx_name.replace('"', '""')
            col_rows = self._bind.execute(f'PRAGMA index_info("{safe_idx}")').all()
            indexes.append(
                {
                    "name": idx_name,
                    "unique": bool(r[2]),
                    "column_names": [c[2] for c in col_rows],
                }
            )
        return indexes


class MapperInfo:
    """SQLAlchemy-like mapper inspection view for a Model class."""

    def __init__(self, model_cls: type[Model]) -> None:
        self.class_ = model_cls
        self.local_table = model_cls.__table__
        self.mapped_table = model_cls.__table__
        self.columns = model_cls.__table__.c
        self.column_attrs = model_cls.__ra_columns__
        self.relationships = model_cls.__ra_relationships__
        pk = model_cls.__ra_pk_col__
        self.primary_key = (model_cls.__ra_columns__[pk],) if pk else ()


class InstanceState:
    """SQLAlchemy-like state inspection view for a Model instance."""

    def __init__(self, instance: Model) -> None:
        self.object = instance
        self.class_ = instance.__class__
        pk_col = self.class_.__ra_pk_col__
        pk_val = instance.__dict__.get(pk_col) if pk_col else None
        self.identity = (pk_val,) if pk_val is not None else None
        self.persistent = "_ra_db" in instance.__dict__
        self.transient = not self.persistent
        self.detached = False


def inspect(subject: Any) -> Any:
    if hasattr(subject, "sync_engine"):
        return Inspector(subject.sync_engine)
    if isinstance(subject, (Engine, Connection, Database)):
        return Inspector(subject)
    if hasattr(subject, "_db") and isinstance(subject._db, Database):
        return Inspector(subject._db)
    if isinstance(subject, Table):
        return subject
    if isinstance(subject, type) and issubclass(subject, Model):
        return MapperInfo(subject)
    if isinstance(subject, Model):
        return InstanceState(subject)
    raise ArgumentError(f"Cannot inspect object of type {type(subject).__name__}")


__all__ = ["Inspector", "InstanceState", "MapperInfo", "inspect"]
