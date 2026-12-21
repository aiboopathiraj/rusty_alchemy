from __future__ import annotations

from typing import Any

from rusty_alchemy._core import Select
from rusty_alchemy._core import select as _core_select


def _jti_join_on(base_cls: type[Any], sub_cls: type[Any]) -> Any:
    base_tbl = base_cls.__table__
    sub_tbl = sub_cls.__table__
    base_cols = base_cls.__ra_own_columns__
    sub_cols = sub_cls.__ra_own_columns__

    # Prefer explicit FK from sub table to base table
    for col_name, col in sub_cols.items():
        fk = col.foreign_key
        if fk is not None and fk.target.startswith(f"{base_tbl.name}."):
            ref_col = fk.target.split(".", 1)[1]
            return sub_tbl.c[col_name] == base_tbl.c[ref_col]

    # Fall back to matching primary key name
    for pk_name in getattr(sub_cls, "__ra_pk_cols__", ()):
        if pk_name in base_cols and pk_name in sub_cols:
            return sub_tbl.c[pk_name] == base_tbl.c[pk_name]

    raise ValueError(
        f"Cannot determine join condition between '{base_cls.__name__}' and '{sub_cls.__name__}'"
    )


def select(*entities: Any) -> Select:
    """Create a Select statement supporting polymorphic STI filters and JTI joins."""
    if len(entities) == 1:
        ent = entities[0]
        if isinstance(ent, type):
            poly_kind = getattr(ent, "__ra_poly_kind__", None)
            poly_base = getattr(ent, "__ra_poly_base__", None)
            poly_on = getattr(ent, "__ra_poly_on__", None)
            poly_id = getattr(ent, "__ra_poly_identity__", None)
            is_root = poly_base is ent
            if poly_kind == "joined":
                chain: list[type[Any]] = list(getattr(ent, "__ra_poly_chain__", [ent]))
                cols = [ent.__ra_columns__[c] for c in ent.__ra_columns__]
                stmt = _core_select(*cols).select_from(chain[0].__table__)
                for prev_cls, cur_cls in zip(chain[:-1], chain[1:], strict=True):
                    stmt = stmt.join(cur_cls.__table__, _jti_join_on(prev_cls, cur_cls))
                if not is_root and poly_on and poly_id is not None:
                    stmt = stmt.where(ent.__ra_columns__[poly_on] == poly_id)
                return stmt._with_orm_model(ent)
            if poly_kind == "single" and not is_root and poly_on and poly_id is not None:
                return _core_select(ent).where(ent.__ra_columns__[poly_on] == poly_id)
    return _core_select(*entities)


__all__ = ["select"]
