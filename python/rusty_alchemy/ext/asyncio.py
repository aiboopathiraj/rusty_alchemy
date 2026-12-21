from __future__ import annotations

import asyncio
import contextlib
import contextvars
from collections.abc import AsyncIterator, Callable, Coroutine, Generator, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from rusty_alchemy._core import Connection, Engine, Result, create_engine
from rusty_alchemy._select import select
from rusty_alchemy.compat import Session, _SessionModelResult
from rusty_alchemy.db import Database, ModelScalarResult
from rusty_alchemy.event import dispatch_session_event
from rusty_alchemy.exc import ArgumentError
from rusty_alchemy.model import Model, model_pk_where

M = TypeVar("M", bound=Model)
T = TypeVar("T")


class AsyncResultStream:
    """Async iterator over rows, mappings, or hydrated models."""

    def __init__(self, items: list[Any], *, chunk_size: int = 256) -> None:
        self._items = items
        self._chunk_size = chunk_size
        self._idx = 0

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        if self._idx >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._idx]
        self._idx += 1
        if self._idx % self._chunk_size == 0:
            await asyncio.sleep(0)
        return item

    async def all(self) -> list[Any]:
        rest = self._items[self._idx :]
        self._idx = len(self._items)
        return rest

    async def first(self) -> Any | None:
        if self._idx >= len(self._items):
            return None
        val = self._items[self._idx]
        self._idx = len(self._items)
        return val

    async def partitions(self, size: int = 100) -> AsyncIterator[list[Any]]:
        while self._idx < len(self._items):
            batch = self._items[self._idx : self._idx + size]
            self._idx += len(batch)
            yield batch
            await asyncio.sleep(0)


class AsyncAttrs:
    """Compatibility mixin mirroring SQLAlchemy's AsyncAttrs for DeclarativeBase."""


class AsyncConnection:
    """Async wrapper around a Rust Connection running GIL-free I/O on a dedicated worker thread."""

    def __init__(self, sync_conn: Connection, *, auto_tx: bool = False) -> None:
        self._conn = sync_conn
        self._auto_tx = auto_tx
        self._lock = asyncio.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ra-async-conn")

    @property
    def closed(self) -> bool:
        return self._conn.closed

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        async with self._lock:
            loop = asyncio.get_running_loop()
            ctx = contextvars.copy_context()
            return await loop.run_in_executor(
                self._executor, lambda: ctx.run(fn, *args, **kwargs)
            )

    async def execute(self, target: Any, params: Any = None) -> Result:
        return await self._run(self._conn.execute, target, params)

    async def executemany(self, sql: str, rows: Sequence[Any]) -> int:
        return await self._run(self._conn.executemany, sql, rows)

    async def begin(self) -> None:
        await self._run(self._conn.begin)

    async def begin_nested(self) -> str:
        return await self._run(self._conn.begin_nested)

    async def commit(self) -> None:
        await self._run(self._conn.commit)

    async def rollback(self) -> None:
        await self._run(self._conn.rollback)

    async def run_sync(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await self._run(fn, self._conn, *args, **kwargs)

    async def close(self) -> None:
        try:
            await self._run(self._conn.close)
        finally:
            self._executor.shutdown(wait=True)

    async def __aenter__(self) -> AsyncConnection:
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        try:
            if self._auto_tx and self._conn.in_transaction:
                if exc_type is not None:
                    await self.rollback()
                else:
                    await self.commit()
            elif self._conn.in_transaction and exc_type is not None:
                await self.rollback()
        finally:
            await self.close()
        return False


class _AsyncConnectContext:
    def __init__(self, engine: AsyncEngine, *, begin_tx: bool) -> None:
        self._engine = engine
        self._begin_tx = begin_tx
        self._conn: AsyncConnection | None = None

    async def _open(self) -> AsyncConnection:
        sync_fn = self._engine.sync_engine.begin if self._begin_tx else self._engine.sync_engine.connect
        sync_conn = await asyncio.to_thread(sync_fn)
        return AsyncConnection(sync_conn, auto_tx=self._begin_tx)

    def __await__(self) -> Generator[Any, None, AsyncConnection]:
        return self._open().__await__()

    async def __aenter__(self) -> AsyncConnection:
        self._conn = await self._open()
        return self._conn

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if self._conn is not None:
            return await self._conn.__aexit__(exc_type, exc_val, exc_tb)
        return False


class AsyncEngine:
    """Async SQLAlchemy-compatible engine backed by Rust Engine."""

    def __init__(self, sync_engine: Engine) -> None:
        self.sync_engine = sync_engine

    @property
    def url(self) -> str:
        return self.sync_engine.url

    @property
    def dialect_name(self) -> str:
        return self.sync_engine.dialect_name

    @property
    def echo(self) -> bool:
        return self.sync_engine.echo

    def connect(self) -> _AsyncConnectContext:
        return _AsyncConnectContext(self, begin_tx=False)

    def begin(self) -> _AsyncConnectContext:
        return _AsyncConnectContext(self, begin_tx=True)

    async def execute(self, target: Any, params: Any = None) -> Result:
        return await asyncio.to_thread(self.sync_engine.execute, target, params)

    async def dispose(self) -> None:
        await asyncio.to_thread(self.sync_engine.dispose)

    def __repr__(self) -> str:
        return f"AsyncEngine({self.sync_engine.url})"


def create_async_engine(
    url: str,
    *,
    echo: bool = False,
    pool_size: int = 5,
    max_overflow: int = 10,
    foreign_keys: bool = True,
    wal_mode: bool = True,
) -> AsyncEngine:
    sync_engine = create_engine(
        url,
        echo=echo,
        pool_size=pool_size,
        max_overflow=max_overflow,
        foreign_keys=foreign_keys,
        wal_mode=wal_mode,
    )
    return AsyncEngine(sync_engine)


class AsyncSession:
    """SQLAlchemy 2.0 compatible AsyncSession backed by Rust Session & hydration."""

    def __init__(
        self,
        bind: AsyncEngine | Engine | AsyncDatabase | Database,
        *,
        expire_on_commit: bool = False,
    ) -> None:
        self.expire_on_commit = expire_on_commit
        if isinstance(bind, AsyncEngine):
            sync_bind: Engine | Database = bind.sync_engine
        elif isinstance(bind, AsyncDatabase):
            sync_bind = bind._db
        else:
            sync_bind = bind

        self._session = Session(sync_bind, expire_on_commit=expire_on_commit)
        self._lock = asyncio.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ra-async-sess")

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        async with self._lock:
            loop = asyncio.get_running_loop()
            ctx = contextvars.copy_context()
            return await loop.run_in_executor(
                self._executor, lambda: ctx.run(fn, *args, **kwargs)
            )

    def add(self, instance: Model) -> None:
        self._session.add(instance)

    def add_all(self, instances: Sequence[Model]) -> None:
        self._session.add_all(instances)

    async def delete(self, instance: Model) -> None:
        self._session.delete(instance)

    async def get(self, model_cls: type[M], pk: Any, *, include: Any = None) -> M | None:
        if include is not None:
            where_pred = model_pk_where(model_cls, pk)
            if where_pred is None:
                raise ArgumentError(f"Model '{model_cls.__name__}' does not define a primary_key")
            stmt = select(model_cls).where(where_pred).include(include)
            return (await self.scalars(stmt)).first()
        return await self._run(self._session.get, model_cls, pk)

    async def run_sync(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        def _invoke() -> T:
            conn = self._session._ensure_tx_conn()
            return fn(conn, *args, **kwargs)

        return await self._run(_invoke)

    async def execute(
        self, stmt: Any, params: Any = None
    ) -> _SessionModelResult | Result:
        return await self._run(self._session.execute, stmt, params)

    async def stream(self, stmt: Any, params: Any = None) -> AsyncResultStream:
        res = await self.execute(stmt, params)
        return AsyncResultStream(res.all())

    async def scalars(self, stmt: Any) -> ModelScalarResult | Any:
        return await self._run(self._session.scalars, stmt)

    async def stream_scalars(self, stmt: Any) -> AsyncResultStream:
        res = await self.scalars(stmt)
        return AsyncResultStream(res.all())

    async def scalar(self, stmt: Any, params: Any = None) -> Any:
        return await self._run(self._session.scalar, stmt, params)

    async def flush(self) -> None:
        await self._run(self._session.flush)

    async def commit(self) -> None:
        await self._run(self._session.commit)

    async def rollback(self) -> None:
        await self._run(self._session.rollback)

    async def refresh(self, instance: Model) -> None:
        await self._run(self._session.refresh, instance)

    def expire_all(self) -> None:
        self._session.expire_all()

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[AsyncSession]:
        await self._run(self._session._ensure_tx_conn)
        try:
            yield self
        except BaseException:
            await self.rollback()
            raise
        else:
            await self.commit()

    @contextlib.asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[AsyncSession]:
        conn = await self._run(self._session._ensure_tx_conn)
        sp = await self._run(conn.begin_nested)
        try:
            yield self
        except BaseException:
            await self._run(conn.rollback_savepoint, sp)
            raise
        else:
            await self._run(conn.release_savepoint, sp)

    async def close(self) -> None:
        try:
            await self._run(self._session.close)
        finally:
            self._executor.shutdown(wait=True)

    async def __aenter__(self) -> AsyncSession:
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        try:
            if exc_type is not None:
                await self.rollback()
        finally:
            await self.close()
        return False


class async_sessionmaker:
    """SQLAlchemy-compatible AsyncSession factory."""

    def __init__(
        self,
        bind: AsyncEngine | Engine | None = None,
        *,
        class_: type[AsyncSession] = AsyncSession,
        expire_on_commit: bool = False,
        **kw: Any,
    ) -> None:
        self.bind = bind
        self.class_ = class_
        self.expire_on_commit = expire_on_commit
        self.kw = kw

    def configure(self, *, bind: AsyncEngine | Engine | None = None, **kw: Any) -> None:
        if bind is not None:
            self.bind = bind
        self.kw.update(kw)

    def __call__(self, **local_kw: Any) -> AsyncSession:
        bind = local_kw.pop("bind", self.bind)
        if bind is None:
            raise ArgumentError("async_sessionmaker has no bind configured; pass bind=engine")
        expire = local_kw.pop("expire_on_commit", self.expire_on_commit)
        return self.class_(bind, expire_on_commit=expire)


class AsyncDatabase:
    """Easy Python-DX async database interface backed by Rust Database & hydrator."""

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
        self._db = Database(
            url,
            echo=echo,
            pool_size=pool_size,
            max_overflow=max_overflow,
            foreign_keys=foreign_keys,
            wal_mode=wal_mode,
        )
        self._lock = asyncio.Lock()
        worker_count = max(4, min(pool_size, 16))
        self._executor = ThreadPoolExecutor(
            max_workers=worker_count, thread_name_prefix="ra-async-db"
        )

    @classmethod
    def memory(cls, *, echo: bool = False) -> AsyncDatabase:
        return cls("sqlite:///:memory:", echo=echo)

    @property
    def engine(self) -> Engine:
        return self._db.engine

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        loop = asyncio.get_running_loop()
        ctx = contextvars.copy_context()
        # Only serialize on the asyncio lock when operating on a shared transaction connection
        if self._db._tx_conn_var.get() is not None:
            async with self._lock:
                return await loop.run_in_executor(
                    self._executor, lambda: ctx.run(fn, *args, **kwargs)
                )
        return await loop.run_in_executor(
            self._executor, lambda: ctx.run(fn, *args, **kwargs)
        )

    async def migrate(self, *models: type[Model], drop_extra: bool = False) -> Any:
        return await self._run(self._db.migrate, *models, drop_extra=drop_extra)

    async def stream(self, target: Any, params: Any = None) -> AsyncResultStream:
        res = await self.execute(target, params)
        return AsyncResultStream(res.all())

    async def stream_scalars(self, stmt: Any) -> AsyncResultStream:
        res = await self.scalars(stmt)
        return AsyncResultStream(res.all())

    async def create_tables(self, *models: type[Model], checkfirst: bool = True) -> None:
        await self._run(self._db.create_tables, *models, checkfirst=checkfirst)

    async def drop_tables(self, *models: type[Model], checkfirst: bool = True) -> None:
        await self._run(self._db.drop_tables, *models, checkfirst=checkfirst)

    async def save(self, instance: M) -> M:
        return await self._run(self._db.save, instance)

    async def save_all(self, instances: Sequence[M]) -> list[M]:
        return await self._run(self._db.save_all, instances)

    async def get(self, model_cls: type[M], pk: Any, *, include: Any = None) -> M | None:
        return await self._run(self._db.get, model_cls, pk, include=include)

    async def find(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
        **filters: Any,
    ) -> list[M]:
        return await self._run(
            self._db.find,
            model_cls,
            include=include,
            order_by=order_by,
            limit=limit,
            offset=offset,
            **filters,
        )

    async def find_one(
        self, model_cls: type[M], *, include: Any = None, **filters: Any
    ) -> M | None:
        return await self._run(self._db.find_one, model_cls, include=include, **filters)

    async def one(self, model_cls: type[M], *, include: Any = None, **filters: Any) -> M:
        return await self._run(self._db.one, model_cls, include=include, **filters)

    async def all(
        self,
        model_cls: type[M],
        *,
        include: Any = None,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[M]:
        return await self._run(
            self._db.all,
            model_cls,
            include=include,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    async def count(self, model_cls: type[Model], **filters: Any) -> int:
        return await self._run(self._db.count, model_cls, **filters)

    async def paginate(
        self,
        stmt_or_model: Any,
        *,
        page: int = 1,
        per_page: int = 20,
        **filters: Any,
    ) -> Any:
        return await self._run(
            self._db.paginate, stmt_or_model, page=page, per_page=per_page, **filters
        )

    async def delete(self, target: Any) -> int:
        return await self._run(self._db.delete, target)

    async def execute(self, target: Any, params: Any = None) -> Result:
        return await self._run(self._db.execute, target, params)

    async def scalar(self, target: Any, params: Any = None) -> Any:
        return await self._run(self._db.scalar, target, params)

    async def scalars(self, stmt: Any) -> ModelScalarResult | Any:
        return await self._run(self._db.scalars, stmt)

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncDatabase]:
        existing = self._db._tx_conn_var.get()
        if existing is not None:
            sp = await self._run(existing.begin_nested)
            try:
                yield self
            except BaseException:
                await self._run(existing.rollback_savepoint, sp)
                raise
            else:
                await self._run(existing.release_savepoint, sp)
            return

        conn = await self._run(self._db.engine.begin)
        token = self._db._tx_conn_var.set(conn)
        try:
            yield self
        except BaseException:
            await self._run(conn.rollback)
            await self._run(conn.close)
            self._db._tx_conn_var.reset(token)
            dispatch_session_event("after_rollback", self)
            raise
        else:
            await self._run(conn.commit)
            await self._run(conn.close)
            self._db._tx_conn_var.reset(token)
            dispatch_session_event("after_commit", self)

    async def close(self) -> None:
        try:
            await self._run(self._db.close)
        finally:
            self._executor.shutdown(wait=True)

    async def __aenter__(self) -> AsyncDatabase:
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        await self.close()
        return False


def _keep_coroutine_import(_: Coroutine[Any, Any, Any]) -> None:  # pragma: no cover
    pass


__all__ = [
    "AsyncAttrs",
    "AsyncConnection",
    "AsyncDatabase",
    "AsyncEngine",
    "AsyncResultStream",
    "AsyncSession",
    "async_sessionmaker",
    "create_async_engine",
]
