from __future__ import annotations

from urllib.parse import urlparse

from rusty_alchemy._core import Connection, Engine, create_engine


class URL:
    """Lightweight SQLAlchemy-compatible URL representation."""

    def __init__(self, drivername: str, database: str | None = None, raw: str | None = None) -> None:
        self.drivername = drivername
        self.database = database
        self._raw = raw or f"{drivername}:///{database or ':memory:'}"

    @classmethod
    def create(cls, drivername: str, database: str | None = None, **_: object) -> URL:
        return cls(drivername=drivername, database=database)

    def render_as_string(self, hide_password: bool = True) -> str:
        _ = hide_password
        return self._raw

    def __str__(self) -> str:
        return self._raw

    def __repr__(self) -> str:
        return f"URL({self._raw!r})"


def make_url(name_or_url: str | URL) -> URL:
    if isinstance(name_or_url, URL):
        return name_or_url
    parsed = urlparse(name_or_url)
    driver = parsed.scheme or "sqlite"
    db = parsed.path.lstrip("/") if parsed.path else ":memory:"
    return URL(drivername=driver, database=db, raw=name_or_url)


__all__ = ["URL", "Connection", "Engine", "create_engine", "make_url"]
