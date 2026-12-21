from __future__ import annotations

import datetime
import importlib
import json
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any
from urllib.parse import unquote, urlparse

from rusty_alchemy.exc import (
    ArgumentError,
    IntegrityError,
    MultipleResultsFound,
    NoResultFound,
    OperationalError,
    ProgrammingError,
)

DriverFactory = Callable[[Any], Any]
_CUSTOM_DRIVERS: dict[str, DriverFactory] = {}


def register_driver(dialect_or_driver: str, factory: DriverFactory) -> None:
    """Register a PEP 249 DBAPI2 connection factory for a dialect or driver URL scheme."""
    _CUSTOM_DRIVERS[dialect_or_driver.lower()] = factory


def unregister_driver(dialect_or_driver: str) -> None:
    """Remove a registered custom DBAPI2 connection factory."""
    _CUSTOM_DRIVERS.pop(dialect_or_driver.lower(), None)


class ExternalRow:
    """SQLAlchemy-compatible Row backed by a tuple from a DBAPI2 cursor."""

    def __init__(self, fields: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._fields = fields
        self._values = values
        self._index = {name: i for i, name in enumerate(fields)}

    @property
    def _mapping(self) -> dict[str, Any]:
        return dict(zip(self._fields, self._values, strict=True))

    def _asdict(self) -> dict[str, Any]:
        return self._mapping

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __getitem__(self, key: int | str | slice) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        if isinstance(key, str):
            idx = self._index.get(key)
            if idx is None:
                raise KeyError(key)
            return self._values[idx]
        raise TypeError(f"Invalid row index: {key!r}")

    def __getattr__(self, name: str) -> Any:
        idx = self._index.get(name)
        if idx is None:
            raise AttributeError(name)
        return self._values[idx]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ExternalRow):
            return self._values == other._values
        if isinstance(other, tuple):
            return self._values == other
        return False

    def __repr__(self) -> str:
        return f"Row({self._values!r})"


class ExternalScalarResult:
    """Scalar view over ExternalResult first columns."""

    def __init__(self, rows: list[ExternalRow]) -> None:
        self._vals = [r[0] for r in rows]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._vals)

    def all(self) -> list[Any]:
        return list(self._vals)

    def first(self) -> Any | None:
        return self._vals[0] if self._vals else None

    def one(self) -> Any:
        if not self._vals:
            raise NoResultFound("No row was found when one was required")
        if len(self._vals) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._vals)}) were found when one was required"
            )
        return self._vals[0]

    def one_or_none(self) -> Any | None:
        if not self._vals:
            return None
        if len(self._vals) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._vals)}) were found when one or none was required"
            )
        return self._vals[0]


class ExternalMappingResult:
    """Dict-mapping view over ExternalResult rows."""

    def __init__(self, rows: list[ExternalRow]) -> None:
        self._maps = [r._mapping for r in rows]

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._maps)

    def all(self) -> list[dict[str, Any]]:
        return list(self._maps)

    def first(self) -> dict[str, Any] | None:
        return self._maps[0] if self._maps else None

    def one(self) -> dict[str, Any]:
        if not self._maps:
            raise NoResultFound("No row was found when one was required")
        if len(self._maps) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._maps)}) were found when one was required"
            )
        return self._maps[0]

    def one_or_none(self) -> dict[str, Any] | None:
        if not self._maps:
            return None
        if len(self._maps) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._maps)}) were found when one or none was required"
            )
        return self._maps[0]


def _coerce_value(
    val: Any,
    *,
    is_bool: bool,
    is_json: bool,
    is_dt: bool,
    is_date: bool,
    is_uuid: bool,
) -> Any:
    if val is None:
        return None
    if is_bool:
        return bool(val)
    if is_json and isinstance(val, str):
        return json.loads(val)
    if is_dt and isinstance(val, str):
        return datetime.datetime.fromisoformat(val)
    if is_date and isinstance(val, str):
        return datetime.date.fromisoformat(val)
    if is_uuid and isinstance(val, str):
        return uuid.UUID(val)
    return val


class ExternalResult:
    """Result object wrapping DBAPI2 cursor results with parity to Rust Result."""

    def __init__(
        self,
        keys: list[str],
        rows: list[tuple[Any, ...]],
        *,
        rowcount: int = 0,
        lastrowid: int | None = None,
    ) -> None:
        self._keys = list(keys)
        self._rows = [ExternalRow(tuple(keys), tuple(r)) for r in rows]
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def keys(self) -> list[str]:
        return list(self._keys)

    def __iter__(self) -> Iterator[ExternalRow]:
        return iter(self._rows)

    def all(self) -> list[ExternalRow]:
        return list(self._rows)

    def first(self) -> ExternalRow | None:
        return self._rows[0] if self._rows else None

    def one(self) -> ExternalRow:
        if not self._rows:
            raise NoResultFound("No row was found when one was required")
        if len(self._rows) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._rows)}) were found when one was required"
            )
        return self._rows[0]

    def one_or_none(self) -> ExternalRow | None:
        if not self._rows:
            return None
        if len(self._rows) > 1:
            raise MultipleResultsFound(
                f"Multiple rows ({len(self._rows)}) were found when one or none was required"
            )
        return self._rows[0]

    def scalar(self) -> Any | None:
        return self._rows[0][0] if self._rows else None

    def scalar_one(self) -> Any:
        return self.one()[0]

    def scalar_one_or_none(self) -> Any | None:
        row = self.one_or_none()
        return row[0] if row is not None else None

    def scalars(self) -> ExternalScalarResult:
        return ExternalScalarResult(self._rows)

    def mappings(self) -> ExternalMappingResult:
        return ExternalMappingResult(self._rows)

    def tuples(self) -> list[tuple[Any, ...]]:
        return [r._values for r in self._rows]

    def hydrate_models(
        self,
        model_cls: Any,
        bool_cols: Sequence[bool] | None = None,
        json_cols: Sequence[bool] | None = None,
        datetime_cols: Sequence[bool] | None = None,
        date_cols: Sequence[bool] | None = None,
        uuid_cols: Sequence[bool] | None = None,
        db_ref: Any = None,
    ) -> list[Any]:
        b_flags = list(bool_cols or ())
        j_flags = list(json_cols or ())
        dt_flags = list(datetime_cols or ())
        d_flags = list(date_cols or ())
        u_flags = list(uuid_cols or ())

        instances: list[Any] = []
        for row in self._rows:
            inst = model_cls.__new__(model_cls)
            d = inst.__dict__
            for i, col_name in enumerate(self._keys):
                val = _coerce_value(
                    row[i],
                    is_bool=b_flags[i] if i < len(b_flags) else False,
                    is_json=j_flags[i] if i < len(j_flags) else False,
                    is_dt=dt_flags[i] if i < len(dt_flags) else False,
                    is_date=d_flags[i] if i < len(d_flags) else False,
                    is_uuid=u_flags[i] if i < len(u_flags) else False,
                )
                d[col_name] = val
            if db_ref is not None:
                d["_ra_db"] = db_ref
            instances.append(inst)
        return instances


def _map_dbapi_error(exc: Exception) -> Exception:
    name = type(exc).__name__.lower()
    if "integrity" in name or "unique" in name or "foreignkey" in name:
        return IntegrityError(str(exc))
    if "programming" in name or "syntax" in name or "undefined" in name:
        return ProgrammingError(str(exc))
    return OperationalError(str(exc))


def _adapt_param(val: Any) -> Any:
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, (dict, list)):
        return json.dumps(val)
    return val


class ExternalConnection:
    """DBAPI2 connection adapter executing Rust-compiled multi-dialect SQL."""

    def __init__(self, raw_conn: Any, dialect_name: str, *, echo: bool = False) -> None:
        self._conn = raw_conn
        self.dialect_name = dialect_name
        self.echo = echo
        self.closed = False
        self.in_transaction = False
        self._sp_counter = 0

    def begin(self) -> None:
        if self.closed:
            raise OperationalError("Connection is closed")
        self.in_transaction = True

    def begin_nested(self) -> str:
        self._sp_counter += 1
        sp = f"ra_sp_{self._sp_counter}"
        self.execute(f"SAVEPOINT {sp}")
        return sp

    def release_savepoint(self, name: str) -> None:
        self.execute(f"RELEASE SAVEPOINT {name}")

    def rollback_savepoint(self, name: str) -> None:
        self.execute(f"ROLLBACK TO SAVEPOINT {name}")

    def commit(self) -> None:
        if self.closed:
            return
        self._conn.commit()
        self.in_transaction = False

    def rollback(self) -> None:
        if self.closed:
            return
        self._conn.rollback()
        self.in_transaction = False

    def execute(self, target: Any, params: Any = None) -> ExternalResult:
        if self.closed:
            raise OperationalError("Connection is closed")

        # Handle batch insert list of mappings: conn.execute(insert(table), rows)
        if params is not None and isinstance(params, list) and not isinstance(target, str):
            return self._execute_batch_insert(target, params)

        if isinstance(target, str):
            sql = target
            bind_params: Sequence[Any] = (
                list(params) if isinstance(params, (list, tuple)) else ([] if params is None else [params])
            )
        elif hasattr(target, "compile"):
            sql, compiled_params = target.compile(dialect=self.dialect_name)
            bind_params = [_adapt_param(p) for p in compiled_params]
        else:
            raise ArgumentError(f"Unsupported execution target: {target!r}")

        if self.echo:
            print(f"[SQL:{self.dialect_name}] {sql} | params={list(bind_params)!r}")

        cur = self._conn.cursor()
        try:
            cur.execute(sql, tuple(bind_params))
            if cur.description:
                keys = [d[0] for d in cur.description]
                rows = [tuple(r) for r in cur.fetchall()]
            else:
                keys = []
                rows = []
            rc = getattr(cur, "rowcount", 0) or 0
            lrid = getattr(cur, "lastrowid", None)
            if (
                not self.in_transaction
                and not getattr(self._conn, "autocommit", False)
                and not sql.lstrip().upper().startswith(("SELECT", "WITH", "PRAGMA"))
            ):
                # Auto-commit single standalone statement
                self._conn.commit()
            return ExternalResult(keys, rows, rowcount=rc, lastrowid=lrid)
        except Exception as exc:
            raise _map_dbapi_error(exc) from exc
        finally:
            cur.close()

    def _execute_batch_insert(self, stmt: Any, rows: list[Mapping[str, Any]]) -> ExternalResult:
        if not rows:
            return ExternalResult([], [], rowcount=0)
        # Dialect-safe sequential execution preserves RETURNING across PostgreSQL/MySQL
        all_keys: list[str] = []
        all_rows: list[tuple[Any, ...]] = []
        total_rc = 0
        was_in_tx = self.in_transaction
        self.begin()
        try:
            for row in rows:
                res = self.execute(stmt.values(dict(row)))
                if res.keys() and not all_keys:
                    all_keys = res.keys()
                all_rows.extend(res.tuples())
                total_rc += res.rowcount or (len(res.tuples()) if res.tuples() else 1)
            if not was_in_tx:
                self.commit()
        except Exception:
            if not was_in_tx:
                self.rollback()
            raise
        return ExternalResult(all_keys, all_rows, rowcount=total_rc)

    def executemany(self, sql: str, rows: Sequence[Any]) -> int:
        if self.closed:
            raise OperationalError("Connection is closed")
        cur = self._conn.cursor()
        try:
            cur.executemany(sql, [tuple(_adapt_param(x) for x in r) for r in rows])
            rc = getattr(cur, "rowcount", len(rows)) or len(rows)
            if not self.in_transaction:
                self._conn.commit()
            return int(rc)
        except Exception as exc:
            raise _map_dbapi_error(exc) from exc
        finally:
            cur.close()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._conn.close()

    def __enter__(self) -> ExternalConnection:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        try:
            if self.in_transaction:
                if exc_type is not None:
                    self.rollback()
                else:
                    self.commit()
        finally:
            self.close()
        return False


def _open_dbapi_connection(scheme: str, dialect_name: str, parsed: Any, raw_url: str) -> Any:
    scheme_low = scheme.lower()
    factory = _CUSTOM_DRIVERS.get(scheme_low) or _CUSTOM_DRIVERS.get(dialect_name)
    if factory is not None:
        return factory(raw_url)

    driver_hint = scheme.split("+", 1)[1].lower() if "+" in scheme else None
    if dialect_name == "postgresql":
        candidates = [driver_hint] if driver_hint else ["psycopg", "psycopg2"]
        for mod_name in candidates:
            try:
                mod = importlib.import_module(mod_name)
                return mod.connect(raw_url.replace(f"+{driver_hint}" if driver_hint else "", ""))
            except ImportError:
                continue
        raise OperationalError(
            "No PostgreSQL DBAPI driver found. Install 'psycopg[binary]' or 'psycopg2-binary', "
            "or call rusty_alchemy.dialects.dbapi.register_driver('postgresql', factory)."
        )

    if dialect_name == "mysql":
        candidates = [driver_hint] if driver_hint else ["pymysql", "MySQLdb"]
        for mod_name in candidates:
            try:
                mod = importlib.import_module(mod_name)
                return mod.connect(
                    host=parsed.hostname or "localhost",
                    port=parsed.port or 3306,
                    user=unquote(parsed.username or ""),
                    password=unquote(parsed.password or ""),
                    database=parsed.path.lstrip("/"),
                )
            except ImportError:
                continue
        raise OperationalError(
            "No MySQL DBAPI driver found. Install 'pymysql' or 'mysqlclient', "
            "or call rusty_alchemy.dialects.dbapi.register_driver('mysql', factory)."
        )

    raise ArgumentError(f"Unsupported dialect '{dialect_name}' in URL '{raw_url}'")


class ExternalEngine:
    """Engine adapter for PostgreSQL and MySQL using Rust compilation & DBAPI2 drivers."""

    def __init__(self, url: str, *, echo: bool = False) -> None:
        if "://" not in url:
            raise ArgumentError(f"Invalid database URL '{url}'")
        raw_scheme, rest = url.split("://", 1)
        scheme = raw_scheme.lower()
        parsed = urlparse(f"scheme://{rest}")
        base = scheme.split("+", 1)[0]
        if base in ("postgres", "postgresql"):
            self.dialect_name = "postgresql"
        elif base == "mysql":
            self.dialect_name = "mysql"
        else:
            raise ArgumentError(f"Unsupported dialect '{base}' in URL '{url}'")

        self.url = url
        self._scheme = scheme
        self._parsed = parsed
        self.echo = echo

    def connect(self) -> ExternalConnection:
        raw_conn = _open_dbapi_connection(self._scheme, self.dialect_name, self._parsed, self.url)
        return ExternalConnection(raw_conn, self.dialect_name, echo=self.echo)

    def begin(self) -> ExternalConnection:
        conn = self.connect()
        conn.begin()
        return conn

    def execute(self, target: Any, params: Any = None) -> ExternalResult:
        with self.connect() as conn:
            return conn.execute(target, params)

    def executemany(self, sql: str, rows: Sequence[Any]) -> int:
        with self.connect() as conn:
            return conn.executemany(sql, rows)

    def pool_status(self) -> tuple[int, int]:
        return (0, 0)

    def compile_cache_stats(self) -> tuple[int, int, int]:
        return (0, 0, 0)

    def clear_compile_cache(self) -> None:
        pass

    def dispose(self) -> None:
        pass

    def __repr__(self) -> str:
        return f"ExternalEngine({self.dialect_name!r})"


__all__ = [
    "ExternalConnection",
    "ExternalEngine",
    "ExternalResult",
    "ExternalRow",
    "register_driver",
    "unregister_driver",
]
