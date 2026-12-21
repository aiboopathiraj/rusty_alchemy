from __future__ import annotations

import datetime
import json
import uuid
import weakref
from collections.abc import Callable, Sequence
from typing import Any

from rusty_alchemy._aliasing import aliased
from rusty_alchemy._core import Connection, and_, delete, insert, update
from rusty_alchemy._select import select
from rusty_alchemy.event import dispatch_orm_event
from rusty_alchemy.exc import ArgumentError
from rusty_alchemy.model import (
    model_is_single_autoinc_pk,
    model_pk_cols,
    model_pk_tuple,
    model_pk_where,
)

_IN_CHUNK_SIZE = 500


def _chunked(items: list[Any], size: int = _IN_CHUNK_SIZE) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _coerce_col_value(val: Any, model_cls: type[Any], idx: int) -> Any:
    if val is None:
        return None
    if idx < len(model_cls.__ra_bool_cols__) and model_cls.__ra_bool_cols__[idx]:
        return bool(val)
    if idx < len(model_cls.__ra_json_cols__) and model_cls.__ra_json_cols__[idx]:
        return json.loads(val) if isinstance(val, str) else val
    if idx < len(model_cls.__ra_datetime_cols__) and model_cls.__ra_datetime_cols__[idx]:
        return datetime.datetime.fromisoformat(val) if isinstance(val, str) else val
    if idx < len(model_cls.__ra_date_cols__) and model_cls.__ra_date_cols__[idx]:
        return datetime.date.fromisoformat(val) if isinstance(val, str) else val
    if idx < len(model_cls.__ra_uuid_cols__) and model_cls.__ra_uuid_cols__[idx]:
        return uuid.UUID(val) if isinstance(val, str) else val
    return val


def _instantiate_from_slice(
    model_cls: type[Any],
    col_names: list[str],
    values: Sequence[Any],
    *,
    db_ref: weakref.ref[Any] | None = None,
) -> Any:
    inst = model_cls.__new__(model_cls)
    d = inst.__dict__
    for idx, cname in enumerate(col_names):
        d[cname] = _coerce_col_value(values[idx], model_cls, idx)
    if db_ref is not None:
        d["_ra_db"] = db_ref
    return inst


def upgrade_polymorphic_instances(
    executor: Any,
    model_cls: type[Any],
    instances: list[Any],
) -> None:
    """Promote base polymorphic instances to concrete STI/JTI subclasses and populate JTI fields."""
    if not instances:
        return
    poly_map: dict[Any, type[Any]] | None = getattr(model_cls, "__ra_poly_map__", None)
    poly_on: str | None = getattr(model_cls, "__ra_poly_on__", None)
    if not poly_map or not poly_on:
        return

    jti_groups: dict[type[Any], list[Any]] = {}
    for inst in instances:
        ident = inst.__dict__.get(poly_on)
        sub_cls = poly_map.get(ident)
        if sub_cls is not None and sub_cls is not type(inst):
            inst.__class__ = sub_cls
            if getattr(sub_cls, "__ra_poly_kind__", None) == "joined":
                jti_groups.setdefault(sub_cls, []).append(inst)

    for sub_cls, sub_instances in jti_groups.items():
        chain = getattr(sub_cls, "__ra_poly_chain__", [sub_cls])
        for ext_cls in chain[1:]:
            pks = model_pk_cols(ext_cls)
            if len(pks) != 1:
                continue
            pk_col = pks[0]
            pk_vals = list(
                dict.fromkeys(
                    i.__dict__.get(pk_col) for i in sub_instances if i.__dict__.get(pk_col) is not None
                )
            )
            if not pk_vals:
                continue
            own_cols = [c for c in ext_cls.__ra_own_columns__]
            rows_by_pk: dict[Any, dict[str, Any]] = {}
            for chunk in _chunked(pk_vals):
                res = executor.execute(
                    select(*[ext_cls.__ra_own_columns__[c] for c in own_cols]).where(
                        ext_cls.__ra_own_columns__[pk_col].in_(chunk)
                    )
                )
                for row in res.mappings().all():
                    rows_by_pk[row[pk_col]] = row
            for inst in sub_instances:
                extra = rows_by_pk.get(inst.__dict__.get(pk_col))
                if extra:
                    for col_name, val in extra.items():
                        inst.__dict__[col_name] = val


def hydrate_stmt(
    executor: Any,
    stmt: Any,
    model_cls: type[Any],
    *,
    db_ref: weakref.ref[Any] | None = None,
) -> list[Any]:
    """Execute a statement and hydrate Model instances cleanly in Rust."""
    res = executor.execute(stmt)
    instances = list(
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
    upgrade_polymorphic_instances(executor, model_cls, instances)
    return instances


def execute_orm_select(
    executor: Any,
    stmt: Any,
    orm_model: type[Any],
    *,
    db_ref: weakref.ref[Any] | None = None,
    track_fn: Callable[[Any], Any] | None = None,
) -> list[Any]:
    """Execute a Select statement handling single-query joinedload, polymorphic hydration, and selectin."""
    includes = list(getattr(stmt, "_includes", []))
    joined_rels: list[str] = []
    selectin_rels: list[str] = []
    for inc in includes:
        if inc.startswith("joined:"):
            rel_name = inc.split(":", 1)[1]
            rel_attr = orm_model.__ra_relationships__.get(rel_name)
            if rel_attr is not None and not rel_attr.is_m2m and "." not in rel_name:
                joined_rels.append(rel_name)
            else:
                selectin_rels.append(rel_name)
        else:
            selectin_rels.append(inc)

    if not joined_rels:
        instances = hydrate_stmt(executor, stmt, orm_model, db_ref=db_ref)
        if track_fn is not None:
            instances = [track_fn(inst) for inst in instances]
        if selectin_rels and instances:
            eager_load_includes(
                executor,
                orm_model,
                instances,
                selectin_rels,
                db_ref=db_ref,
                track_fn=track_fn,
            )
        return instances

    # Build a single LEFT OUTER JOIN query covering all joinedload targets
    root_col_names = list(orm_model.__ra_columns__.keys())
    root_col_count = len(root_col_names)
    joined_stmt = stmt
    join_meta: list[tuple[str, Any, bool, str | None, str, list[str], int]] = []
    offset = root_col_count

    for idx, rel_name in enumerate(joined_rels):
        rel_attr = orm_model.__ra_relationships__.get(rel_name)
        if rel_attr is None:
            raise ArgumentError(
                f"Model '{orm_model.__name__}' has no relationship '{rel_name}'"
            )
        target_cls, local_col, remote_col, is_many = rel_attr.resolve_link()
        alias_obj = aliased(target_cls, name=f"__ra_jt_{idx}_{rel_name}")
        prefix = f"__ra_j_{idx}__"
        on_clause = orm_model.__ra_columns__[local_col] == getattr(alias_obj, remote_col)
        joined_stmt = joined_stmt._with_joined_relation(alias_obj, on_clause, prefix)
        target_cols = list(target_cls.__ra_columns__.keys())
        join_meta.append(
            (rel_name, target_cls, is_many, rel_attr.info.back_populates, prefix, target_cols, offset)
        )
        offset += len(target_cols)

    res = executor.execute(joined_stmt)
    raw_rows = res.tuples()

    parents_by_key: dict[Any, Any] = {}
    ordered_parents: list[Any] = []
    seen_child_keys: dict[tuple[Any, str], set[Any]] = {}

    for row_vals in raw_rows:
        parent_inst = _instantiate_from_slice(
            orm_model, root_col_names, row_vals[:root_col_count], db_ref=db_ref
        )
        pk_key = model_pk_tuple(parent_inst)
        dedup_key = pk_key if pk_key is not None else id(parent_inst)
        existing_parent = parents_by_key.get(dedup_key)
        if existing_parent is None:
            if track_fn is not None:
                parent_inst = track_fn(parent_inst)
            parents_by_key[dedup_key] = parent_inst
            ordered_parents.append(parent_inst)
            existing_parent = parent_inst
            for rel_name, _tc, is_many, *_ in join_meta:
                existing_parent.__dict__[rel_name] = [] if is_many else None
                if is_many:
                    seen_child_keys[(dedup_key, rel_name)] = set()

        for rel_name, target_cls, is_many, bp, _prefix, t_cols, start in join_meta:
            sub_slice = row_vals[start : start + len(t_cols)]
            if all(v is None for v in sub_slice):
                continue
            child_inst = _instantiate_from_slice(target_cls, t_cols, sub_slice, db_ref=db_ref)
            if track_fn is not None:
                child_inst = track_fn(child_inst)
            if is_many:
                ckey = model_pk_tuple(child_inst) or id(child_inst)
                seen_set = seen_child_keys[(dedup_key, rel_name)]
                if ckey not in seen_set:
                    seen_set.add(ckey)
                    existing_parent.__dict__[rel_name].append(child_inst)
            else:
                existing_parent.__dict__[rel_name] = child_inst
            if bp:
                child_inst.__dict__[bp] = existing_parent

    upgrade_polymorphic_instances(executor, orm_model, ordered_parents)
    if selectin_rels and ordered_parents:
        eager_load_includes(
            executor,
            orm_model,
            ordered_parents,
            selectin_rels,
            db_ref=db_ref,
            track_fn=track_fn,
        )
    return ordered_parents


def eager_load_includes(
    executor: Any,
    model_cls: type[Any],
    instances: list[Any],
    includes: list[str],
    *,
    db_ref: weakref.ref[Any] | None = None,
    track_fn: Callable[[Any], Any] | None = None,
) -> None:
    """Batch-load O2M, M2O, M2M, and nested dotted relationships without N+1 queries."""
    grouped_paths: dict[str, list[str]] = {}
    for raw_path in includes:
        path = raw_path.split(":", 1)[1] if ":" in raw_path else raw_path
        if "." in path:
            head, tail = path.split(".", 1)
            grouped_paths.setdefault(head, []).append(tail)
        else:
            grouped_paths.setdefault(path, [])

    for rel_name, sub_paths in grouped_paths.items():
        rel_attr = model_cls.__ra_relationships__.get(rel_name)
        if rel_attr is None:
            raise ArgumentError(
                f"Model '{model_cls.__name__}' has no relationship '{rel_name}'"
            )

        loaded_targets: list[Any] = []
        if rel_attr.is_m2m:
            target_cls, join_table, owner_pk, left_col, right_col, target_pk = (
                rel_attr.resolve_secondary()
            )
            key_values = _unique_keys(instances, owner_pk)
            if not key_values:
                for inst in instances:
                    inst.__dict__[rel_name] = []
                continue

            owner_to_targets: dict[Any, list[Any]] = {}
            target_ids: list[Any] = []
            seen_target_ids: set[Any] = set()
            for chunk in _chunked(key_values):
                assoc_rows = executor.execute(
                    select(join_table.c[left_col], join_table.c[right_col]).where(
                        join_table.c[left_col].in_(chunk)
                    )
                ).all()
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

            loaded: list[Any] = []
            for chunk in _chunked(target_ids):
                loaded.extend(
                    hydrate_stmt(
                        executor,
                        select(target_cls).where(target_cls.__ra_columns__[target_pk].in_(chunk)),
                        target_cls,
                        db_ref=db_ref,
                    )
                )
            if track_fn is not None:
                loaded = [track_fn(t) for t in loaded]
            loaded_targets = loaded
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
        else:
            target_cls, local_col, remote_col, is_many = rel_attr.resolve_link()
            key_values = _unique_keys(instances, local_col)
            if not key_values:
                for inst in instances:
                    inst.__dict__[rel_name] = [] if is_many else None
                continue

            remote_column = target_cls.__ra_columns__[remote_col]
            loaded = []
            for chunk in _chunked(key_values):
                loaded.extend(
                    hydrate_stmt(
                        executor,
                        select(target_cls).where(remote_column.in_(chunk)),
                        target_cls,
                        db_ref=db_ref,
                    )
                )
            if track_fn is not None:
                loaded = [track_fn(t) for t in loaded]
            loaded_targets = loaded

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

        if sub_paths and loaded_targets:
            unique_sub_paths = list(dict.fromkeys(sub_paths))
            eager_load_includes(
                executor,
                rel_attr.resolve_target(),
                loaded_targets,
                unique_sub_paths,
                db_ref=db_ref,
                track_fn=track_fn,
            )


def _unique_keys(instances: list[Any], col_name: str) -> list[Any]:
    keys: list[Any] = []
    seen: set[Any] = set()
    for inst in instances:
        val = inst.__dict__.get(col_name)
        if val is not None and val not in seen:
            seen.add(val)
            keys.append(val)
    return keys


def insert_model_row(
    conn: Connection,
    instance: Any,
    db_weak: weakref.ref[Any] | None,
) -> None:
    """Insert a Model row supporting single PK, composite PK, STI, and JTI hierarchies."""
    cls = instance.__class__
    dispatch_orm_event("before_insert", conn, instance)

    if getattr(cls, "__ra_poly_kind__", None) == "joined":
        chain = getattr(cls, "__ra_poly_chain__", [cls])
        root_cls = chain[0]
        root_pks = model_pk_cols(root_cls)
        root_payload = {
            c: instance.__dict__.get(c)
            for c in root_cls.__ra_own_columns__
            if not (len(root_pks) == 1 and c == root_pks[0] and instance.__dict__.get(c) is None)
        }
        if model_is_single_autoinc_pk(root_cls) and instance.__dict__.get(root_pks[0]) is None:
            new_pk = conn.execute(
                insert(root_cls.__table__)
                .values(root_payload)
                .returning(root_cls.__ra_own_columns__[root_pks[0]])
            ).scalar_one()
            instance.__dict__[root_pks[0]] = new_pk
        else:
            conn.execute(insert(root_cls.__table__).values(root_payload))

        for sub_cls in chain[1:]:
            sub_payload = {c: instance.__dict__.get(c) for c in sub_cls.__ra_own_columns__}
            conn.execute(insert(sub_cls.__table__).values(sub_payload))
    else:
        pks = model_pk_cols(cls)
        single_auto = model_is_single_autoinc_pk(cls)
        pk_col = pks[0] if len(pks) == 1 else None
        payload: dict[str, Any] = {}
        for col_name in cls.__ra_columns__:
            val = instance.__dict__.get(col_name)
            if pk_col is not None and col_name == pk_col and val is None:
                continue
            payload[col_name] = val

        if single_auto and pk_col is not None and instance.__dict__.get(pk_col) is None:
            new_pk = conn.execute(
                insert(cls.__table__)
                .values(payload)
                .returning(cls.__ra_columns__[pk_col])
            ).scalar_one()
            instance.__dict__[pk_col] = new_pk
        else:
            conn.execute(insert(cls.__table__).values(payload))

    if db_weak is not None:
        instance.__dict__["_ra_db"] = db_weak
    dispatch_orm_event("after_insert", conn, instance)


def update_model_row(
    conn: Connection,
    instance: Any,
    update_data: dict[str, Any],
) -> int:
    """Update a Model row across single, composite PK, STI, or JTI tables."""
    cls = instance.__class__
    if not update_data:
        return 0
    if getattr(cls, "__ra_poly_kind__", None) == "joined":
        total = 0
        for part_cls in getattr(cls, "__ra_poly_chain__", [cls]):
            pks = set(model_pk_cols(part_cls))
            part_vals = {
                k: v for k, v in update_data.items() if k in part_cls.__ra_own_columns__ and k not in pks
            }
            if part_vals:
                pred = model_pk_where(part_cls, instance)
                if pred is not None:
                    res = conn.execute(update(part_cls.__table__).where(pred).values(part_vals))
                    total = max(total, int(res.rowcount))
        return total

    pred = model_pk_where(cls, instance)
    if pred is None:
        return 0
    res = conn.execute(update(cls.__table__).where(pred).values(update_data))
    return int(res.rowcount)


def capture_rel_snapshot(instance: Any) -> dict[str, tuple[tuple[int, Any], ...]]:
    """Snapshot loaded collection relationships for Session mutation detection."""
    snap: dict[str, tuple[tuple[int, Any], ...]] = {}
    for rel_name, rel_attr in instance.__class__.__ra_relationships__.items():
        if not rel_attr.is_many or rel_name not in instance.__dict__:
            continue
        items = instance.__dict__.get(rel_name) or []
        snap[rel_name] = tuple((id(item), model_pk_tuple(item)) for item in items)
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
            _t, join_table, owner_pk, left_col, right_col, target_pk = (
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

        target_cls, local_col, remote_col, _ = rel_attr.resolve_link()
        parent_key = instance.__dict__.get(local_col)
        if parent_key is None:
            continue
        children = list(instance.__dict__.get(rel_name) or [])
        for child in children:
            child.__dict__[remote_col] = parent_key
            save_fn(child)

        if rel_attr.has_delete_orphan and model_pk_cols(target_cls):
            kept_keys = {k for ch in children if (k := model_pk_tuple(ch)) is not None}
            existing_children = hydrate_stmt(
                conn,
                select(target_cls).where(target_cls.__ra_columns__[remote_col] == parent_key),
                target_cls,
                db_ref=db_ref,
            )
            for orphan in existing_children:
                if model_pk_tuple(orphan) not in kept_keys:
                    delete_fn(orphan)


def cascade_delete_instance(
    conn: Connection,
    instance: Any,
    *,
    db_ref: weakref.ref[Any] | None = None,
    on_deleted_fn: Callable[[Any], None] | None = None,
) -> int:
    """Delete an ORM instance, cascading delete/M2M/JTI cleanup and firing delete events."""
    cls = instance.__class__
    pks = model_pk_cols(cls)
    if not pks:
        raise ArgumentError(f"Model '{cls.__name__}' does not define a primary_key")
    pred = model_pk_where(cls, instance)
    if pred is None:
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

    if getattr(cls, "__ra_poly_kind__", None) == "joined":
        deleted_count = 0
        for part_cls in reversed(getattr(cls, "__ra_poly_chain__", [cls])):
            part_pred = model_pk_where(part_cls, instance)
            if part_pred is not None:
                res = conn.execute(delete(part_cls.__table__).where(part_pred))
                deleted_count = max(deleted_count, int(res.rowcount))
    else:
        res = conn.execute(delete(cls.__table__).where(pred))
        deleted_count = int(res.rowcount)

    if on_deleted_fn is not None:
        on_deleted_fn(instance)
    dispatch_orm_event("after_delete", conn, instance)
    return deleted_count
