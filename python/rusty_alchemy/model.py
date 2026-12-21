from __future__ import annotations

import datetime
import re
import sys
import typing
import uuid
import weakref
from typing import Any, Generic, TypeVar, Union, get_args, get_origin

from rusty_alchemy._core import Column, ForeignKey, MetaData, Table, and_
from rusty_alchemy.exc import ArgumentError, OperationalError
from rusty_alchemy.ext.associationproxy import association_proxy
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


class declared_attr:
    """Descriptor allowing mixin columns, relationships, or directives per mapped subclass."""

    def __init__(self, fget: typing.Callable[[type[Any]], Any]) -> None:
        self.fget = fget
        self.__doc__ = getattr(fget, "__doc__", None)
        self.__name__ = getattr(fget, "__name__", "")

    @classmethod
    def directive(cls, fget: typing.Callable[[type[Any]], Any]) -> declared_attr:
        return cls(fget)

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        target = owner if owner is not None else type(instance)
        return self.fget(target)


def model_pk_cols(model_cls: type[Model]) -> tuple[str, ...]:
    cols = getattr(model_cls, "__ra_pk_cols__", None)
    if cols is not None:
        return tuple(cols)
    pk = getattr(model_cls, "__ra_pk_col__", None)
    return (pk,) if pk else ()


def model_is_single_autoinc_pk(model_cls: type[Model]) -> bool:
    pks = model_pk_cols(model_cls)
    if len(pks) != 1:
        return False
    col = model_cls.__ra_columns__.get(pks[0])
    return bool(col is not None and col.autoincrement)


def model_pk_tuple(instance: Model) -> tuple[Any, ...] | None:
    pks = model_pk_cols(instance.__class__)
    if not pks:
        return None
    vals = [instance.__dict__.get(c) for c in pks]
    if any(v is None for v in vals):
        return None
    return tuple(vals)


def model_pk_key(model_cls: type[Model], pk: Any) -> tuple[Any, ...]:
    pks = model_pk_cols(model_cls)
    if not pks:
        raise ArgumentError(f"Model '{model_cls.__name__}' does not define a primary_key")
    if len(pks) == 1:
        if isinstance(pk, typing.Mapping):
            return (pk[pks[0]],)
        if isinstance(pk, tuple) and len(pk) == 1:
            return pk
        return (pk,)
    if isinstance(pk, typing.Mapping):
        return tuple(pk[c] for c in pks)
    if isinstance(pk, (tuple, list)) and len(pk) == len(pks):
        return tuple(pk)
    raise ArgumentError(
        f"Composite primary key lookup for '{model_cls.__name__}' expected {len(pks)} values {pks}, got {pk!r}"
    )


def model_pk_where(model_cls: type[Model], target: Any) -> Any:
    pks = model_pk_cols(model_cls)
    if not pks:
        return None
    cols = model_cls.__ra_columns__
    if isinstance(target, Model):
        vals = [target.__dict__.get(c) for c in pks]
        if any(v is None for v in vals):
            return None
        key_tuple = tuple(vals)
    else:
        key_tuple = model_pk_key(model_cls, target)
    preds = [cols[c] == v for c, v in zip(pks, key_tuple, strict=True)]
    return preds[0] if len(preds) == 1 else and_(*preds)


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
            from rusty_alchemy._select import select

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


def _build_col_from_spec(spec: dict[str, Any]) -> Column:
    return Column(
        spec["name"],
        spec["sql_type"],
        primary_key=spec["primary_key"],
        autoincrement=spec["autoincrement"],
        nullable=spec["nullable"],
        unique=spec["unique"],
        index=spec["index"],
        default=spec["default"],
        server_default=spec["server_default"],
        foreign_key=spec["foreign_key"],
    )


def _apply_table_metadata(
    target_cls: type[Any],
    table: Table,
    col_map: dict[str, Column],
    col_specs: dict[str, dict[str, Any]],
) -> None:
    bool_cols: list[bool] = []
    json_cols: list[bool] = []
    datetime_cols: list[bool] = []
    date_cols: list[bool] = []
    uuid_cols: list[bool] = []
    for cname in col_map:
        spec = col_specs[cname]
        type_name = spec["type_name"]
        py_type = spec["py_type"]
        bool_cols.append(type_name == "Boolean")
        json_cols.append(type_name == "JSON")
        datetime_cols.append(type_name == "DateTime" and py_type is datetime.datetime)
        date_cols.append(type_name == "Date" or (type_name == "DateTime" and py_type is datetime.date))
        uuid_cols.append(type_name == "Uuid" or py_type is uuid.UUID)

    target_cls.__table__ = table
    target_cls.__ra_columns__ = col_map
    target_cls.__ra_col_specs__ = col_specs
    target_cls.__ra_bool_cols__ = bool_cols
    target_cls.__ra_json_cols__ = json_cols
    target_cls.__ra_datetime_cols__ = datetime_cols
    target_cls.__ra_date_cols__ = date_cols
    target_cls.__ra_uuid_cols__ = uuid_cols
    target_cls.c = table.c
    target_cls.col = table.c
    for cname, col in col_map.items():
        setattr(target_cls, cname, _ColumnDescriptor(col))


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

        # Identify parent mapped Model base (if inheriting from a concrete mapped Model)
        base_model: type[Model] | None = None
        for b in cls.__mro__[1:]:
            if (
                isinstance(b, type)
                and issubclass(b, Model)
                and b is not Model
                and getattr(b, "__name__", None) != "DeclarativeBase"
                and not getattr(b, "__dict__", {}).get("__abstract__", False)
                and hasattr(b, "__table__")
            ):
                base_model = b
                break

        # Evaluate __tablename__ (supporting @declared_attr.directive)
        raw_tn = namespace.get("__tablename__", _MISSING)
        if raw_tn is _MISSING:
            for b in cls.__mro__[1:]:
                if b in (Model, object) or getattr(b, "__name__", None) == "DeclarativeBase":
                    continue
                if "__tablename__" in b.__dict__ and isinstance(b.__dict__["__tablename__"], declared_attr):
                    raw_tn = b.__dict__["__tablename__"]
                    break
        if isinstance(raw_tn, declared_attr):
            tablename = raw_tn.fget(cls)
        elif raw_tn is not _MISSING:
            tablename = str(raw_tn)
        elif base_model is not None:
            tablename = base_model.__tablename__
        else:
            tablename = _default_tablename(name)
        cls.__tablename__ = tablename  # type: ignore[attr-defined]

        mapper_args = dict(namespace.get("__mapper_args__", {}))
        poly_root: type[Any] | None = None
        poly_kind: str | None = None
        poly_on: str | None = None
        poly_identity: Any = mapper_args.get("polymorphic_identity")

        if base_model is not None:
            poly_root = getattr(base_model, "__ra_poly_base__", None) or base_model
            poly_on = mapper_args.get("polymorphic_on") or getattr(base_model, "__ra_poly_on__", None)
            poly_kind = "single" if tablename == base_model.__tablename__ else "joined"
        elif "polymorphic_on" in mapper_args:
            poly_root = cls
            poly_on = mapper_args["polymorphic_on"]
            poly_kind = "single"

        annotations = _resolve_annotations(cls)

        # Collect attributes from namespace and non-Model mixins (preserving declaration order)
        own_mro_sources: list[type[Any]] = []
        for b in reversed(cls.__mro__):
            if b is cls or b in (Model, object) or getattr(b, "__name__", None) == "DeclarativeBase":
                continue
            if base_model is not None and issubclass(base_model, b):
                continue
            own_mro_sources.append(b)

        attr_names: list[str] = []
        seen_attr: set[str] = set()
        if base_model is None:
            for k in annotations:
                if k not in seen_attr:
                    seen_attr.add(k)
                    attr_names.append(k)
            for src in own_mro_sources:
                for k, v in src.__dict__.items():
                    if not k.startswith("_") and k not in seen_attr and isinstance(
                        v, (FieldInfo, RelationshipInfo, declared_attr)
                    ):
                        seen_attr.add(k)
                        attr_names.append(k)
            for k, v in namespace.items():
                if not k.startswith("_") and k not in seen_attr and isinstance(
                    v, (FieldInfo, RelationshipInfo, declared_attr)
                ):
                    seen_attr.add(k)
                    attr_names.append(k)
        else:
            # Mapped subclass: inspect attributes defined on cls or new mixins on cls
            local_ann_keys = list(namespace.get("__annotations__", {}).keys())
            for src in own_mro_sources:
                for k in getattr(src, "__annotations__", {}):
                    if k not in seen_attr:
                        seen_attr.add(k)
                        attr_names.append(k)
                for k, v in src.__dict__.items():
                    if not k.startswith("_") and k not in seen_attr and isinstance(
                        v, (FieldInfo, RelationshipInfo, declared_attr)
                    ):
                        seen_attr.add(k)
                        attr_names.append(k)
            for k in local_ann_keys:
                if not k.startswith("_") and k not in seen_attr:
                    seen_attr.add(k)
                    attr_names.append(k)
            for k, v in namespace.items():
                if not k.startswith("_") and k not in seen_attr and isinstance(
                    v, (FieldInfo, RelationshipInfo, declared_attr)
                ):
                    seen_attr.add(k)
                    attr_names.append(k)

        hybrids: dict[str, Any] = {}
        proxies: set[str] = set()
        for src in [*own_mro_sources, cls]:
            src_dict = namespace if src is cls else src.__dict__
            for attr_name, raw_val in src_dict.items():
                if attr_name.startswith("_"):
                    continue
                if isinstance(raw_val, (hybrid_property, hybrid_method)):
                    hybrids[attr_name] = raw_val
                elif isinstance(raw_val, association_proxy):
                    proxies.add(attr_name)
        for base in bases:
            for attr_name, hval in getattr(base, "__ra_hybrids__", {}).items():
                hybrids.setdefault(attr_name, hval)
            proxies.update(getattr(base, "__ra_proxies__", set()))

        own_columns: list[Column] = []
        own_col_map: dict[str, Column] = {}
        own_col_specs: dict[str, dict[str, Any]] = {}
        field_defs: dict[str, Any] = (
            dict(getattr(base_model, "__ra_field_defs__", {})) if base_model else {}
        )
        defaults: dict[str, tuple[bool, Any]] = (
            dict(getattr(base_model, "__ra_defaults__", {})) if base_model else {}
        )
        required_fields: set[str] = (
            set(getattr(base_model, "__ra_required__", set())) if base_model else set()
        )
        relationships: dict[str, RelationshipAttr] = (
            dict(getattr(base_model, "__ra_relationships__", {})) if base_model else {}
        )

        for attr_name in attr_names:
            if attr_name in hybrids or attr_name in proxies:
                continue
            raw_val = namespace.get(attr_name, _MISSING)
            if raw_val is _MISSING:
                for src in reversed(own_mro_sources):
                    if attr_name in src.__dict__:
                        raw_val = src.__dict__[attr_name]
                        break
            if raw_val is _MISSING and base_model is None:
                for base in bases:
                    if hasattr(base, "__ra_field_defs__") and attr_name in base.__ra_field_defs__:
                        raw_val = base.__ra_field_defs__[attr_name]
                        break

            if isinstance(raw_val, declared_attr):
                raw_val = raw_val.fget(cls)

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
            is_nullable = (
                fi.nullable if fi.nullable is not None else (False if fi.primary_key else ann_nullable)
            )
            # Single-table inheritance subclass columns should allow NULL unless defaulted
            if base_model is not None and poly_kind == "single" and fi.nullable is None and not fi.primary_key and fi.default is _MISSING:
                is_nullable = True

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

            type_name = getattr(getattr(sql_type, "_rust_type", None), "name", "")
            spec = {
                "name": attr_name,
                "sql_type": sql_type,
                "type_name": type_name,
                "py_type": py_type,
                "primary_key": fi.primary_key,
                "autoincrement": fi.autoincrement,
                "nullable": is_nullable,
                "unique": fi.unique,
                "index": fi.index,
                "default": col_default,
                "server_default": fi.server_default,
                "foreign_key": fk_obj,
            }
            col = _build_col_from_spec(spec)
            own_columns.append(col)
            own_col_map[attr_name] = col
            own_col_specs[attr_name] = spec

            if fi.default_factory is not None:
                defaults[attr_name] = (True, fi.default_factory)
                required_fields.discard(attr_name)
            elif fi.default is not _MISSING:
                if callable(fi.default):
                    defaults[attr_name] = (True, fi.default)
                else:
                    defaults[attr_name] = (False, fi.default)
                required_fields.discard(attr_name)
            elif (fi.primary_key and fi.autoincrement) or is_nullable:
                defaults[attr_name] = (False, None)
                required_fields.discard(attr_name)
            else:
                required_fields.add(attr_name)

        if base_model is not None and poly_kind == "single":
            # Rebuild shared STI Table cleanly combining base + subclass columns
            assert poly_root is not None
            root_specs = dict(getattr(poly_root, "__ra_col_specs__", {}))
            merged_specs = dict(root_specs)
            for cname, spec in own_col_specs.items():
                if cname not in merged_specs:
                    merged_specs[cname] = spec
            merged_cols = [_build_col_from_spec(s) for s in merged_specs.values()]
            merged_table = Table(tablename, metadata, *merged_cols)
            merged_col_map = {c.name: c for c in merged_cols}

            # Refresh table + columns on root & all STI siblings sharing this table
            targets_to_refresh = [poly_root]
            for reg_sub in getattr(poly_root, "__ra_poly_map__", {}).values():
                if getattr(reg_sub, "__ra_poly_kind__", None) == "single":
                    targets_to_refresh.append(reg_sub)
            for tgt in targets_to_refresh:
                _apply_table_metadata(tgt, merged_table, merged_col_map, merged_specs)

            _apply_table_metadata(cls, merged_table, merged_col_map, merged_specs)
            cls.__ra_own_columns__ = merged_col_map  # type: ignore[attr-defined]
        elif base_model is not None and poly_kind == "joined":
            own_table = Table(tablename, metadata, *own_columns)
            all_col_map = {**base_model.__ra_columns__, **own_col_map}
            all_specs = {**getattr(base_model, "__ra_col_specs__", {}), **own_col_specs}
            _apply_table_metadata(cls, own_table, all_col_map, all_specs)
            cls.__ra_own_columns__ = own_col_map  # type: ignore[attr-defined]
        else:
            table = Table(tablename, metadata, *own_columns)
            _apply_table_metadata(cls, table, own_col_map, own_col_specs)
            cls.__ra_own_columns__ = own_col_map  # type: ignore[attr-defined]

        # Recompute PK tuple and enforce required composite PK parts without defaults
        pk_cols_list = [
            cname
            for cname, col in cls.__ra_columns__.items()  # type: ignore[attr-defined]
            if col.primary_key
        ]
        if len(pk_cols_list) > 1:
            for pk_name in pk_cols_list:
                spec = cls.__ra_col_specs__[pk_name]  # type: ignore[attr-defined]
                if spec["default"] is None and not spec["nullable"] and pk_name not in field_defs:
                    pass
                fdef = field_defs.get(pk_name)
                has_explicit_def = (
                    fdef is not None
                    and (fdef.default is not _MISSING or fdef.default_factory is not None)
                )
                if not has_explicit_def and not spec["nullable"]:
                    defaults.pop(pk_name, None)
                    required_fields.add(pk_name)

        if poly_on and poly_identity is not None:
            defaults[poly_on] = (False, poly_identity)
            required_fields.discard(poly_on)

        cls.__ra_field_defs__ = field_defs  # type: ignore[attr-defined]
        cls.__ra_pk_cols__ = tuple(pk_cols_list)  # type: ignore[attr-defined]
        cls.__ra_pk_col__ = pk_cols_list[0] if len(pk_cols_list) == 1 else None  # type: ignore[attr-defined]
        cls.__ra_defaults__ = defaults  # type: ignore[attr-defined]
        cls.__ra_required__ = required_fields  # type: ignore[attr-defined]
        cls.__ra_relationships__ = relationships  # type: ignore[attr-defined]
        cls.__ra_hybrids__ = hybrids  # type: ignore[attr-defined]
        cls.__ra_proxies__ = proxies  # type: ignore[attr-defined]
        cls.__ra_poly_base__ = poly_root  # type: ignore[attr-defined]
        cls.__ra_poly_kind__ = poly_kind  # type: ignore[attr-defined]
        cls.__ra_poly_on__ = poly_on  # type: ignore[attr-defined]
        cls.__ra_poly_identity__ = poly_identity  # type: ignore[attr-defined]
        if poly_kind == "joined" and base_model is not None:
            cls.__ra_poly_chain__ = [*getattr(base_model, "__ra_poly_chain__", [base_model]), cls]  # type: ignore[attr-defined]
        else:
            cls.__ra_poly_chain__ = [cls]  # type: ignore[attr-defined]

        if poly_root is cls:
            cls.__ra_poly_map__ = {}  # type: ignore[attr-defined]
            if poly_identity is not None:
                cls.__ra_poly_map__[poly_identity] = cls  # type: ignore[attr-defined]
        elif poly_root is not None and poly_identity is not None:
            poly_root.__ra_poly_map__[poly_identity] = cls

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
    __ra_proxies__: set[str]
    __ra_pk_cols__: tuple[str, ...]
    __ra_own_columns__: dict[str, Column]
    __ra_col_specs__: dict[str, dict[str, Any]]
    __ra_poly_base__: type[Any] | None
    __ra_poly_kind__: str | None
    __ra_poly_on__: str | None
    __ra_poly_identity__: Any
    __ra_poly_map__: dict[Any, type[Model]]
    __ra_poly_chain__: list[type[Model]]

    def __init__(self, **kwargs: Any) -> None:
        cols = self.__class__.__ra_columns__
        rels = self.__class__.__ra_relationships__
        hybrids = self.__class__.__ra_hybrids__
        proxies = getattr(self.__class__, "__ra_proxies__", set())
        for key in kwargs:
            if key not in cols and key not in rels and key not in hybrids and key not in proxies:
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

        for proxy_name in proxies:
            if proxy_name in kwargs:
                setattr(self, proxy_name, kwargs[proxy_name])

        for col_name in cols:
            if col_name not in self.__dict__ and col_name in self.__class__.__ra_required__:
                raise TypeError(
                    f"{self.__class__.__name__}() missing required argument '{col_name}'"
                )

    def to_dict(
        self,
        *,
        exclude_none: bool = False,
        include_relationships: bool = False,
        _seen: set[int] | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for col_name in self.__class__.__ra_columns__:
            val = self.__dict__.get(col_name)
            if exclude_none and val is None:
                continue
            out[col_name] = val
        if include_relationships:
            visited = set() if _seen is None else _seen
            visited.add(id(self))
            for rel_name in self.__class__.__ra_relationships__:
                if rel_name not in self.__dict__:
                    continue
                rel_val = self.__dict__[rel_name]
                if isinstance(rel_val, list):
                    out[rel_name] = [
                        item.to_dict(
                            exclude_none=exclude_none,
                            include_relationships=True,
                            _seen=visited,
                        )
                        if isinstance(item, Model) and id(item) not in visited
                        else None
                        for item in rel_val
                    ]
                elif isinstance(rel_val, Model) and id(rel_val) not in visited:
                    out[rel_name] = rel_val.to_dict(
                        exclude_none=exclude_none,
                        include_relationships=True,
                        _seen=visited,
                    )
                elif rel_val is None and not exclude_none:
                    out[rel_name] = None
        return out

    def model_dump(
        self,
        *,
        exclude_none: bool = False,
        include_relationships: bool = False,
    ) -> dict[str, Any]:
        return self.to_dict(
            exclude_none=exclude_none,
            include_relationships=include_relationships,
        )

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
    "declared_attr",
    "model_is_single_autoinc_pk",
    "model_pk_cols",
    "model_pk_key",
    "model_pk_tuple",
    "model_pk_where",
    "relationship",
]
