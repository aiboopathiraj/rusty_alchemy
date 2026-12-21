from __future__ import annotations

import weakref
from collections.abc import Callable
from typing import Any

from rusty_alchemy._core import Connection, and_, delete, insert, select
from rusty_alchemy.event import dispatch_orm_event
from rusty_alchemy.exc import ArgumentError


def hydrate_stmt(
    executor: Any,
    stmt: Any,
    model_cls: type[Any],
    *,
    db_ref: weakref.ref[Any] | None = None,
) -> list[Any]:
    """Execute a statement and hydrate Model instances cleanly in Rust."""
    res = executor.execute(stmt)
    return list(
        res.hydrate_models(
            model_cls,
            bool_cols=model_cls.__ra_bool_cols__,
            json_cols=model_cls.__ra_json_cols__,
            datetime_cols=model_cls.__ra_datetime_cols__,
            date_cols=model_cls.__ra_date_cols__,
            uuid_cols=model_cls.__ra_uuid_cols__,
            db_ref=db_ref,
        )
    )


def eager_load_includes(
    executor: Any,
    model_cls: type[Any],
    instances: list[Any],
    includes: list[str],
    *,
    db_ref: weakref.ref[Any] | None = None,
    track_fn: Callable[[Any], Any] | None = None,
) -> None:
    """Batch-load O2M, M2O, and M2M relationships for hydrated instances without N+1 queries."""
    for rel_name in includes:
        rel_attr = model_cls.__ra_relationships__.get(rel_name)
        if rel_attr is None:
            raise ArgumentError(
                f"Model '{model_cls.__name__}' has no relationship '{rel_name}'"
            )

        if rel_attr.is_m2m:
            target_cls, join_table, owner_pk, left_col, right_col, target_pk = (
                rel_attr.resolve_secondary()
            )
            key_values = _unique_keys(instances, owner_pk)
            if not key_values:
                for inst in instances:
                    inst.__dict__[rel_name] = []
                continue

            assoc_rows = executor.execute(
                select(join_table.c[left_col], join_table.c[right_col]).where(
                    join_table.c[left_col].in_(key_values)
                )
            ).all()

            owner_to_targets: dict[Any, list[Any]] = {}
            target_ids: list[Any] = []
            seen_target_ids: set[Any] = set()
            for row in assoc_rows:
                l_val, r_val = row[0], row[1]
                owner_to_targets.setdefault(l_val, []).append(r_val)
                if r_val is not None and r_val not in seen_target_ids:
                    seen_target_ids.add(r_val)
                    target_ids.append(r_val)

            if not target_ids:
                for inst in instances:
                    inst.__dict__[rel_name] = []
                continue

            loaded = hydrate_stmt(
                executor,
                select(target_cls).where(target_cls.__ra_columns__[target_pk].in_(target_ids)),
                target_cls,
                db_ref=db_ref,
            )
            if track_fn is not None:
                loaded = [track_fn(t) for t in loaded]
            by_target = {t.__dict__.get(target_pk): t for t in loaded}
            bp = rel_attr.info.back_populates
            for inst in instances:
                rids = owner_to_targets.get(inst.__dict__.get(owner_pk), [])
                linked = [by_target[rid] for rid in rids if rid in by_target]
                inst.__dict__[rel_name] = linked
                if bp:
                    for tgt in linked:
                        bp_list = tgt.__dict__.setdefault(bp, [])
                        if not any(existing is inst for existing in bp_list):
                            bp_list.append(inst)
            continue

        target_cls, local_col, remote_col, is_many = rel_attr.resolve_link()
        key_values = _unique_keys(instances, local_col)
        if not key_values:
            for inst in instances:
                inst.__dict__[rel_name] = [] if is_many else None
            continue

        remote_column = target_cls.__ra_columns__[remote_col]
        loaded = hydrate_stmt(
            executor,
            select(target_cls).where(remote_column.in_(key_values)),
            target_cls,
            db_ref=db_ref,
        )
        if track_fn is not None:
            loaded = [track_fn(t) for t in loaded]

        if is_many:
            grouped: dict[Any, list[Any]] = {}
            for child in loaded:
                fk_val = child.__dict__.get(remote_col)
                grouped.setdefault(fk_val, []).append(child)
            bp = rel_attr.info.back_populates
            for inst in instances:
                children = grouped.get(inst.__dict__.get(local_col), [])
                inst.__dict__[rel_name] = children
                if bp:
                    for ch in children:
                        ch.__dict__[bp] = inst
        else:
            by_key: dict[Any, Any] = {
                parent.__dict__.get(remote_col): parent for parent in loaded
            }
            for inst in instances:
                inst.__dict__[rel_name] = by_key.get(inst.__dict__.get(local_col))


def _unique_keys(instances: list[Any], col_name: str) -> list[Any]:
    keys: list[Any] = []
    seen: set[Any] = set()
    for inst in instances:
        val = inst.__dict__.get(col_name)
        if val is not None and val not in seen:
            seen.add(val)
            keys.append(val)
    return keys


def capture_rel_snapshot(instance: Any) -> dict[str, tuple[tuple[int, Any], ...]]:
    """Snapshot loaded collection relationships for Session mutation detection."""
    snap: dict[str, tuple[tuple[int, Any], ...]] = {}
    for rel_name, rel_attr in instance.__class__.__ra_relationships__.items():
        if not rel_attr.is_many or rel_name not in instance.__dict__:
            continue
        target_cls = rel_attr.resolve_target()
        pk_col = target_cls.__ra_pk_col__
        items = instance.__dict__.get(rel_name) or []
        snap[rel_name] = tuple(
            (id(item), item.__dict__.get(pk_col) if pk_col else None) for item in items
        )
    return snap


def sync_instance_relationships(
    conn: Connection,
    instance: Any,
    *,
    db_ref: weakref.ref[Any] | None,
    save_fn: Callable[[Any], None],
    delete_fn: Callable[[Any], int],
) -> None:
    """Persist pending children, sync M2M secondary rows, and delete orphans."""
    cls = instance.__class__
    for rel_name, rel_attr in cls.__ra_relationships__.items():
        if not rel_attr.is_many or rel_name not in instance.__dict__:
            continue

        if rel_attr.is_m2m:
            target_cls, join_table, owner_pk, left_col, right_col, target_pk = (
                rel_attr.resolve_secondary()
            )
            owner_val = instance.__dict__.get(owner_pk)
            if owner_val is None:
                continue
            targets = list(instance.__dict__.get(rel_name) or [])
            for tgt in targets:
                if tgt.__dict__.get(target_pk) is None or tgt.__dict__.get("_ra_db") is None:
                    save_fn(tgt)

            desired_ids: list[Any] = []
            seen_ids: set[Any] = set()
            for tgt in targets:
                tid = tgt.__dict__.get(target_pk)
                if tid is not None and tid not in seen_ids:
                    seen_ids.add(tid)
                    desired_ids.append(tid)

            existing_ids = conn.execute(
                select(join_table.c[right_col]).where(join_table.c[left_col] == owner_val)
            ).scalars().all()
            existing_set = set(existing_ids)

            to_delete = [eid for eid in existing_ids if eid not in seen_ids]
            to_add = [did for did in desired_ids if did not in existing_set]

            if to_delete:
                conn.execute(
                    delete(join_table).where(
                        and_(
                            join_table.c[left_col] == owner_val,
                            join_table.c[right_col].in_(to_delete),
                        )
                    )
                )
            if to_add:
                conn.execute(
                    insert(join_table),
                    [{left_col: owner_val, right_col: did} for did in to_add],
                )
            continue

        # One-to-many
        target_cls, local_col, remote_col, _ = rel_attr.resolve_link()
        parent_key = instance.__dict__.get(local_col)
        if parent_key is None:
            continue
        children = list(instance.__dict__.get(rel_name) or [])
        for child in children:
            child.__dict__[remote_col] = parent_key
            save_fn(child)

        if rel_attr.has_delete_orphan and target_cls.__ra_pk_col__ is not None:
            target_pk = target_cls.__ra_pk_col__
            kept_ids = {
                ch.__dict__.get(target_pk)
                for ch in children
                if ch.__dict__.get(target_pk) is not None
            }
            existing_children = hydrate_stmt(
                conn,
                select(target_cls).where(target_cls.__ra_columns__[remote_col] == parent_key),
                target_cls,
                db_ref=db_ref,
            )
            for orphan in existing_children:
                if orphan.__dict__.get(target_pk) not in kept_ids:
                    delete_fn(orphan)


def cascade_delete_instance(
    conn: Connection,
    instance: Any,
    *,
    db_ref: weakref.ref[Any] | None = None,
    on_deleted_fn: Callable[[Any], None] | None = None,
) -> int:
    """Delete an ORM instance, cascading delete/M2M cleanup and firing delete events."""
    cls = instance.__class__
    pk_col = cls.__ra_pk_col__
    if pk_col is None:
        raise ArgumentError(f"Model '{cls.__name__}' does not define a primary_key")
    pk_val = instance.__dict__.get(pk_col)
    if pk_val is None:
        return 0

    dispatch_orm_event("before_delete", conn, instance)

    for _rel_name, rel_attr in cls.__ra_relationships__.items():
        if rel_attr.is_m2m:
            _t, join_table, owner_pk, left_col, _rc, _tp = rel_attr.resolve_secondary()
            owner_val = instance.__dict__.get(owner_pk)
            if owner_val is not None:
                conn.execute(delete(join_table).where(join_table.c[left_col] == owner_val))
        elif rel_attr.is_many and rel_attr.has_delete_cascade:
            target_cls, local_col, remote_col, _ = rel_attr.resolve_link()
            parent_key = instance.__dict__.get(local_col)
            if parent_key is not None:
                children = hydrate_stmt(
                    conn,
                    select(target_cls).where(target_cls.__ra_columns__[remote_col] == parent_key),
                    target_cls,
                    db_ref=db_ref,
                )
                for child in children:
                    cascade_delete_instance(
                        conn, child, db_ref=db_ref, on_deleted_fn=on_deleted_fn
                    )

    res = conn.execute(delete(cls.__table__).where(cls.__ra_columns__[pk_col] == pk_val))
    if on_deleted_fn is not None:
        on_deleted_fn(instance)
    dispatch_orm_event("after_delete", conn, instance)
    return int(res.rowcount)
