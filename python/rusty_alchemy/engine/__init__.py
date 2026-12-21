from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from rusty_alchemy._core import Connection, Engine
from rusty_alchemy._core import create_engine as _core_create_engine
from rusty_alchemy.dialects.dbapi import ExternalEngine


class URL:
    """SQLAlchemy-compatible connection URL object."""

    def __init__(
        self,
        drivername: str,
        username: str | None = None,
        password: str | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        raw: str | None = None,
    ) -> None:
        self.drivername = drivername
        self.username = username
        self.password = password
        self.host = host
        self.port = port
        self.database = database
        if raw is not None:
            self._raw = raw
        else:
            auth = ""
            if username:
                auth = f"{username}:{password}@" if password else f"{username}@"
            netloc = f"{auth}{host}" if host else ""
            if netloc and port is not None:
                netloc = f"{netloc}:{port}"
            db_part = f"/{database}" if database else ""
            self._raw = f"{drivername}://{netloc}{db_part}"

    @classmethod
    def create(
        cls,
        drivername: str,
        username: str | None = None,
        password: str | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
    ) -> URL:
        return cls(
            drivername=drivername,
            username=username,
            password=password,
            host=host,
            port=port,
            database=database,
        )

    def render_as_string(self, hide_password: bool = True) -> str:
        if hide_password and self.password:
            return self._raw.replace(f":{self.password}@", ":***@", 1)
        return self._raw

    def __str__(self) -> str:
        return self.render_as_string(hide_password=True)

    def __repr__(self) -> str:
        return f"URL({self.render_as_string(hide_password=True)!r})"


def make_url(name_or_url: str | URL) -> URL:
    if isinstance(name_or_url, URL):
        return name_or_url
    if "://" in name_or_url:
        raw_scheme, rest = name_or_url.split("://", 1)
        parsed = urlparse(f"scheme://{rest}")
        driver = raw_scheme or "sqlite"
    else:
        parsed = urlparse(name_or_url)
        driver = parsed.scheme or "sqlite"
    db = parsed.path.lstrip("/") if parsed.path else ":memory:"
    return URL(
        drivername=driver,
        username=parsed.username,
        password=parsed.password,
        host=parsed.hostname,
        port=parsed.port,
        database=db,
        raw=name_or_url,
    )


def create_engine(
    url: str,
    *,
    echo: bool = False,
    pool_size: int = 5,
    max_overflow: int = 10,
    foreign_keys: bool = True,
    wal_mode: bool = True,
) -> Engine | Any:
    """Create a Rust SQLite Engine or multi-dialect DBAPI ExternalEngine."""
    trimmed = url.strip()
    if trimmed == ":memory:":
        return _core_create_engine(
            trimmed,
            echo=echo,
            pool_size=pool_size,
            max_overflow=max_overflow,
            foreign_keys=foreign_keys,
            wal_mode=wal_mode,
        )

    scheme = trimmed.split("://", 1)[0].split("+", 1)[0].lower() if "://" in trimmed else ""
    if scheme in ("postgres", "postgresql", "mysql"):
        return ExternalEngine(trimmed, echo=echo)

    return _core_create_engine(
        trimmed,
        echo=echo,
        pool_size=pool_size,
        max_overflow=max_overflow,
        foreign_keys=foreign_keys,
        wal_mode=wal_mode,
    )


__all__ = ["URL", "Connection", "Engine", "ExternalEngine", "create_engine", "make_url"]
