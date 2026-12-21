from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rusty_alchemy._core import Column, ForeignKey, Index, MetaData, Table
from rusty_alchemy.types import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Uuid,
)


def _sql_type_to_engine(type_str: str) -> Any:
    up = (type_str or "TEXT").upper().strip()
    if up.startswith("VARCHAR(") and up.endswith(")"):
        try:
            length = int(up[8:-1])
            return String(length)
        except ValueError:
            return String
    if "INT" in up:
        if "BIG" in up:
            return BigInteger
        if "SMALL" in up:
            return SmallInteger
        if "TINYINT(1)" in up:
            return Boolean
        return Integer
    if "BOOL" in up:
        return Boolean
    if "REAL" in up or "FLOAT" in up or "DOUBLE" in up:
        return Float
    if "NUMERIC" in up or "DECIMAL" in up:
        return Numeric
    if "BLOB" in up or "BYTEA" in up:
        return LargeBinary
    if "JSON" in up:
        return JSON
    if "UUID" in up:
        return Uuid
    if "DATETIME" in up or "TIMESTAMP" in up:
        return DateTime
    if up == "DATE":
        return Date
    if "TEXT" in up:
        return Text
    return String


def _reflect_single_table(
    name: str,
    metadata: MetaData | None,
    bind: Any,
) -> Table:
    from rusty_alchemy.inspection import Inspector

    insp = Inspector(bind)
    if not insp.has_table(name):
        from rusty_alchemy.exc import NoResultFound

        raise NoResultFound(f"Table '{name}' does not exist in database")

    col_infos = insp.get_columns(name)
    fk_infos = insp.get_foreign_keys(name)
    idx_infos = insp.get_indexes(name)

    fk_by_col: dict[str, ForeignKey] = {}
    for fk in fk_infos:
        if fk["constrained_columns"] and fk["referred_columns"]:
            c_col = fk["constrained_columns"][0]
            ref = f"{fk['referred_table']}.{fk['referred_columns'][0]}"
            on_del = fk.get("ondelete")
            on_upd = fk.get("onupdate")
            fk_by_col[c_col] = ForeignKey(
                ref,
                ondelete=None if on_del == "NO ACTION" else on_del,
                onupdate=None if on_upd == "NO ACTION" else on_upd,
            )

    indexed_single: set[str] = set()
    unique_single: set[str] = set()
    for idx in idx_infos:
        cols_in_idx = idx["column_names"]
        if len(cols_in_idx) == 1:
            if idx["unique"] and not str(idx["name"]).startswith("sqlite_autoindex_"):
                unique_single.add(cols_in_idx[0])
            elif not idx["unique"]:
                indexed_single.add(cols_in_idx[0])

    pk_count = sum(1 for c in col_infos if c["primary_key"] > 0)
    cols: list[Column | Index] = []
    for c in col_infos:
        cname = str(c["name"])
        is_pk = c["primary_key"] > 0
        cols.append(
            Column(
                cname,
                _sql_type_to_engine(str(c["type"])),
                primary_key=is_pk,
                autoincrement=is_pk and pk_count == 1,
                nullable=bool(c["nullable"]) if not is_pk else False,
                unique=cname in unique_single,
                index=cname in indexed_single,
                server_default=str(c["default"]) if c["default"] is not None else None,
                foreign_key=fk_by_col.get(cname),
            )
        )

    tbl = Table(name, metadata, *cols)
    return tbl


def _reflect_metadata_into(
    metadata: MetaData,
    bind: Any,
    only: list[str] | tuple[str, ...] | set[str] | Callable[[str, MetaData], bool] | None = None,
) -> None:
    from rusty_alchemy.inspection import Inspector

    insp = Inspector(bind)
    names = insp.get_table_names()
    for tname in names:
        if tname == "_rusty_alchemy_migrations":
            continue
        if only is not None:
            if callable(only) and not only(tname, metadata):
                continue
            if not callable(only) and tname not in only:
                continue
        _reflect_single_table(tname, metadata, bind)


def reflect_table(name: str, metadata: MetaData | None, bind: Any) -> Table:
    """Reflect a single database table definition from a live Engine/Connection/Database."""
    return _reflect_single_table(name, metadata, bind)


__all__ = [
    "Column",
    "ForeignKey",
    "Index",
    "MetaData",
    "Table",
    "_reflect_metadata_into",
    "_reflect_single_table",
    "reflect_table",
]
