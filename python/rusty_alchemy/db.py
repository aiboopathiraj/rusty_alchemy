from __future__ import annotations

import contextlib
import contextvars
import weakref
from collections.abc import Iterator, Sequence
from typing import Any, TypeVar

from rusty_alchemy._core import (
    Connection,
    Delete,
    Result,
    Select,
    func,
    insert,
    select,
    update,
)
from rusty_alchemy._orm_sync import (
    cascade_delete_instance,
    eager_load_includes,
    sync_instance_relationships,
)
from rusty_alchemy.engine import create_engine
from rusty_alchemy.event import (
    dispatch_orm_event,
    dispatch_session_event,
    has_orm_listeners,
)
from rusty_alchemy.exc import ArgumentError, MultipleResultsFound, NoResultFound
from rusty_alchemy.model import Model, RelationshipAttr

M = TypeVar("M", bound=Model)


class ModelScalarResult:
    """Typed scalar result holding Rust-hydrated Model instances."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def __iter__(self) -> Iterator[Any]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def all(self) -> list[Any]:
        return list(self._items)

    def first(self) -> Any | None:
        return self._items[0] if self._items else None

    def one(self) -> Any:
        if not self._items:
            raise NoResultFound("No row was found when one was required")
        if len(self._items) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._items)}) were found when one was required"
            )
        return self._items[0]

    def one_or_none(self) -> Any | None:
        if not self._items:
            return None
        if len(self._items) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._items)}) were found when one or none was required"
            )
        return self._items[0]


def _normalize_includes(include: Any) -> list[str]:
    if not include:
        return []
    if isinstance(include, (str, RelationshipAttr)):
        include = [include]
    names: list[str] = []
    for item in include:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, RelationshipAttr):
            names.append(item.name)
        else:
            raise ArgumentError(f"Invalid include() target: {item!r}")
    return names


class Database:
    """High-level, Python-DX-first database interface backed by Rust Engine & hydrator."""

    def __init__(
        self,
        url: str = "sqlite:///:memory:",
        *,
        echo: bool = False,
        pool_size: int = 5,
        max_overflow: int = 10,
        foreign_keys: bool = True,
        wal_mode: bool = True,
    ) -> None:
        self.engine: Any = create_engine(
            url,
            echo=echo,
            pool_size=pool_size,
            max_overflow=max_overflow,
            foreign_keys=foreign_keys,
            wal_mode=wal_mode,
        )
        self._closed = False
        self._tx_conn_var: contextvars.ContextVar[Connection | None] = contextvars.ContextVar(
            f"ra_tx_{id(self)}", default=None
        )

    @classmethod
    def memory(cls, *, echo: bool = False) -> Database:
        return cls("sqlite:///:memory:", echo=echo)

    @property
    def closed(self) -> bool:
        return self._closed

    def connect(self) -> Connection:
        return self.engine.connect()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[Connection]:
        existing = self._tx_conn_var.get()
        if existing is not None:
            sp = existing.begin_nested()
            try:
                yield existing
            except BaseException:
                existing.rollback_savepoint(sp)
                raise
            else:
                existing.release_savepoint(sp)
            return

        committed = False
        try:
            with self.engine.begin() as conn:
                token = self._tx_conn_var.set(conn)
                try:
                    yield conn
                finally:
                    self._tx_conn_var.reset(token)
            committed = True
        except BaseException:
            dispatch_session_event("after_rollback", self)
            raise
        if committed:
            dispatch_session_event("after_commit", self)

    def create_tables(self, *models: type[Model], checkfirst: bool = True) -> None:
        if models:
            for model in models:
                model.__table__.create(self.engine, checkfirst=checkfirst)
            return
        Model.metadata.create_all(self.engine, checkfirst=checkfirst)

    def drop_tables(self, *models: type[Model], checkfirst: bool = True) -> None:
        if models:
            for model in reversed(models):
                model.__table__.drop(self.engine, checkfirst=checkfirst)
            return
        Model.metadata.drop_all(self.engine, checkfirst=checkfirst)

    def migrate(self, *models: type[Model], drop_extra: bool = False) -> Any:
        from rusty_alchemy.migrate import migrate_schema

        target: Any = models if models else Model.metadata
        return migrate_schema(self, target, drop_extra=drop_extra)

    def execute(self, target: Any, params: Any = None) -> Result:
        active = self._tx_conn_var.get()
        if active is not None:
            return active.execute(target, params)
        return self.engine.execute(target, params)

    def scalar(self, target: Any, params: Any = None) -> Any:
        orm_model = getattr(target, "_orm_model", None)
        if orm_model is not None:
            return self.scalars(target).first()
        return self.execute(target, params).scalar()

    def scalars(self, stmt: Select | Any) -> ModelScalarResult | Any:
        orm_model = getattr(stmt, "_orm_model", None)
        res = self.execute(stmt)
        if orm_model is None:
            return res.scalars()

        instances = res.hydrate_models(
            orm_model,
            bool_cols=orm_model.__ra_bool_cols__,
            json_cols=orm_model.__ra_json_cols__,
            datetime_cols=orm_model.__ra_datetime_cols__,
            date_cols=orm_model.__ra_date_cols__,
            uuid_cols=orm_model.__ra_uuid_cols__,
            db_ref=weakref.ref(self),
        )
        includes = getattr(stmt, "_includes", [])
        if includes and instances:
            self._eager_load_includes(orm_model, instances, includes)
        return ModelScalarResult(instances)

    def _eager_load_includes(
        self,
        model_cls: type[Model],
        instances: list[Any],
        includes: list[str],
    ) -> None:
        eager_load_includes(
            self,
            model_cls,
            instances,
            includes,
            db_ref=weakref.ref(self),
        )

    def save(self, instance: M) -> M:
        visited: set[int] = set()
        with self.transaction() as conn:
            self._save_in_tx(conn, instance, visited)
        return instance

    def _save_in_tx(self, conn: Connection, instance: Model, visited: set[int]) -> None:
        obj_id = id(instance)
        if obj_id in visited:
            return
        visited.add(obj_id)

        cls = instance.__class__
        pk_col = cls.__ra_pk_col__
        table = cls.__table__
        pk_val = instance.__dict__.get(pk_col) if pk_col else None
        db_weak = weakref.ref(self)

        if pk_col is not None and pk_val is not None:
            check_update_events = has_orm_listeners(cls, "before_update", "after_update")
            row_exists = True
            if check_update_events:
                row_exists = (
                    conn.execute(
                        select(cls.__ra_columns__[pk_col]).where(
                            cls.__ra_columns__[pk_col] == pk_val
                        )
                    ).first()
                    is not None
                )
            if not row_exists:
                self._insert_single_instance(conn, instance, db_weak)
            else:
                if check_update_events:
                    dispatch_orm_event("before_update", conn, instance)
                update_data = {
                    k: instance.__dict__.get(k)
                    for k in cls.__ra_columns__
                    if k != pk_col
                }
                if update_data:
                    upd_res = conn.execute(
                        update(table)
                        .where(cls.__ra_columns__[pk_col] == pk_val)
                        .values(update_data)
                    )
                    if upd_res.rowcount == 0 and not check_update_events:
                        self._insert_single_instance(conn, instance, db_weak)
                    elif upd_res.rowcount > 0 and check_update_events:
                        dispatch_orm_event("after_update", conn, instance)
                else:
                    exists = (
                        row_exists
                        if check_update_events
                        else conn.execute(
                            select(cls.__ra_columns__[pk_col]).where(
                                cls.__ra_columns__[pk_col] == pk_val
                            )
                        ).first()
                        is not None
                    )
                    if not exists:
                        self._insert_single_instance(conn, instance, db_weak)
                    elif check_update_events:
                        dispatch_orm_event("after_update", conn, instance)
        else:
            self._insert_single_instance(conn, instance, db_weak)

        instance.__dict__["_ra_db"] = db_weak
        sync_instance_relationships(
            conn,
            instance,
            db_ref=db_weak,
            save_fn=lambda child: self._save_in_tx(conn, child, visited),
            delete_fn=lambda child: cascade_delete_instance(conn, child, db_ref=db_weak),
        )

    def _insert_single_instance(
        self,
        conn: Connection,
        instance: Model,
        db_weak: weakref.ref[Database],
    ) -> None:
        cls = instance.__class__
        pk_col = cls.__ra_pk_col__
        table = cls.__table__
        dispatch_orm_event("before_insert", conn, instance)
        payload: dict[str, Any] = {}
        for col_name in cls.__ra_columns__:
            val = instance.__dict__.get(col_name)
            if col_name == pk_col and val is None:
                continue
            payload[col_name] = val

        if pk_col is not None:
            res = conn.execute(insert(table).values(payload).returning(cls.__ra_columns__[pk_col]))
            new_pk = res.scalar_one()
            instance.__dict__[pk_col] = new_pk
        else:
            conn.execute(insert(table).values(payload))
        instance.__dict__["_ra_db"] = db_weak
        dispatch_orm_event("after_insert", conn, instance)

    def save_all(self, instances: Sequence[M]) -> list[M]:
        items = list(instances)
        if not items:
            return items

        db_weak = weakref.ref(self)
        visited: set[int] = set()
        with self.transaction() as conn:
            # Group inserts by model class for single-pass Rust batch insert
            by_cls_insert: dict[type[Model], list[Model]] = {}
            updates: list[Model] = []

            for inst in items:
                cls = inst.__class__
                pk_col = cls.__ra_pk_col__
                if pk_col is None or inst.__dict__.get(pk_col) is None:
                    by_cls_insert.setdefault(cls, []).append(inst)
                else:
                    updates.append(inst)

            for cls, group in by_cls_insert.items():
                for inst in group:
                    dispatch_orm_event("before_insert", conn, inst)
                pk_col = cls.__ra_pk_col__
                if pk_col is None:
                    insert_cols = list(cls.__ra_columns__.keys())
                    rows = [{c: inst.__dict__.get(c) for c in insert_cols} for inst in group]
                    conn.execute(insert(cls.__table__), rows)
                else:
                    insert_cols = [c for c in cls.__ra_columns__ if c != pk_col]
                    rows = [{c: inst.__dict__.get(c) for c in insert_cols} for inst in group]
                    pk_values = (
                        conn.execute(
                            insert(cls.__table__).returning(cls.__ra_columns__[pk_col]),
                            rows,
                        )
                        .scalars()
                        .all()
                    )
                    for inst, pk_val in zip(group, pk_values, strict=True):
                        inst.__dict__[pk_col] = pk_val

                for inst in group:
                    visited.add(id(inst))
                    inst.__dict__["_ra_db"] = db_weak
                    dispatch_orm_event("after_insert", conn, inst)

                for inst in group:
                    sync_instance_relationships(
                        conn,
                        inst,
                        db_ref=db_weak,
                        save_fn=lambda child: self._save_in_tx(conn, child, visited),
                        delete_fn=lambda child: cascade_delete_instance(
                            conn, child, db_ref=db_weak
                        ),
                    )

            for inst in updates:
                self._save_in_tx(conn, inst, visited)

        return items

    def get(
        self,
        model_cls: type[M],
        pk: Any,
        *,
        include: Any = None,
    ) -> M | None:
        pk_col = model_cls.__ra_pk_col__
        if pk_col is None:
            raise ArgumentError(f"Model '{model_cls.__name__}' does not define a primary_key")
        stmt = select(model_cls).where(model_cls.__ra_columns__[pk_col] == pk)
        inc_names = _normalize_includes(include)
        if inc_names:
            stmt = stmt.include(*inc_names)
        return self.scalars(stmt).first()

    def _build_model_select(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
        filters: dict[str, Any],
    ) -> Select:
        stmt = select(model_cls)
        for col_name, val in filters.items():
            col = model_cls.__ra_columns__.get(col_name)
            if col is None:
                raise ArgumentError(
                    f"Unknown column '{col_name}' on model '{model_cls.__name__}'"
                )
            stmt = stmt.where(col == val)
        inc_names = _normalize_includes(include)
        if inc_names:
            stmt = stmt.include(*inc_names)
        if order_by is not None:
            if isinstance(order_by, (list, tuple)):
                stmt = stmt.order_by(*order_by)
            else:
                stmt = stmt.order_by(order_by)
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)
        return stmt

    def find(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
        **filters: Any,
    ) -> list[M]:
        stmt = self._build_model_select(
            model_cls,
            include=include,
            order_by=order_by,
            limit=limit,
            offset=offset,
            filters=filters,
        )
        return self.scalars(stmt).all()

    def find_one(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        **filters: Any,
    ) -> M | None:
        stmt = self._build_model_select(
            model_cls,
            include=include,
            limit=2,
            filters=filters,
        )
        return self.scalars(stmt).one_or_none()

    def one(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        **filters: Any,
    ) -> M:
        stmt = self._build_model_select(
            model_cls,
            include=include,
            limit=2,
            filters=filters,
        )
        return self.scalars(stmt).one()

    def all(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[M]:
        return self.find(
            model_cls,
            include=include,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def count(self, model_cls: type[Model], **filters: Any) -> int:
        stmt = select(func.count()).select_from(model_cls)
        for col_name, val in filters.items():
            col = model_cls.__ra_columns__.get(col_name)
            if col is None:
                raise ArgumentError(
                    f"Unknown column '{col_name}' on model '{model_cls.__name__}'"
                )
            stmt = stmt.where(col == val)
        return int(self.execute(stmt).scalar_one())

    def delete(self, target: Model | Delete) -> int:
        if isinstance(target, Delete):
            return int(self.execute(target).rowcount)
        if isinstance(target, Model):
            with self.transaction() as conn:
                return cascade_delete_instance(
                    conn, target, db_ref=weakref.ref(self)
                )
        raise ArgumentError(f"delete() expected a Model instance or Delete statement, got {target!r}")

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.engine.dispose()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self.close()
        return False


def selectinload(*relations: Any) -> tuple[str, ...]:
    """SQLAlchemy-style option marker returning relation names for Select.include()."""
    return tuple(_normalize_includes(relations))


joinedload = selectinload
subqueryload = selectinload


__all__ = [
    "Database",
    "ModelScalarResult",
    "joinedload",
    "selectinload",
    "subqueryload",
]
