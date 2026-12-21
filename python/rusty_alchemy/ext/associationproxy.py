from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any


class _AssociationListProxy:
    """Mutable collection proxy delegating element reads/writes to an underlying relationship."""

    def __init__(
        self,
        instance: Any,
        target_collection: str,
        value_attr: str,
        creator: Callable[[Any], Any] | None,
    ) -> None:
        self._instance = instance
        self._target_collection = target_collection
        self._value_attr = value_attr
        self._creator = creator

    def _backing_list(self) -> list[Any]:
        val = getattr(self._instance, self._target_collection)
        if val is None:
            val = []
            setattr(self._instance, self._target_collection, val)
        return list(val) if not isinstance(val, list) else val

    def _build_item(self, value: Any) -> Any:
        if self._creator is not None:
            return self._creator(value)
        rel_attr = self._instance.__class__.__ra_relationships__.get(self._target_collection)
        if rel_attr is not None:
            target_cls = rel_attr.resolve_target()
            return target_cls(**{self._value_attr: value})
        raise TypeError(
            f"Cannot append {value!r} without a creator for association_proxy('{self._target_collection}', '{self._value_attr}')"
        )

    def __iter__(self) -> Iterator[Any]:
        return (getattr(item, self._value_attr) for item in self._backing_list())

    def __len__(self) -> int:
        return len(self._backing_list())

    def __getitem__(self, idx: int | slice) -> Any:
        vals = list(self)
        return vals[idx]

    def __contains__(self, value: object) -> bool:
        return any(v == value for v in self)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _AssociationListProxy):
            return list(self) == list(other)
        if isinstance(other, list):
            return list(self) == other
        return False

    def __repr__(self) -> str:
        return repr(list(self))

    def append(self, value: Any) -> None:
        self._backing_list().append(self._build_item(value))

    def extend(self, values: Iterable[Any]) -> None:
        backing = self._backing_list()
        for v in values:
            backing.append(self._build_item(v))

    def remove(self, value: Any) -> None:
        backing = self._backing_list()
        for idx, item in enumerate(backing):
            if getattr(item, self._value_attr) == value:
                del backing[idx]
                return
        raise ValueError(f"{value!r} not in association proxy list")

    def clear(self) -> None:
        self._backing_list().clear()


class association_proxy:
    """SQLAlchemy-compatible descriptor projecting an attribute across a relationship."""

    def __init__(
        self,
        target_collection: str,
        value_attr: str,
        *,
        creator: Callable[[Any], Any] | None = None,
    ) -> None:
        self.target_collection = target_collection
        self.value_attr = value_attr
        self.creator = creator
        self.__name__ = ""

    def __set_name__(self, owner: type[Any], name: str) -> None:
        self.__name__ = name

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return self
        rel_attr = instance.__class__.__ra_relationships__.get(self.target_collection)
        if rel_attr is not None and not rel_attr.is_many:
            target = getattr(instance, self.target_collection)
            return getattr(target, self.value_attr) if target is not None else None
        return _AssociationListProxy(
            instance, self.target_collection, self.value_attr, self.creator
        )

    def __set__(self, instance: Any, values: Any) -> None:
        rel_attr = instance.__class__.__ra_relationships__.get(self.target_collection)
        if rel_attr is not None and not rel_attr.is_many:
            target = getattr(instance, self.target_collection)
            if target is not None:
                setattr(target, self.value_attr, values)
            return
        proxy = _AssociationListProxy(
            instance, self.target_collection, self.value_attr, self.creator
        )
        new_items = [proxy._build_item(v) for v in values]
        setattr(instance, self.target_collection, new_items)


__all__ = ["association_proxy"]
