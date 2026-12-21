from __future__ import annotations

from rusty_alchemy._core import Insert, insert
from rusty_alchemy.types import JSON, UUID, Uuid


class JSONB(JSON):
    """PostgreSQL JSONB type (maps to JSONB in PostgreSQL DDL, JSON/TEXT in SQLite)."""


__all__ = ["JSONB", "UUID", "Insert", "Uuid", "insert"]
