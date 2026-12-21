from __future__ import annotations

import contextlib
import weakref
from collections.abc import Iterator, Sequence
from typing import Any, ClassVar, TypeVar

from rusty_alchemy._core import Connection, Engine, MetaData, Result, Select, insert
from rusty_alchemy._orm_sync import (
    capture_rel_snapshot,
    cascade_delete_instance,
    execute_orm_select,
    insert_model_row,
    sync_instance_relationships,
    update_model_row,
)
from rusty_alchemy._select import select
from rusty_alchemy.db import Database, ModelScalarResult
from rusty_alchemy.event import dispatch_orm_event, dispatch_session_event
from rusty_alchemy.exc import ArgumentError, MultipleResultsFound, NoResultFound
from rusty_alchemy.model import (
    Field,
    Mapped,
    Model,
    model_is_single_autoinc_pk,
    model_pk_cols,
    model_pk_key,
    model_pk_tuple,
    model_pk_where,
)

M = TypeVar("M", bound=Model)


class DeclarativeBase(Model):
    """SQLAlchemy 2.0 compatible DeclarativeBase with its own MetaData."""

    __abstract__ = True
    metadata: ClassVar[MetaData] = MetaData()


def mapped_column(*args: Any, **kwargs: Any) -> Any:
    """SQLAlchemy 2.0 compatible alias for Field(...)."""
    return Field(*args, **kwargs)


class _SessionModelResult:
    """Wraps hydrated models to match SQLAlchemy 2.0 Session.execute(select(User)) semantics."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> ModelScalarResult:
        return ModelScalarResult(self._items)

    def __iter__(self) -> Iterator[tuple[Any]]:
        for item in self._items:
            yield (item,)

    def all(self) -> list[tuple[Any]]:
        return [(item,) for item in self._items]

    def first(self) -> tuple[Any] | None:
        return (self._items[0],) if self._items else None

    def one(self) -> tuple[Any]:
        if not self._items:
            raise NoResultFound("No row was found when one was required")
        if len(self._items) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._items)}) were found when one was required"
            )
        return (self._items[0],)

    def one_or_none(self) -> tuple[Any] | None:
        if not self._items:
            return None
        if len(self._items) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._items)}) were found when one or none was required"
            )
        return (self._items[0],)

    def scalar(self) -> Any | None:
        return self._items[0] if self._items else None

    def scalar_one(self) -> Any:
        return self.one()[0]

    def scalar_one_or_none(self) -> Any | None:
        row = self.one_or_none()
        return row[0] if row is not None else None


class Session:
    """SQLAlchemy 2.0 compatible Session with identity map, dirty tracking, and Rust hydration."""

    def __init__(self, bind: Any, *, expire_on_commit: bool = False) -> None:
        self.expire_on_commit = expire_on_commit
        if isinstance(bind, Database):
            self._db = bind
            self.engine = bind.engine
        elif isinstance(bind, Engine) or (
            hasattr(bind, "connect") and hasattr(bind, "dialect_name")
        ):
            self._db = Database.__new__(Database)
            self._db.engine = bind
            self._db._closed = False
            import contextvars
            self._db._tx_conn_var = contextvars.ContextVar(f"ra_tx_{id(self._db)}", default=None)
            self.engine = bind
        else:
            raise ArgumentError(f"Session expected an Engine or Database, got {bind!r}")

        self._conn: Connection | None = None
        self._new: list[Model] = []
        self._deleted: list[Model] = []
        self._identity_map: dict[tuple[type[Model], Any], Model] = {}
        self._snapshots: dict[int, dict[str, Any]] = {}
        self._rel_snapshots: dict[int, dict[str, tuple[tuple[int, Any], ...]]] = {}
        self._closed = False

    def _ensure_tx_conn(self) -> Connection:
        if self._closed:
            raise ArgumentError("Session is closed")
        if self._conn is None:
            self._conn = self.engine.connect()
            self._conn.begin()
        elif not self._conn.in_transaction:
            self._conn.begin()
        return self._conn

    @contextlib.contextmanager
    def begin(self) -> Iterator[Session]:
        self._ensure_tx_conn()
        try:
            yield self
        except BaseException:
            self.rollback()
            raise
        else:
            self.commit()

    @contextlib.contextmanager
    def begin_nested(self) -> Iterator[Session]:
        conn = self._ensure_tx_conn()
        sp = conn.begin_nested()
        try:
            yield self
        except BaseException:
            conn.rollback_savepoint(sp)
            raise
        else:
            conn.release_savepoint(sp)

    def _track_loaded(self, instance: Model) -> Model:
        cls = instance.__class__
        pk_val = model_pk_tuple(instance)
        if pk_val is not None:
            key = (cls, pk_val)
            existing = self._identity_map.get(key)
            if existing is not None and existing is not instance:
                return existing
            self._identity_map[key] = instance
        self._snapshots[id(instance)] = {
            c: instance.__dict__.get(c) for c in cls.__ra_columns__
        }
        self._rel_snapshots[id(instance)] = capture_rel_snapshot(instance)
        return instance

    def _drop_tracked(self, instance: Model) -> None:
        cls = instance.__class__
        pk_val = model_pk_tuple(instance)
        if pk_val is not None:
            self._identity_map.pop((cls, pk_val), None)
        self._snapshots.pop(id(instance), None)
        self._rel_snapshots.pop(id(instance), None)

    def add(self, instance: Model) -> None:
        if instance not in self._new:
            self._new.append(instance)

    def add_all(self, instances: Sequence[Model]) -> None:
        for inst in instances:
            self.add(inst)

    def delete(self, instance: Model) -> None:
        if instance in self._new:
            self._new.remove(instance)
            return
        if instance not in self._deleted:
            self._deleted.append(instance)

    def get(self, model_cls: type[M], pk: Any) -> M | None:
        pk_key = model_pk_key(model_cls, pk)
        cached = self._identity_map.get((model_cls, pk_key))
        if cached is not None:
            return cached  # type: ignore[return-value]
        return self.scalars(
            Select_where_pk(model_cls, pk_key)
        ).first()

    def execute(self, stmt: Any, params: Any = None) -> _SessionModelResult | Result:
        # Flush pending writes before querying so reads see uncommitted session changes
        if self._new or self._deleted or self._dirty_objects() or self._rel_dirty_objects():
            self.flush()

        conn = self._ensure_tx_conn()
        orm_model = getattr(stmt, "_orm_model", None)
        if orm_model is None:
            return conn.execute(stmt, params)

        tracked = execute_orm_select(
            conn,
            stmt,
            orm_model,
            db_ref=weakref.ref(self._db),
            track_fn=self._track_loaded,
        )
        for inst in tracked:
            self._rel_snapshots[id(inst)] = capture_rel_snapshot(inst)
        return _SessionModelResult(tracked)

    def scalar(self, stmt: Any, params: Any = None) -> Any:
        res = self.execute(stmt, params)
        return res.scalar()

    def scalars(self, stmt: Any) -> ModelScalarResult | Any:
        res = self.execute(stmt)
        return res.scalars()

    def _dirty_objects(self) -> list[tuple[Model, dict[str, Any]]]:
        dirty: list[tuple[Model, dict[str, Any]]] = []
        for obj in self._identity_map.values():
            if obj in self._deleted:
                continue
            snap = self._snapshots.get(id(obj))
            if snap is None:
                continue
            changes: dict[str, Any] = {}
            pk_set = set(model_pk_cols(obj.__class__))
            for col_name in obj.__class__.__ra_columns__:
                if col_name in pk_set:
                    continue
                curr = obj.__dict__.get(col_name)
                if curr != snap.get(col_name):
                    changes[col_name] = curr
            if changes:
                dirty.append((obj, changes))
        return dirty

    def _rel_dirty_objects(self) -> list[Model]:
        dirty: list[Model] = []
        for obj in list(self._identity_map.values()):
            if obj in self._deleted:
                continue
            prev = self._rel_snapshots.get(id(obj), {})
            curr = capture_rel_snapshot(obj)
            if curr != prev:
                dirty.append(obj)
        return dirty

    def _save_related_in_flush(
        self,
        conn: Connection,
        instance: Model,
        visited: set[int],
        db_weak: weakref.ref[Database],
    ) -> None:
        if id(instance) in visited:
            return
        visited.add(id(instance))

        cls = instance.__class__
        pk_val = model_pk_tuple(instance)
        key = (cls, pk_val) if pk_val is not None else None

        if key is None or key not in self._identity_map:
            insert_model_row(conn, instance, db_weak)
            self._track_loaded(instance)
        else:
            snap = self._snapshots.get(id(instance), {})
            pk_set = set(model_pk_cols(cls))
            changes = {
                c: instance.__dict__.get(c)
                for c in cls.__ra_columns__
                if c not in pk_set and instance.__dict__.get(c) != snap.get(c)
            }
            if changes:
                dispatch_orm_event("before_update", conn, instance)
                changes = {
                    c: instance.__dict__.get(c)
                    for c in cls.__ra_columns__
                    if c not in pk_set and instance.__dict__.get(c) != snap.get(c)
                }
                update_model_row(conn, instance, changes)
                self._snapshots[id(instance)] = {
                    c: instance.__dict__.get(c) for c in cls.__ra_columns__
                }
                dispatch_orm_event("after_update", conn, instance)

        sync_instance_relationships(
            conn,
            instance,
            db_ref=db_weak,
            save_fn=lambda child: self._save_related_in_flush(conn, child, visited, db_weak),
            delete_fn=lambda child: cascade_delete_instance(
                conn, child, db_ref=db_weak, on_deleted_fn=self._drop_tracked
            ),
        )
        self._rel_snapshots[id(instance)] = capture_rel_snapshot(instance)

    def flush(self) -> None:
        dirty_cols = self._dirty_objects()
        dirty_rels = self._rel_dirty_objects()
        if not self._new and not self._deleted and not dirty_cols and not dirty_rels:
            return
        conn = self._ensure_tx_conn()
        db_weak = weakref.ref(self._db)
        visited: set[int] = set()
        inserted_objs: list[Model] = []

        # 1. Batch inserts grouped by model class
        if self._new:
            by_cls: dict[type[Model], list[Model]] = {}
            for inst in self._new:
                by_cls.setdefault(inst.__class__, []).append(inst)

            for cls, group in by_cls.items():
                pks = model_pk_cols(cls)
                if (
                    getattr(cls, "__ra_poly_kind__", None) != "joined"
                    and len(pks) == 1
                    and model_is_single_autoinc_pk(cls)
                    and all(i.__dict__.get(pks[0]) is None for i in group)
                ):
                    pk_col = pks[0]
                    for inst in group:
                        dispatch_orm_event("before_insert", conn, inst)
                    insert_cols = [c for c in cls.__ra_columns__ if c != pk_col]
                    rows = [{c: i.__dict__.get(c) for c in insert_cols} for i in group]
                    pk_vals = conn.execute(
                        insert(cls.__table__).returning(cls.__ra_columns__[pk_col]),
                        rows,
                    ).scalars().all()
                    for inst, pk_val in zip(group, pk_vals, strict=True):
                        inst.__dict__[pk_col] = pk_val
                        inst.__dict__["_ra_db"] = db_weak
                        self._track_loaded(inst)
                        dispatch_orm_event("after_insert", conn, inst)
                        visited.add(id(inst))
                        inserted_objs.append(inst)
                else:
                    for inst in group:
                        insert_model_row(conn, inst, db_weak)
                        self._track_loaded(inst)
                        visited.add(id(inst))
                        inserted_objs.append(inst)
            self._new.clear()

        # 2. Dirty updates
        for obj, changes in dirty_cols:
            cls = obj.__class__
            if not model_pk_cols(cls):
                continue
            dispatch_orm_event("before_update", conn, obj)
            snap = self._snapshots.get(id(obj), {})
            pk_set = set(model_pk_cols(cls))
            final_changes = {
                c: obj.__dict__.get(c)
                for c in cls.__ra_columns__
                if c not in pk_set and obj.__dict__.get(c) != snap.get(c)
            } or changes
            update_model_row(conn, obj, final_changes)
            self._snapshots[id(obj)] = {c: obj.__dict__.get(c) for c in cls.__ra_columns__}
            dispatch_orm_event("after_update", conn, obj)

        # 3. Sync relationship additions, M2M links, and orphan deletes
        rel_sync_targets = inserted_objs + [
            obj for obj in dirty_rels if obj not in self._deleted
        ]
        for obj in rel_sync_targets:
            sync_instance_relationships(
                conn,
                obj,
                db_ref=db_weak,
                save_fn=lambda child: self._save_related_in_flush(conn, child, visited, db_weak),
                delete_fn=lambda child: cascade_delete_instance(
                    conn, child, db_ref=db_weak, on_deleted_fn=self._drop_tracked
                ),
            )
            self._rel_snapshots[id(obj)] = capture_rel_snapshot(obj)

        # 4. Deletes
        if self._deleted:
            for obj in self._deleted:
                cascade_delete_instance(
                    conn, obj, db_ref=db_weak, on_deleted_fn=self._drop_tracked
                )
            self._deleted.clear()

    def commit(self) -> None:
        self.flush()
        if self._conn is not None and self._conn.in_transaction:
            self._conn.commit()
        if self.expire_on_commit:
            self.expire_all()
        dispatch_session_event("after_commit", self)

    def rollback(self) -> None:
        self._new.clear()
        self._deleted.clear()
        if self._conn is not None and self._conn.in_transaction:
            self._conn.rollback()
        # Restore snapshots on identity-mapped objects
        for obj in list(self._identity_map.values()):
            snap = self._snapshots.get(id(obj))
            if snap:
                for k, v in snap.items():
                    obj.__dict__[k] = v
        dispatch_session_event("after_rollback", self)

    def refresh(self, instance: Model) -> None:
        cls = instance.__class__
        pk_key = model_pk_tuple(instance)
        if pk_key is None:
            raise ArgumentError(f"Model '{cls.__name__}' does not have an assigned primary key")
        fresh = self._db.get(cls, pk_key)
        if fresh is None:
            raise NoResultFound(f"Row for {cls.__name__}({pk_key!r}) no longer exists")
        for col_name in cls.__ra_columns__:
            instance.__dict__[col_name] = fresh.__dict__.get(col_name)
        self._snapshots[id(instance)] = {c: instance.__dict__.get(c) for c in cls.__ra_columns__}

    def expire_all(self) -> None:
        self._snapshots.clear()

    def close(self) -> None:
        if self._conn is not None:
            if self._conn.in_transaction:
                self._conn.rollback()
            self._conn.close()
            self._conn = None
        self._closed = True

    def __enter__(self) -> Session:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if exc_type is not None:
            self.rollback()
        self.close()
        return False


def Select_where_pk(model_cls: type[Model], pk: Any) -> Select:
    where_pred = model_pk_where(model_cls, pk)
    return select(model_cls).where(where_pred)


class sessionmaker:
    """SQLAlchemy-compatible Session factory."""

    def __init__(
        self,
        bind: Engine | Database | None = None,
        *,
        class_: type[Session] = Session,
        autoflush: bool = True,
        expire_on_commit: bool = False,
        **kw: Any,
    ) -> None:
        self.bind = bind
        self.class_ = class_
        self.autoflush = autoflush
        self.expire_on_commit = expire_on_commit
        self.kw = kw

    def configure(self, *, bind: Engine | Database | None = None, **kw: Any) -> None:
        if bind is not None:
            self.bind = bind
        self.kw.update(kw)

    def __call__(self, **local_kw: Any) -> Session:
        bind = local_kw.pop("bind", self.bind)
        if bind is None:
            raise ArgumentError("sessionmaker has no bind configured; pass bind=engine")
        expire = local_kw.pop("expire_on_commit", self.expire_on_commit)
        return self.class_(bind, expire_on_commit=expire)


__all__ = [
    "DeclarativeBase",
    "Mapped",
    "Session",
    "mapped_column",
    "sessionmaker",
]
