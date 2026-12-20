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


class Boolean(TypeEngine):
    _rust_type = SqlType("Boolean")

    def __init__(self) -> None:
        self._rust_type = SqlType("Boolean")


class DateTime(TypeEngine):
    _rust_type = SqlType("DateTime")

    def __init__(self) -> None:
        self._rust_type = SqlType("DateTime")


class JSON(TypeEngine):
    _rust_type = SqlType("JSON")

    def __init__(self) -> None:
        self._rust_type = SqlType("JSON")


class LargeBinary(TypeEngine):
    _rust_type = SqlType("LargeBinary")

    def __init__(self) -> None:
        self._rust_type = SqlType("LargeBinary")


Blob = LargeBinary

__all__ = [
    "BigInteger",
    "Blob",
    "Boolean",
    "DateTime",
    "Float",
    "Integer",
    "JSON",
    "LargeBinary",
    "String",
    "Text",
    "TypeEngine",
]
