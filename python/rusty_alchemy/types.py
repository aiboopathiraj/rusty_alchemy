from __future__ import annotations

from rusty_alchemy._core import SqlType


class TypeEngine:
    """Base SQL column type descriptor backed by Rust SqlType."""

    _rust_type: SqlType

    def __repr__(self) -> str:
        return repr(self._rust_type)


class Integer(TypeEngine):
    _rust_type = SqlType("Integer")

    def __init__(self) -> None:
        self._rust_type = SqlType("Integer")


class SmallInteger(TypeEngine):
    _rust_type = SqlType("SmallInteger")

    def __init__(self) -> None:
        self._rust_type = SqlType("SmallInteger")


class BigInteger(TypeEngine):
    _rust_type = SqlType("BigInteger")

    def __init__(self) -> None:
        self._rust_type = SqlType("BigInteger")


class String(TypeEngine):
    _rust_type = SqlType("String")

    def __init__(self, length: int | None = None) -> None:
        self.length = length
        self._rust_type = SqlType("String", length)


class Text(TypeEngine):
    _rust_type = SqlType("Text")

    def __init__(self) -> None:
        self._rust_type = SqlType("Text")


class Float(TypeEngine):
    _rust_type = SqlType("Float")

    def __init__(self) -> None:
        self._rust_type = SqlType("Float")


class Numeric(TypeEngine):
    _rust_type = SqlType("Numeric")

    def __init__(self, precision: int | None = None, scale: int | None = None) -> None:
        self.precision = precision
        self.scale = scale
        self._rust_type = SqlType("Numeric")


class Boolean(TypeEngine):
    _rust_type = SqlType("Boolean")

    def __init__(self) -> None:
        self._rust_type = SqlType("Boolean")


class DateTime(TypeEngine):
    _rust_type = SqlType("DateTime")

    def __init__(self, timezone: bool = False) -> None:
        self.timezone = timezone
        self._rust_type = SqlType("DateTime")


class Date(TypeEngine):
    _rust_type = SqlType("Date")

    def __init__(self) -> None:
        self._rust_type = SqlType("Date")


class Uuid(TypeEngine):
    _rust_type = SqlType("Uuid")

    def __init__(self, as_uuid: bool = True) -> None:
        self.as_uuid = as_uuid
        self._rust_type = SqlType("Uuid")


UUID = Uuid


class JSON(TypeEngine):
    _rust_type = SqlType("JSON")

    def __init__(self) -> None:
        self._rust_type = SqlType("JSON")


class LargeBinary(TypeEngine):
    _rust_type = SqlType("LargeBinary")

    def __init__(self, length: int | None = None) -> None:
        self.length = length
        self._rust_type = SqlType("LargeBinary")


Blob = LargeBinary

__all__ = [
    "BigInteger",
    "Blob",
    "Boolean",
    "Date",
    "DateTime",
    "Float",
    "Integer",
    "JSON",
    "LargeBinary",
    "Numeric",
    "SmallInteger",
    "String",
    "Text",
    "TypeEngine",
    "UUID",
    "Uuid",
]
