from __future__ import annotations

from collections.abc import Callable
from typing import Any, Generic, TypeVar

T = TypeVar("T")


class hybrid_property(Generic[T]):
    """SQLAlchemy-compatible hybrid property supporting Python instance evaluation and SQL expressions."""

    def __init__(
        self,
        fget: Callable[[Any], T],
        fset: Callable[[Any, T], None] | None = None,
        fdel: Callable[[Any], None] | None = None,
        expr: Callable[[Any], Any] | None = None,
    ) -> None:
        self.fget = fget
        self.fset = fset
        self.fdel = fdel
        self.expr = expr
        self.__doc__ = getattr(fget, "__doc__", None)
        self.__name__ = getattr(fget, "__name__", "")

    def setter(self, fset: Callable[[Any, T], None]) -> hybrid_property[T]:
        return type(self)(self.fget, fset=fset, fdel=self.fdel, expr=self.expr)

    def deleter(self, fdel: Callable[[Any], None]) -> hybrid_property[T]:
        return type(self)(self.fget, fset=self.fset, fdel=fdel, expr=self.expr)

    def expression(self, expr: Callable[[Any], Any]) -> hybrid_property[T]:
        return type(self)(self.fget, fset=self.fset, fdel=self.fdel, expr=expr)

    def __ra_hybrid_expr__(self, owner: Any) -> Any:
        fn = self.expr if self.expr is not None else self.fget
        if isinstance(fn, classmethod):
            return fn.__get__(None, owner)()
        return fn(owner)

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return self.__ra_hybrid_expr__(owner)
        return self.fget(instance)

    def __set__(self, instance: Any, value: T) -> None:
        if self.fset is None:
            raise AttributeError(f"can't set attribute '{self.__name__}'")
        self.fset(instance, value)

    def __delete__(self, instance: Any) -> None:
        if self.fdel is None:
            raise AttributeError(f"can't delete attribute '{self.__name__}'")
        self.fdel(instance)


class hybrid_method:
    """SQLAlchemy-compatible hybrid method supporting instance and class-level SQL calls."""

    def __init__(
        self,
        func: Callable[..., Any],
        expr: Callable[..., Any] | None = None,
    ) -> None:
        self.func = func
        self.expr = expr
        self.__doc__ = getattr(func, "__doc__", None)
        self.__name__ = getattr(func, "__name__", "")

    def expression(self, expr: Callable[..., Any]) -> hybrid_method:
        return type(self)(self.func, expr=expr)

    def __get__(self, instance: Any, owner: Any = None) -> Callable[..., Any]:
        if instance is None:
            fn = self.expr if self.expr is not None else self.func
            if isinstance(fn, classmethod):
                return fn.__get__(None, owner)
            return fn.__get__(owner, type(owner)) if hasattr(fn, "__get__") else (lambda *a, **kw: fn(owner, *a, **kw))
        return self.func.__get__(instance, owner)


__all__ = ["hybrid_method", "hybrid_property"]
