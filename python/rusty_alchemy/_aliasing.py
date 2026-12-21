from __future__ import annotations

from typing import Any

from rusty_alchemy._core import AliasedTable, ColumnCollection, Table, aliased_table
from rusty_alchemy.exc import ArgumentError


class _AliasedModel:
    """SQLAlchemy-compatible aliased(Model) wrapper for self-joins and aliased queries."""

    def __init__(self, model_cls: type[Any], aliased_tbl: AliasedTable) -> None:
        self._model_cls = model_cls
        self._aliased_table = aliased_tbl
        self.__tablename__ = model_cls.__tablename__
        self.__name__ = aliased_tbl.alias
        self.c: ColumnCollection = aliased_tbl.c
        self.col: ColumnCollection = aliased_tbl.c

    def __getattr__(self, name: str) -> Any:
        try:
            return getattr(self._aliased_table.c, name)
        except AttributeError:
            for base in self._model_cls.__mro__:
                if name in base.__dict__:
                    raw = base.__dict__[name]
                    if hasattr(raw, "__ra_hybrid_expr__"):
                        return raw.__ra_hybrid_expr__(self)
            raise AttributeError(
                f"Aliased model '{self.__name__}' ({self._model_cls.__name__}) has no attribute '{name}'"
            ) from None

    def __repr__(self) -> str:
        return f"Aliased({self._model_cls.__name__} as {self.__name__})"


def aliased(target: Any, name: str | None = None) -> AliasedTable | _AliasedModel:
    """Create a table or ORM model alias for self-joins and multi-reference queries."""
    if isinstance(target, AliasedTable):
        return aliased_table(target, name=name)
    if isinstance(target, Table):
        return aliased_table(target, name=name)
    table = getattr(target, "__table__", None)
    if isinstance(table, Table):
        return _AliasedModel(target, aliased_table(table, name=name))
    raise ArgumentError(
        f"aliased() expected a Table or ORM Model class, got {target!r}"
    )


__all__ = ["AliasedTable", "_AliasedModel", "aliased"]
