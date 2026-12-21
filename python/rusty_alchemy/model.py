from __future__ import annotations

import datetime
import re
import sys
import typing
import uuid
import weakref
from typing import Any, Generic, TypeVar, Union, get_args, get_origin

from rusty_alchemy._core import Column, ForeignKey, MetaData, Table
from rusty_alchemy.exc import ArgumentError, OperationalError
from rusty_alchemy.ext.hybrid import hybrid_method, hybrid_property
from rusty_alchemy.types import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    String,
    TypeEngine,
    Uuid,
)

T = TypeVar("T")
_MISSING = object()
_MODEL_REGISTRY: dict[str, list[weakref.ref[type[Model]]]] = {}


class Mapped(Generic[T]):
    """Typing-compatible annotation wrapper mirroring SQLAlchemy 2.0 Mapped[T]."""


class FieldInfo:
    """Declarative column configuration for Model attributes."""

    def __init__(
        self,
        *args: Any,
        default: Any = _MISSING,
        default_factory: Any = None,
        primary_key: bool = False,
        autoincrement: bool = True,
        nullable: bool | None = None,
        unique: bool = False,
        index: bool = False,
        foreign_key: str | ForeignKey | None = None,
        ondelete: str | None = None,
        onupdate: str | None = None,
        col_type: Any = None,
        server_default: str | None = None,
    ) -> None:
        self.args = args
        self.default = default
        self.default_factory = default_factory
        self.primary_key = primary_key
        self.autoincrement = autoincrement
        self.nullable = nullable
        self.unique = unique
        self.index = index
        self.foreign_key = foreign_key
        self.ondelete = ondelete
        self.onupdate = onupdate
        self.col_type = col_type
        self.server_default = server_default

        for arg in args:
            if isinstance(arg, ForeignKey):
                self.foreign_key = arg
            elif isinstance(arg, TypeEngine) or (
                isinstance(arg, type) and issubclass(arg, TypeEngine)
            ):
                self.col_type = arg


def Field(
    *args: Any,
    default: Any = _MISSING,
    default_factory: Any = None,
    primary_key: bool = False,
    autoincrement: bool = True,
    nullable: bool | None = None,
    unique: bool = False,
    index: bool = False,
    foreign_key: str | ForeignKey | None = None,
    ondelete: str | None = None,
    onupdate: str | None = None,
    col_type: Any = None,
    server_default: str | None = None,
) -> Any:
    return FieldInfo(
        *args,
        default=default,
        default_factory=default_factory,
        primary_key=primary_key,
        autoincrement=autoincrement,
        nullable=nullable,
        unique=unique,
        index=index,
        foreign_key=foreign_key,
        ondelete=ondelete,
        onupdate=onupdate,
        col_type=col_type,
        server_default=server_default,
    )


class RelationshipInfo:
    def __init__(
        self,
        target: str | type[Model] | None = None,
        *,
        back_populates: str | None = None,
        foreign_keys: str | None = None,
        cascade: str | None = None,
        secondary: str | Table | type[Model] | None = None,
    ) -> None:
        self.target = target
        self.back_populates = back_populates
        self.foreign_keys = foreign_keys
        self.cascade = cascade
        self.secondary = secondary


def relationship(
    target: str | type[Model] | None = None,
    *,
    back_populates: str | None = None,
    foreign_keys: str | None = None,
    cascade: str | None = None,
    secondary: str | Table | type[Model] | None = None,
) -> Any:
    return RelationshipInfo(
        target,
        back_populates=back_populates,
        foreign_keys=foreign_keys,
        cascade=cascade,
        secondary=secondary,
    )


def _lookup_registered_model(name: str, owner_metadata: MetaData) -> type[Model] | None:
    refs = _MODEL_REGISTRY.get(name)
    if not refs:
        return None
    alive_refs: list[weakref.ref[type[Model]]] = []
    alive: list[type[Model]] = []
    for r in refs:
        m = r()
        if m is not None:
            alive_refs.append(r)
            alive.append(m)
    _MODEL_REGISTRY[name] = alive_refs
    for candidate in reversed(alive):
        if candidate.metadata is owner_metadata:
            return candidate
    return alive[-1] if alive else None


class RelationshipAttr:
    """Class-level relationship descriptor object returned by Model.rel_name."""

    def __init__(
        self,
        owner: type[Model],
        name: str,
        info: RelationshipInfo,
        inferred_target: str | type[Model] | None,
        is_many: bool,
    ) -> None:
        self.owner = owner
        self.name = name
        self.info = info
        self._raw_target = info.target or inferred_target
        self.is_many = is_many

    @property
    def is_m2m(self) -> bool:
        return self.info.secondary is not None

    @property
    def cascade_tokens(self) -> set[str]:
        if not self.info.cascade:
            return set()
        return {tok.strip().lower() for tok in self.info.cascade.split(",") if tok.strip()}

    @property
    def has_delete_orphan(self) -> bool:
        return "delete-orphan" in self.cascade_tokens

    @property
    def has_delete_cascade(self) -> bool:
        return bool({"all", "delete", "delete-orphan"} & self.cascade_tokens)

    def resolve_target(self) -> type[Model]:
        t = self._raw_target
        if isinstance(t, type):
            return t
        if isinstance(t, str):
            resolved = _lookup_registered_model(t, self.owner.metadata)
            if resolved is not None:
                return resolved
        raise ArgumentError(
            f"Could not resolve target model '{t}' for relationship '{self.owner.__name__}.{self.name}'"
        )

    def resolve_secondary(self) -> tuple[type[Model], Table, str, str, str, str]:
        """Return (target_cls, join_table, owner_pk, left_col, right_col, target_pk) for M2M."""
        sec = self.info.secondary
        if sec is None:
            raise ArgumentError(
                f"Relationship '{self.owner.__name__}.{self.name}' does not define secondary="
            )
        target_cls = self.resolve_target()
        join_table: Table | None = None
        if isinstance(sec, Table):
            join_table = sec
        elif isinstance(sec, type) and hasattr(sec, "__table__"):
            tbl = getattr(sec, "__table__", None)
            if isinstance(tbl, Table):
                join_table = tbl
        elif isinstance(sec, str):
            join_table = self.owner.metadata.tables.get(sec) or Model.metadata.tables.get(sec)
            if join_table is None:
                reg = _lookup_registered_model(sec, self.owner.metadata)
                if reg is not None:
                    join_table = reg.__table__

        if join_table is None:
            raise ArgumentError(
                f"Could not resolve secondary table '{sec}' for relationship '{self.owner.__name__}.{self.name}'"
            )

        owner_table = self.owner.__tablename__
        target_table = target_cls.__tablename__
        owner_matches: list[tuple[str, str]] = []
        target_matches: list[tuple[str, str]] = []
        for col in join_table.columns:
            fk = col.foreign_key
            if fk is None:
                continue
            if fk.target.startswith(f"{owner_table}."):
                owner_matches.append((col.name, fk.target.split(".", 1)[1]))
            if fk.target.startswith(f"{target_table}."):
                target_matches.append((col.name, fk.target.split(".", 1)[1]))

        if owner_table == target_table:
            if len(owner_matches) < 2:
                raise ArgumentError(
                    f"Self-referential M2M secondary table '{join_table.name}' requires two ForeignKeys to '{owner_table}'"
                )
            left_col, owner_pk = owner_matches[0]
            right_col, target_pk = owner_matches[1]
            return target_cls, join_table, owner_pk, left_col, right_col, target_pk

        if not owner_matches or not target_matches:
            raise ArgumentError(
                f"Secondary table '{join_table.name}' must define ForeignKeys to both '{owner_table}' and '{target_table}'"
            )
        left_col, owner_pk = owner_matches[0]
        right_col, target_pk = target_matches[0]
        return target_cls, join_table, owner_pk, left_col, right_col, target_pk

    def resolve_link(self) -> tuple[type[Model], str, str, bool]:
        """Return (target_cls, local_col, remote_col, is_one_to_many)."""
        target_cls = self.resolve_target()
        owner_table = self.owner.__tablename__
        target_table = target_cls.__tablename__
        owner_pk = self.owner.__ra_pk_col__
        target_pk = target_cls.__ra_pk_col__

        # Explicit foreign_keys override like "Post.user_id" or "user_id"
        explicit_fk = self.info.foreign_keys
        if explicit_fk:
            fk_col = explicit_fk.split(".")[-1]
            if fk_col in target_cls.__ra_columns__ and not self.is_many:
                pass
            if self.is_many:
                return target_cls, owner_pk or "id", fk_col, True
            return target_cls, fk_col, target_pk or "id", False

        if self.is_many:
            for col_name, col in target_cls.__ra_columns__.items():
                fk = col.foreign_key
                if fk is not None and fk.target.startswith(f"{owner_table}."):
                    remote_pk = fk.target.split(".", 1)[1]
                    return target_cls, remote_pk, col_name, True
        else:
            for col_name, col in self.owner.__ra_columns__.items():
                fk = col.foreign_key
                if fk is not None and fk.target.startswith(f"{target_table}."):
                    remote_pk = fk.target.split(".", 1)[1]
                    return target_cls, col_name, remote_pk, False

        raise ArgumentError(
            f"Could not determine ForeignKey linking '{self.owner.__name__}.{self.name}' "
            f"to '{target_cls.__name__}'"
        )

    def __repr__(self) -> str:
        return f"Relationship({self.owner.__name__}.{self.name})"


class _RelationshipDescriptor:
    """Non-data descriptor for relationships: class access yields RelationshipAttr; instance access lazy-loads or returns defaults."""

    def __init__(self, attr: RelationshipAttr) -> None:
        self.attr = attr

    def __get__(self, instance: Model | None, owner: type[Model]) -> Any:
        if instance is None:
            return self.attr

        name = self.attr.name
        if name in instance.__dict__:
            return instance.__dict__[name]

        db_ref: weakref.ref[Any] | None = instance.__dict__.get("_ra_db")
        if db_ref is None:
            # Unsaved in-memory instance: return convenient empty list or None
            if self.attr.is_many:
                empty: list[Any] = []
                instance.__dict__[name] = empty
                return empty
            return None

        db = db_ref()
        if db is None or db.closed:
            raise OperationalError(
                f"Cannot lazy-load '{owner.__name__}.{name}' because the Database is closed. "
                f"Pass .include({owner.__name__}.{name}) when querying to eager-load it."
            )

        if self.attr.is_m2m:
            target_cls, join_table, owner_pk, left_col, right_col, target_pk = (
                self.attr.resolve_secondary()
            )
            owner_val = instance.__dict__.get(owner_pk)
            if owner_val is None:
                empty_m2m: list[Any] = []
                instance.__dict__[name] = empty_m2m
                return empty_m2m
            from rusty_alchemy._core import select

            stmt = (
                select(target_cls)
                .join(
                    join_table,
                    target_cls.__ra_columns__[target_pk] == join_table.c[right_col],
                )
                .where(join_table.c[left_col] == owner_val)
            )
            loaded_m2m = db.scalars(stmt).all()
            instance.__dict__[name] = loaded_m2m
            return loaded_m2m

        target_cls, local_col, remote_col, is_many = self.attr.resolve_link()
        local_val = instance.__dict__.get(local_col)
        if local_val is None:
            res: Any = [] if is_many else None
            instance.__dict__[name] = res
            return res

        if is_many:
            loaded = db.find(target_cls, **{remote_col: local_val})
        else:
            loaded = db.find_one(target_cls, **{remote_col: local_val})
        instance.__dict__[name] = loaded
        return loaded


class _ColumnDescriptor:
    """Non-data descriptor: class access returns Rust Column for expressions; instance access reads __dict__ directly."""

    def __init__(self, column: Column) -> None:
        self.column = column

    def __get__(self, instance: Model | None, owner: type[Model]) -> Any:
        if instance is None:
            return self.column
        return instance.__dict__.get(self.column.name)


def _to_snake_case(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def _default_tablename(cls_name: str) -> str:
    snake = _to_snake_case(cls_name)
    return snake if snake.endswith("s") else f"{snake}s"


def _unwrap_annotation(ann: Any) -> tuple[Any, bool, bool, str | None]:
    """Return (python_type, nullable, is_many_rel, rel_target_name)."""
    if isinstance(ann, str):
        s = ann.strip()
        if s.startswith("Mapped[") and s.endswith("]"):
            s = s[len("Mapped[") : -1].strip()
        nullable = False
        if "| None" in s:
            nullable = True
            s = s.replace("| None", "").strip()
        if s.startswith("None |"):
            nullable = True
            s = s[len("None |") :].strip()
        m_many = re.match(
            r"^(?:list|List|Sequence)\s*\[\s*['\"]?([A-Za-z_][A-Za-z0-9_.\[\], ]*)['\"]?\s*\]$",
            s,
        )
        if m_many:
            inner_clean = m_many.group(1).strip("'\" ")
            if inner_clean in ("str", "int", "float", "bool", "Any") or inner_clean.startswith("dict"):
                return list, nullable, False, None
            return list, nullable, True, inner_clean
        if s.startswith(("dict[", "Dict[", "dict", "Dict")):
            return dict, nullable, False, None
        m_opt = re.match(r"^Optional\s*\[\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?\s*\]$", s)
        if m_opt:
            s = m_opt.group(1).strip("'\"")
            nullable = True
        clean = s.strip("'\"")
        builtin_map: dict[str, Any] = {
            "int": int,
            "str": str,
            "float": float,
            "bool": bool,
            "bytes": bytes,
            "list": list,
            "dict": dict,
            "datetime": datetime.datetime,
            "datetime.datetime": datetime.datetime,
            "date": datetime.date,
            "datetime.date": datetime.date,
            "UUID": uuid.UUID,
            "uuid.UUID": uuid.UUID,
        }
        if clean in builtin_map:
            return builtin_map[clean], nullable, False, None
        return ann, nullable, False, clean

    nullable = False
    current = ann

    origin = get_origin(current)
    if origin is Mapped:
        args = get_args(current)
        if args:
            current = args[0]
            origin = get_origin(current)

    # Handle Union / Optional / `X | None`
    union_types = (Union,)
    if hasattr(typing, "UnionType") or sys.version_info >= (3, 10):
        import types as _pytypes

        if hasattr(_pytypes, "UnionType"):
            union_types = (Union, _pytypes.UnionType)

    if origin in union_types:
        args = [a for a in get_args(current) if a is not type(None)]
        if len(args) < len(get_args(current)):
            nullable = True
        if len(args) == 1:
            current = args[0]
            origin = get_origin(current)

    if origin is list:
        args = get_args(current)
        target_name = None
        if args:
            inner = args[0]
            if isinstance(inner, typing.ForwardRef):
                target_name = inner.__forward_arg__
            elif isinstance(inner, str):
                target_name = inner
            elif isinstance(inner, type):
                target_name = inner.__name__
        return current, nullable, True, target_name

    if isinstance(current, typing.ForwardRef):
        return current, nullable, False, current.__forward_arg__
    if isinstance(current, str):
        return current, nullable, False, current
    if isinstance(current, type) and (
        current.__name__ in _MODEL_REGISTRY
        or (isinstance(Model, type) and issubclass(current, Model))
    ):
        return current, nullable, False, current.__name__

    return current, nullable, False, None


def _python_type_to_sql(py_type: Any) -> Any:
    if py_type is int:
        return Integer
    if py_type is str:
        return String
    if py_type is float:
        return Float
    if py_type is bool:
        return Boolean
    if py_type is bytes:
        return LargeBinary
    if py_type is datetime.datetime:
        return DateTime
    if py_type is datetime.date:
        return Date
    if py_type is uuid.UUID:
        return Uuid
    if py_type in (dict, list) or get_origin(py_type) in (dict, list):
        return JSON
    return String


def _resolve_annotations(cls: type) -> dict[str, Any]:
    raw_ann: dict[str, Any] = {}
    for base in reversed(cls.__mro__):
        if base in (Model, object) or getattr(base, "__name__", None) == "DeclarativeBase":
            continue
        raw_ann.update(getattr(base, "__annotations__", {}))

    module = sys.modules.get(cls.__module__)
    globalns = getattr(module, "__dict__", {}) if module else {}
    owner_md = getattr(cls, "metadata", None)
    model_locals: dict[str, Any] = {"Mapped": Mapped}
    for reg_name in list(_MODEL_REGISTRY.keys()):
        found = _lookup_registered_model(reg_name, owner_md) if owner_md is not None else None
        if found is not None:
            model_locals[reg_name] = found
    resolved: dict[str, Any] = {}
    for name, ann in raw_ann.items():
        if name.startswith("_"):
            continue
        if isinstance(ann, str):
            # Evaluate safely if non-forward-ref; otherwise parse list["Model"] / Model | None
            try:
                resolved[name] = eval(ann, globalns, model_locals)
            except Exception:
                resolved[name] = ann
        else:
            resolved[name] = ann
    return resolved


class ModelMeta(type):
    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        **kwargs: Any,
    ) -> ModelMeta:
        cls = super().__new__(mcs, name, bases, namespace)

        # Skip abstract base definitions, Model, DeclarativeBase, and direct `class Base(DeclarativeBase): pass`
        is_abstract = bool(namespace.get("__abstract__", False))
        is_declarative_root = any(b.__name__ == "DeclarativeBase" for b in bases) and (
            "__tablename__" not in namespace and not namespace.get("__annotations__")
        )
        if name in ("Model", "DeclarativeBase") or is_abstract or is_declarative_root:
            if is_declarative_root or "metadata" not in namespace and not any(
                hasattr(b, "metadata") for b in bases
            ):
                cls.metadata = MetaData()  # type: ignore[attr-defined]
            return cls

        # Determine owning MetaData (inherited from DeclarativeBase or Model)
        existing_md = getattr(cls, "metadata", None)
        metadata: MetaData = existing_md if isinstance(existing_md, MetaData) else Model.metadata
        cls.metadata = metadata  # type: ignore[attr-defined]

        tablename = namespace.get("__tablename__") or _default_tablename(name)
        cls.__tablename__ = tablename  # type: ignore[attr-defined]

        annotations = _resolve_annotations(cls)

        # Also catch fields defined with `col = Field(...)` without an annotation
        attr_names = list(annotations.keys())
        for k, v in namespace.items():
            if not k.startswith("_") and isinstance(v, (FieldInfo, RelationshipInfo)) and k not in annotations:
                attr_names.append(k)

        columns: list[Column] = []
        col_map: dict[str, Column] = {}
        field_defs: dict[str, Any] = {}
        defaults: dict[str, tuple[bool, Any]] = {}  # name -> (is_factory, value)
        required_fields: set[str] = set()
        bool_cols: list[bool] = []
        json_cols: list[bool] = []
        datetime_cols: list[bool] = []
        date_cols: list[bool] = []
        uuid_cols: list[bool] = []
        relationships: dict[str, RelationshipAttr] = {}
        hybrids: dict[str, Any] = {}
        for attr_name, raw_val in namespace.items():
            if not attr_name.startswith("_") and isinstance(
                raw_val, (hybrid_property, hybrid_method)
            ):
                hybrids[attr_name] = raw_val
        for base in bases:
            for attr_name, hval in getattr(base, "__ra_hybrids__", {}).items():
                hybrids.setdefault(attr_name, hval)

        pk_col: str | None = None

        for attr_name in attr_names:
            if attr_name in hybrids:
                continue
            raw_val = namespace.get(attr_name, _MISSING)
            if raw_val is _MISSING:
                for base in bases:
                    if hasattr(base, "__ra_field_defs__") and attr_name in base.__ra_field_defs__:
                        raw_val = base.__ra_field_defs__[attr_name]
                        break

            ann = annotations.get(attr_name)
            if ann is not None and get_origin(ann) is typing.ClassVar:
                continue

            if isinstance(raw_val, RelationshipInfo):
                _, _, is_many, inferred_target = (
                    _unwrap_annotation(ann)
                    if ann is not None
                    else (None, True, raw_val.secondary is not None, None)
                )
                rel_attr = RelationshipAttr(cls, attr_name, raw_val, inferred_target, is_many)  # type: ignore[arg-type]
                relationships[attr_name] = rel_attr
                setattr(cls, attr_name, _RelationshipDescriptor(rel_attr))
                continue

            py_type, ann_nullable, is_many_ann, rel_target_ann = (
                _unwrap_annotation(ann) if ann is not None else (str, False, False, None)
            )
            if (is_many_ann or rel_target_ann is not None) and isinstance(raw_val, RelationshipInfo):
                continue

            if isinstance(raw_val, FieldInfo):
                fi = raw_val
                field_defs[attr_name] = fi
            else:
                fi = FieldInfo(default=raw_val)

            sql_type = fi.col_type if fi.col_type is not None else _python_type_to_sql(py_type)
            is_nullable = fi.nullable if fi.nullable is not None else (False if fi.primary_key else ann_nullable)

            fk_obj: ForeignKey | None = None
            if isinstance(fi.foreign_key, ForeignKey):
                fk_obj = fi.foreign_key
            elif isinstance(fi.foreign_key, str):
                fk_obj = ForeignKey(
                    fi.foreign_key,
                    ondelete=fi.ondelete,
                    onupdate=fi.onupdate,
                )

            col_default = None
            if fi.default is not _MISSING and fi.default is not None and not callable(fi.default):
                col_default = fi.default

            col = Column(
                attr_name,
                sql_type,
                primary_key=fi.primary_key,
                autoincrement=fi.autoincrement,
                nullable=is_nullable,
                unique=fi.unique,
                index=fi.index,
                default=col_default,
                server_default=fi.server_default,
                foreign_key=fk_obj,
            )
            columns.append(col)
            col_map[attr_name] = col
            if fi.primary_key and pk_col is None:
                pk_col = attr_name

            type_name = getattr(getattr(sql_type, "_rust_type", None), "name", "")
            bool_cols.append(type_name == "Boolean")
            json_cols.append(type_name == "JSON")
            datetime_cols.append(type_name == "DateTime" and py_type is datetime.datetime)
            date_cols.append(type_name == "Date" or (type_name == "DateTime" and py_type is datetime.date))
            uuid_cols.append(type_name == "Uuid" or py_type is uuid.UUID)

            if fi.default_factory is not None:
                defaults[attr_name] = (True, fi.default_factory)
            elif fi.default is not _MISSING:
                if callable(fi.default):
                    defaults[attr_name] = (True, fi.default)
                else:
                    defaults[attr_name] = (False, fi.default)
            elif fi.primary_key and fi.autoincrement or is_nullable:
                defaults[attr_name] = (False, None)
            else:
                required_fields.add(attr_name)

        table = Table(tablename, metadata, *columns)
        cls.__table__ = table  # type: ignore[attr-defined]
        cls.__ra_columns__ = col_map  # type: ignore[attr-defined]
        cls.__ra_field_defs__ = field_defs  # type: ignore[attr-defined]
        cls.__ra_pk_col__ = pk_col  # type: ignore[attr-defined]
        cls.__ra_defaults__ = defaults  # type: ignore[attr-defined]
        cls.__ra_required__ = required_fields  # type: ignore[attr-defined]
        cls.__ra_bool_cols__ = bool_cols  # type: ignore[attr-defined]
        cls.__ra_json_cols__ = json_cols  # type: ignore[attr-defined]
        cls.__ra_datetime_cols__ = datetime_cols  # type: ignore[attr-defined]
        cls.__ra_date_cols__ = date_cols  # type: ignore[attr-defined]
        cls.__ra_uuid_cols__ = uuid_cols  # type: ignore[attr-defined]
        cls.__ra_relationships__ = relationships  # type: ignore[attr-defined]
        cls.__ra_hybrids__ = hybrids  # type: ignore[attr-defined]
        cls.c = table.c  # type: ignore[attr-defined]
        cls.col = table.c  # type: ignore[attr-defined]

        for col_name, col in col_map.items():
            setattr(cls, col_name, _ColumnDescriptor(col))

        _MODEL_REGISTRY.setdefault(name, []).append(weakref.ref(cls))  # type: ignore[arg-type]
        return cls


class Model(metaclass=ModelMeta):
    """Base class for declarative Python models backed by Rust tables and hydration."""

    __abstract__ = True
    metadata: typing.ClassVar[MetaData] = MetaData()
    __tablename__: str
    __table__: Table
    __ra_columns__: dict[str, Column]
    __ra_pk_col__: str | None
    __ra_defaults__: dict[str, tuple[bool, Any]]
    __ra_required__: set[str]
    __ra_bool_cols__: list[bool]
    __ra_json_cols__: list[bool]
    __ra_datetime_cols__: list[bool]
    __ra_date_cols__: list[bool]
    __ra_uuid_cols__: list[bool]
    __ra_relationships__: dict[str, RelationshipAttr]
    __ra_hybrids__: dict[str, Any]

    def __init__(self, **kwargs: Any) -> None:
        cols = self.__class__.__ra_columns__
        rels = self.__class__.__ra_relationships__
        hybrids = self.__class__.__ra_hybrids__
        for key in kwargs:
            if key not in cols and key not in rels and key not in hybrids:
                raise TypeError(
                    f"{self.__class__.__name__}() got an unexpected keyword argument '{key}'"
                )

        for col_name in cols:
            if col_name in kwargs:
                self.__dict__[col_name] = kwargs[col_name]
            elif col_name in self.__class__.__ra_defaults__:
                is_factory, val = self.__class__.__ra_defaults__[col_name]
                self.__dict__[col_name] = val() if is_factory else val
            elif col_name not in self.__class__.__ra_required__:
                self.__dict__[col_name] = None

        for rel_name in rels:
            if rel_name in kwargs:
                self.__dict__[rel_name] = kwargs[rel_name]

        for hybrid_name in hybrids:
            if hybrid_name in kwargs:
                setattr(self, hybrid_name, kwargs[hybrid_name])

        for col_name in cols:
            if col_name not in self.__dict__ and col_name in self.__class__.__ra_required__:
                raise TypeError(
                    f"{self.__class__.__name__}() missing required argument '{col_name}'"
                )

    def to_dict(self, *, exclude_none: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for col_name in self.__class__.__ra_columns__:
            val = self.__dict__.get(col_name)
            if exclude_none and val is None:
                continue
            out[col_name] = val
        return out

    @classmethod
    def from_dict(cls, data: typing.Mapping[str, Any]) -> Any:
        cols = cls.__ra_columns__
        filtered = {k: v for k, v in data.items() if k in cols}
        return cls(**filtered)

    def model_copy(self, *, update: typing.Mapping[str, Any] | None = None) -> Any:
        data = self.to_dict()
        if update:
            data.update(update)
        return self.__class__(**data)

    def __repr__(self) -> str:
        parts = [
            f"{col_name}={self.__dict__.get(col_name)!r}"
            for col_name in self.__class__.__ra_columns__
        ]
        return f"{self.__class__.__name__}({', '.join(parts)})"

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return False
        assert isinstance(other, Model)
        return all(
            self.__dict__.get(k) == other.__dict__.get(k)
            for k in self.__class__.__ra_columns__
        )


__all__ = [
    "Field",
    "FieldInfo",
    "Mapped",
    "Model",
    "RelationshipAttr",
    "relationship",
]
