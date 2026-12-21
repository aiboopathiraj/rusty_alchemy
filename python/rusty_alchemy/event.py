from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rusty_alchemy.exc import ArgumentError

_ORM_EVENTS = frozenset(
    {
        "before_insert",
        "after_insert",
        "before_update",
        "after_update",
        "before_delete",
        "after_delete",
    }
)
_SESSION_EVENTS = frozenset({"after_commit", "after_rollback"})
_VALID_EVENTS = _ORM_EVENTS | _SESSION_EVENTS

# Maps (id(target), event_name) -> (target, [callbacks...])
_LISTENERS: dict[tuple[int, str], tuple[Any, list[Callable[..., Any]]]] = {}


def listen(target: Any, identifier: str, fn: Callable[..., Any]) -> None:
    """Register a listener callback for an ORM or Session lifecycle event."""
    if identifier not in _VALID_EVENTS:
        raise ArgumentError(
            f"Unknown event '{identifier}'. Supported events: {sorted(_VALID_EVENTS)}"
        )
    key = (id(target), identifier)
    entry = _LISTENERS.get(key)
    if entry is None:
        _LISTENERS[key] = (target, [fn])
    else:
        entry[1].append(fn)


def listens_for(target: Any, identifier: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator registering a listener for an ORM or Session lifecycle event."""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        listen(target, identifier, fn)
        return fn

    return decorator


def remove(target: Any, identifier: str, fn: Callable[..., Any]) -> None:
    """Remove a previously registered event listener."""
    key = (id(target), identifier)
    entry = _LISTENERS.get(key)
    if entry is None:
        return
    try:
        entry[1].remove(fn)
    except ValueError:
        return
    if not entry[1]:
        _LISTENERS.pop(key, None)


def contains(target: Any, identifier: str, fn: Callable[..., Any]) -> bool:
    """Return True if callback fn is registered on target for identifier."""
    entry = _LISTENERS.get((id(target), identifier))
    return entry is not None and fn in entry[1]


def clear_all() -> None:
    """Remove all registered event listeners (primarily for test isolation)."""
    _LISTENERS.clear()


def _iter_cls_listeners(target_cls: type[Any], identifier: str) -> list[Callable[..., Any]]:
    callbacks: list[Callable[..., Any]] = []
    # Walk from base classes toward specific subclass (SQLAlchemy order)
    for base in reversed(target_cls.__mro__):
        entry = _LISTENERS.get((id(base), identifier))
        if entry is not None and entry[0] is base:
            callbacks.extend(entry[1])
    return callbacks


def has_orm_listeners(target_cls: type[Any], *identifiers: str) -> bool:
    """Fast check to avoid extra work when no ORM listeners are registered."""
    for base in target_cls.__mro__:
        for ident in identifiers:
            entry = _LISTENERS.get((id(base), ident))
            if entry is not None and entry[0] is base and entry[1]:
                return True
    return False


def dispatch_orm_event(identifier: str, conn: Any, instance: Any) -> None:
    """Invoke registered ORM lifecycle listeners with (mapper_cls, connection, instance)."""
    cls = instance.__class__
    for fn in _iter_cls_listeners(cls, identifier):
        fn(cls, conn, instance)


def dispatch_session_event(identifier: str, target: Any) -> None:
    """Invoke registered Session/Database lifecycle listeners with (target,)."""
    callbacks: list[Callable[..., Any]] = []
    for base in reversed(type(target).__mro__):
        entry = _LISTENERS.get((id(base), identifier))
        if entry is not None and entry[0] is base:
            callbacks.extend(entry[1])
    inst_entry = _LISTENERS.get((id(target), identifier))
    if inst_entry is not None and inst_entry[0] is target:
        callbacks.extend(inst_entry[1])
    for fn in callbacks:
        fn(target)


__all__ = ["clear_all", "contains", "listen", "listens_for", "remove"]
