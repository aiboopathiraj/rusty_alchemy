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
)
from rusty_alchemy._orm_sync import (
    cascade_delete_instance,
    eager_load_includes,
    execute_orm_select,
    insert_model_row,
    sync_instance_relationships,
    update_model_row,
)
from rusty_alchemy._select import select
from rusty_alchemy.engine import create_engine
from rusty_alchemy.event import (
    dispatch_orm_event,
    dispatch_session_event,
    has_orm_listeners,
)
from rusty_alchemy.exc import ArgumentError, MultipleResultsFound, NoResultFound
from rusty_alchemy.model import (
    Model,
    RelationshipAttr,
    model_is_single_autoinc_pk,
    model_pk_cols,
    model_pk_tuple,
    model_pk_where,
)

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
        if orm_model is None:
            return self.execute(stmt).scalars()
        instances = execute_orm_select(
            self,
            stmt,
            orm_model,
            db_ref=weakref.ref(self),
        )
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
        pks = set(model_pk_cols(cls))
        pk_where = model_pk_where(cls, instance)
        db_weak = weakref.ref(self)

        if pk_where is not None:
            check_update_events = has_orm_listeners(cls, "before_update", "after_update")
            row_exists = True
            if check_update_events or getattr(cls, "__ra_poly_kind__", None) == "joined":
                first_col = model_pk_cols(cls)[0]
                row_exists = (
                    conn.execute(
                        select(cls.__ra_columns__[first_col]).where(pk_where)
                    ).first()
                    is not None
                )
            if not row_exists:
                insert_model_row(conn, instance, db_weak)
            else:
                if check_update_events:
                    dispatch_orm_event("before_update", conn, instance)
                update_data = {
                    k: instance.__dict__.get(k)
                    for k in cls.__ra_columns__
                    if k not in pks
                }
                if update_data:
                    rc = update_model_row(conn, instance, update_data)
                    if rc == 0 and not check_update_events:
                        insert_model_row(conn, instance, db_weak)
                    elif rc > 0 and check_update_events:
                        dispatch_orm_event("after_update", conn, instance)
                else:
                    first_col = model_pk_cols(cls)[0]
                    exists = (
                        row_exists
                        if check_update_events
                        else conn.execute(
                            select(cls.__ra_columns__[first_col]).where(pk_where)
                        ).first()
                        is not None
                    )
                    if not exists:
                        insert_model_row(conn, instance, db_weak)
                    elif check_update_events:
                        dispatch_orm_event("after_update", conn, instance)
        else:
            insert_model_row(conn, instance, db_weak)

        instance.__dict__["_ra_db"] = db_weak
        sync_instance_relationships(
            conn,
            instance,
            db_ref=db_weak,
            save_fn=lambda child: self._save_in_tx(conn, child, visited),
            delete_fn=lambda child: cascade_delete_instance(conn, child, db_ref=db_weak),
        )

    def save_all(self, instances: Sequence[M]) -> list[M]:
        items = list(instances)
        if not items:
            return items

        db_weak = weakref.ref(self)
        visited: set[int] = set()
        with self.transaction() as conn:
            # Group plain single/no-PK inserts for single-pass Rust batch insert
            by_cls_insert: dict[type[Model], list[Model]] = {}
            updates: list[Model] = []

            for inst in items:
                cls = inst.__class__
                if (
                    getattr(cls, "__ra_poly_kind__", None) != "joined"
                    and model_pk_tuple(inst) is None
                    and len(model_pk_cols(cls)) <= 1
                ):
                    by_cls_insert.setdefault(cls, []).append(inst)
                else:
                    updates.append(inst)

            for cls, group in by_cls_insert.items():
                for inst in group:
                    dispatch_orm_event("before_insert", conn, inst)
                pks = model_pk_cols(cls)
                pk_col = pks[0] if len(pks) == 1 and model_is_single_autoinc_pk(cls) else None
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
        where_pred = model_pk_where(model_cls, pk)
        if where_pred is None:
            raise ArgumentError(f"Model '{model_cls.__name__}' does not define a primary_key")
        stmt = select(model_cls).where(where_pred)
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

    def paginate(
        self,
        stmt_or_model: Any,
        *,
        page: int = 1,
        per_page: int = 20,
        **filters: Any,
    ) -> Any:
        from rusty_alchemy.ext.fastapi import paginate

        return paginate(self, stmt_or_model, page=page, per_page=per_page, **filters)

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


class LoadOption:
    """Chained eager-loading option marker for Select.options() and Select.include()."""

    def __init__(self, paths: tuple[str, ...]) -> None:
        self._ra_option_strings = list(paths)

    def _chain(self, strategy: str, *relations: Any) -> LoadOption:
        rel_names = _normalize_includes(relations)
        chained: list[str] = []
        for base_path in self._ra_option_strings:
            clean_base = base_path.split(":", 1)[1] if ":" in base_path else base_path
            for r in rel_names:
                prefix = "joined:" if strategy == "joined" else ""
                if base_path.startswith("joined:") and "." not in clean_base:
                    if base_path not in chained:
                        chained.append(base_path)
                    chained.append(f"{prefix}{clean_base}.{r}")
                else:
                    chained.append(f"{clean_base}.{r}")
        return LoadOption(tuple(chained))

    def selectinload(self, *relations: Any) -> LoadOption:
        return self._chain("selectin", *relations)

    def joinedload(self, *relations: Any) -> LoadOption:
        return self._chain("joined", *relations)

    def __iter__(self) -> Iterator[str]:
        return iter(self._ra_option_strings)


def selectinload(*relations: Any) -> LoadOption:
    """Batched selectinload eager-loading option supporting chained sub-paths."""
    return LoadOption(tuple(_normalize_includes(relations)))


def joinedload(*relations: Any) -> LoadOption:
    """Single-query LEFT OUTER JOIN eager-loading option."""
    return LoadOption(tuple(f"joined:{name}" for name in _normalize_includes(relations)))


subqueryload = selectinload


__all__ = [
    "Database",
    "LoadOption",
    "ModelScalarResult",
    "joinedload",
    "selectinload",
    "subqueryload",
]
