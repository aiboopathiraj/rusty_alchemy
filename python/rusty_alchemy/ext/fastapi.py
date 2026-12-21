from __future__ import annotations

import math
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from rusty_alchemy._core import func
from rusty_alchemy._select import select
from rusty_alchemy.exc import ArgumentError
from rusty_alchemy.model import Model

T = TypeVar("T")


@dataclass
class Page(Generic[T]):
    """Pydantic/FastAPI-friendly paginated result container."""

    items: list[T]
    total: int
    page: int
    per_page: int
    pages: int
    has_next: bool
    has_prev: bool

    def to_dict(self, *, exclude_none: bool = False, include_relationships: bool = False) -> dict[str, Any]:
        serialized = [
            item.to_dict(exclude_none=exclude_none, include_relationships=include_relationships)
            if isinstance(item, Model)
            else (dict(item._mapping) if hasattr(item, "_mapping") else item)
            for item in self.items
        ]
        return {
            "items": serialized,
            "total": self.total,
            "page": self.page,
            "per_page": self.per_page,
            "pages": self.pages,
            "has_next": self.has_next,
            "has_prev": self.has_prev,
        }


def _prepare_pagination(
    stmt_or_model: Any,
    *,
    page: int,
    per_page: int,
    filters: dict[str, Any],
) -> tuple[Any, Any]:
    if page < 1:
        raise ArgumentError("page must be >= 1")
    if per_page < 1:
        raise ArgumentError("per_page must be >= 1")

    if isinstance(stmt_or_model, type) and issubclass(stmt_or_model, Model):
        data_stmt = select(stmt_or_model)
        count_stmt = select(func.count()).select_from(stmt_or_model)
        for col_name, val in filters.items():
            col = stmt_or_model.__ra_columns__.get(col_name)
            if col is None:
                raise ArgumentError(
                    f"Unknown column '{col_name}' on model '{stmt_or_model.__name__}'"
                )
            data_stmt = data_stmt.where(col == val)
            count_stmt = count_stmt.where(col == val)
    else:
        data_stmt = stmt_or_model
        # Use CTE count wrapper so arbitrary filtered/joined Select statements count accurately
        count_cte = stmt_or_model.limit(None).offset(None).cte("__ra_page_src")
        count_stmt = select(func.count()).select_from(count_cte)

    paged_stmt = data_stmt.limit(per_page).offset((page - 1) * per_page)
    return count_stmt, paged_stmt


def _build_page(items: list[Any], total: int, page: int, per_page: int) -> Page[Any]:
    pages = max(1, math.ceil(total / per_page)) if total > 0 else 0
    return Page(
        items=items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
        has_next=page < pages,
        has_prev=page > 1 and pages > 0,
    )


def paginate(
    bind: Any,
    stmt_or_model: Any,
    *,
    page: int = 1,
    per_page: int = 20,
    **filters: Any,
) -> Page[Any]:
    """Execute a paginated query synchronously against a Database or Session."""
    count_stmt, paged_stmt = _prepare_pagination(
        stmt_or_model, page=page, per_page=per_page, filters=filters
    )
    total = int(bind.scalar(count_stmt) or 0)
    if getattr(paged_stmt, "_orm_model", None) is not None:
        items = list(bind.scalars(paged_stmt).all())
    else:
        items = list(bind.execute(paged_stmt).all())
    return _build_page(items, total, page, per_page)


async def async_paginate(
    async_bind: Any,
    stmt_or_model: Any,
    *,
    page: int = 1,
    per_page: int = 20,
    **filters: Any,
) -> Page[Any]:
    """Execute a paginated query asynchronously against an AsyncDatabase or AsyncSession."""
    count_stmt, paged_stmt = _prepare_pagination(
        stmt_or_model, page=page, per_page=per_page, filters=filters
    )
    total = int((await async_bind.scalar(count_stmt)) or 0)
    if getattr(paged_stmt, "_orm_model", None) is not None:
        items = list((await async_bind.scalars(paged_stmt)).all())
    else:
        items = list((await async_bind.execute(paged_stmt)).all())
    return _build_page(items, total, page, per_page)


def db_dependency(db: Any) -> Callable[[], Iterator[Any]]:
    """FastAPI/Litestar sync dependency yielding a transactional Database block."""

    def _get_db() -> Iterator[Any]:
        with db.transaction():
            yield db

    return _get_db


def session_dependency(session_factory: Callable[[], Any]) -> Callable[[], Iterator[Any]]:
    """FastAPI/Litestar sync dependency yielding a managed Session with auto-commit/rollback."""

    def _get_session() -> Iterator[Any]:
        session = session_factory()
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    return _get_session


def async_db_dependency(async_db: Any) -> Callable[[], AsyncIterator[Any]]:
    """FastAPI/Litestar async dependency yielding a transactional AsyncDatabase block."""

    async def _get_async_db() -> AsyncIterator[Any]:
        async with async_db.transaction():
            yield async_db

    return _get_async_db


def async_session_dependency(
    async_session_factory: Callable[[], Any],
) -> Callable[[], AsyncIterator[Any]]:
    """FastAPI/Litestar async dependency yielding a managed AsyncSession with auto-commit/rollback."""

    async def _get_async_session() -> AsyncIterator[Any]:
        session = async_session_factory()
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
        finally:
            await session.close()

    return _get_async_session


__all__ = [
    "Page",
    "async_db_dependency",
    "async_paginate",
    "async_session_dependency",
    "db_dependency",
    "paginate",
    "session_dependency",
]
