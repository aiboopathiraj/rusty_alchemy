from __future__ import annotations

import datetime
import hashlib
import importlib
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rusty_alchemy._core import Column, Connection, Engine, Index, MetaData, Table
from rusty_alchemy.db import Database
from rusty_alchemy.exc import ArgumentError, OperationalError
from rusty_alchemy.inspection import Inspector
from rusty_alchemy.model import Model

MIGRATIONS_TABLE = "_rusty_alchemy_migrations"


def _quote(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _resolve_conn_ctx(bind: Engine | Connection | Database) -> tuple[Connection, bool]:
    """Return (Connection, should_close_after)."""
    if isinstance(bind, Connection):
        return bind, False
    if isinstance(bind, Database):
        active = bind._tx_conn_var.get()
        if active is not None:
            return active, False
        return bind.engine.connect(), True
    if isinstance(bind, Engine):
        return bind.connect(), True
    raise ArgumentError(f"Expected Engine, Connection, or Database, got {bind!r}")


def _to_type_expr(sql_type: str) -> str:
    up = sql_type.upper()
    if up.startswith("VARCHAR(") and up.endswith(")"):
        inner = up[8:-1]
        return f"String({inner})"
    mapping = {
        "INTEGER": "Integer",
        "SMALLINT": "SmallInteger",
        "BIGINT": "BigInteger",
        "TEXT": "Text",
        "FLOAT": "Float",
        "NUMERIC": "Numeric",
        "BOOLEAN": "Boolean",
        "BLOB": "Blob",
        "VARCHAR": "String",
    }
    return mapping.get(up, f'SqlType("{sql_type}")')


def _format_column_code(col: Column) -> str:
    parts = [repr(col.name), _to_type_expr(col.sql_type)]
    if col.primary_key:
        parts.append("primary_key=True")
        if not col.autoincrement:
            parts.append("autoincrement=False")
    if col.nullable and not col.primary_key:
        parts.append("nullable=True")
    elif not col.nullable and not col.primary_key:
        parts.append("nullable=False")
    if col.unique:
        parts.append("unique=True")
    if col.index and not col.unique and not col.primary_key:
        parts.append("index=True")
    if col.server_default is not None:
        parts.append(f"server_default={col.server_default!r}")
    elif col.default is not None:
        parts.append(f"default={col.default!r}")
    if col.foreign_key is not None:
        fk_parts = [repr(col.foreign_key.target)]
        if col.foreign_key.ondelete:
            fk_parts.append(f"ondelete={col.foreign_key.ondelete!r}")
        if col.foreign_key.onupdate:
            fk_parts.append(f"onupdate={col.foreign_key.onupdate!r}")
        parts.append(f"foreign_key=ForeignKey({', '.join(fk_parts)})")
    return f"Column({', '.join(parts)})"


class Op:
    """Alembic-compatible schema migration operations executor."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    def execute(self, sql: str, params: Any = None) -> Any:
        return self.conn.execute(sql, params)

    def create_table(self, name_or_table: str | Table, *columns: Column | Index, checkfirst: bool = True) -> None:
        if isinstance(name_or_table, Table):
            table = name_or_table
        else:
            table = Table(name_or_table, None, *columns)
        for stmt in table.create_sql(checkfirst=checkfirst):
            self.conn.execute(stmt)

    def drop_table(self, table_name: str, *, checkfirst: bool = True) -> None:
        if_ex = "IF EXISTS " if checkfirst else ""
        self.conn.execute(f"DROP TABLE {if_ex}{_quote(table_name)}")

    def add_column(self, table_name: str, column: Column) -> None:
        clause = column.ddl_clause(False, False)
        self.conn.execute(f"ALTER TABLE {_quote(table_name)} ADD COLUMN {clause}")
        if column.index and not column.unique:
            self.create_index(f"ix_{table_name}_{column.name}", table_name, [column.name])

    def drop_column(self, table_name: str, column_name: str) -> None:
        insp = Inspector(self.conn)
        for idx in insp.get_indexes(table_name):
            if idx["column_names"] == [column_name] and not str(idx["name"]).startswith("sqlite_"):
                self.drop_index(idx["name"], table_name=table_name)
        self.conn.execute(f"ALTER TABLE {_quote(table_name)} DROP COLUMN {_quote(column_name)}")

    def rename_column(self, table_name: str, old_name: str, new_name: str) -> None:
        self.conn.execute(
            f"ALTER TABLE {_quote(table_name)} RENAME COLUMN {_quote(old_name)} TO {_quote(new_name)}"
        )

    def create_index(
        self,
        index_name: str,
        table_name: str,
        columns: list[str],
        *,
        unique: bool = False,
        if_not_exists: bool = True,
    ) -> None:
        uniq = "UNIQUE " if unique else ""
        if_ne = "IF NOT EXISTS " if if_not_exists else ""
        cols_sql = ", ".join(_quote(c) for c in columns)
        self.conn.execute(
            f"CREATE {uniq}INDEX {if_ne}{_quote(index_name)} ON {_quote(table_name)} ({cols_sql})"
        )

    def drop_index(
        self,
        index_name: str,
        table_name: str | None = None,
        *,
        if_exists: bool = True,
    ) -> None:
        del table_name
        if_ex = "IF EXISTS " if if_exists else ""
        self.conn.execute(f"DROP INDEX {if_ex}{_quote(index_name)}")

    def alter_column(
        self,
        table_name: str,
        column_name: str,
        *,
        type_: Any = None,
        nullable: bool | None = None,
        server_default: Any = ...,
        new_column_name: str | None = None,
    ) -> None:
        """Alter column type, nullability, default, or name using SQLite safe table rebuild."""
        if (
            new_column_name is not None
            and type_ is None
            and nullable is None
            and server_default is ...
        ):
            self.rename_column(table_name, column_name, new_column_name)
            return

        insp = Inspector(self.conn)
        existing_cols = insp.get_columns(table_name)
        existing_fks = insp.get_foreign_keys(table_name)
        existing_idxs = insp.get_indexes(table_name)
        fk_by_col = {fk["constrained_columns"][0]: fk for fk in existing_fks if fk["constrained_columns"]}

        new_defs: list[str] = []
        old_select_cols: list[str] = []
        new_insert_cols: list[str] = []
        pk_cols = [c["name"] for c in existing_cols if c["primary_key"] > 0]
        target_col_found = False

        for col in existing_cols:
            cname = col["name"]
            col_type = col["type"] or "TEXT"
            col_nullable = bool(col["nullable"])
            col_default = col["default"]
            out_name = cname

            if cname == column_name:
                target_col_found = True
                if new_column_name is not None:
                    out_name = new_column_name
                if type_ is not None:
                    rust_t = getattr(type_, "_rust_type", None)
                    col_type = rust_t.name.upper() if rust_t is not None else str(type_)
                    if col_type == "STRING":
                        length = getattr(type_, "length", None)
                        col_type = f"VARCHAR({length})" if length else "TEXT"
                    elif col_type == "UUID":
                        col_type = "TEXT"
                if nullable is not None:
                    col_nullable = nullable
                if server_default is not ...:
                    col_default = None if server_default is None else str(server_default)

            old_select_cols.append(_quote(cname))
            new_insert_cols.append(_quote(out_name))

            parts = [_quote(out_name), col_type]
            if len(pk_cols) == 1 and cname == pk_cols[0]:
                parts.append("PRIMARY KEY")
            elif not col_nullable:
                parts.append("NOT NULL")
            if col_default is not None:
                parts.append(f"DEFAULT {col_default}")
            fk = fk_by_col.get(cname)
            if fk is not None:
                ref_tbl = fk["referred_table"]
                ref_col = fk["referred_columns"][0]
                parts.append(f"REFERENCES {_quote(ref_tbl)} ({_quote(ref_col)})")
            new_defs.append(" ".join(parts))

        if not target_col_found:
            raise ArgumentError(f"Column '{column_name}' not found on table '{table_name}'")

        if len(pk_cols) > 1:
            pk_list = ", ".join(
                _quote(new_column_name if c == column_name and new_column_name else c)
                for c in pk_cols
            )
            new_defs.append(f"PRIMARY KEY ({pk_list})")

        tmp_name = f"__ra_tmp_{table_name}"
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            self.conn.execute(f"CREATE TABLE {_quote(tmp_name)} ({', '.join(new_defs)})")
            self.conn.execute(
                f"INSERT INTO {_quote(tmp_name)} ({', '.join(new_insert_cols)}) "
                f"SELECT {', '.join(old_select_cols)} FROM {_quote(table_name)}"
            )
            self.conn.execute(f"DROP TABLE {_quote(table_name)}")
            self.conn.execute(f"ALTER TABLE {_quote(tmp_name)} RENAME TO {_quote(table_name)}")
            for idx in existing_idxs:
                idx_name = str(idx["name"])
                if idx_name.startswith("sqlite_autoindex_"):
                    continue
                mapped_cols = [
                    new_column_name if c == column_name and new_column_name else c
                    for c in idx["column_names"]
                ]
                self.create_index(idx_name, table_name, mapped_cols, unique=bool(idx["unique"]))
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")


@dataclass
class SchemaDiff:
    """Structured diff between target MetaData and current live database schema."""

    create_tables: list[Table] = field(default_factory=list)
    drop_tables: list[str] = field(default_factory=list)
    add_columns: list[tuple[str, Column]] = field(default_factory=list)
    drop_columns: list[tuple[str, str]] = field(default_factory=list)
    create_indexes: list[tuple[str, str, list[str], bool]] = field(default_factory=list)
    drop_indexes: list[tuple[str, str]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.create_tables
            or self.drop_tables
            or self.add_columns
            or self.drop_columns
            or self.create_indexes
            or self.drop_indexes
        )

    def render_up_down(self) -> tuple[list[str], list[str]]:
        up: list[str] = []
        down: list[str] = []

        for tbl in self.create_tables:
            cols_code = ", ".join(_format_column_code(c) for c in tbl.columns)
            up.append(f"op.create_table({tbl.name!r}, {cols_code})")
            down.insert(0, f"op.drop_table({tbl.name!r})")

        for tbl_name, col in self.add_columns:
            up.append(f"op.add_column({tbl_name!r}, {_format_column_code(col)})")
            down.insert(0, f"op.drop_column({tbl_name!r}, {col.name!r})")

        for tbl_name, idx_name, cols, unique in self.create_indexes:
            up.append(
                f"op.create_index({idx_name!r}, {tbl_name!r}, {cols!r}, unique={unique!r})"
            )
            down.insert(0, f"op.drop_index({idx_name!r}, table_name={tbl_name!r})")

        for tbl_name, col_name in self.drop_columns:
            up.append(f"op.drop_column({tbl_name!r}, {col_name!r})")

        for tbl_name, idx_name in self.drop_indexes:
            up.append(f"op.drop_index({idx_name!r}, table_name={tbl_name!r})")

        for tbl_name in self.drop_tables:
            up.append(f"op.drop_table({tbl_name!r})")

        return up, down


def _topo_order_tables(tables: dict[str, Table]) -> list[Table]:
    remaining = list(tables.values())
    ordered: list[Table] = []
    seen: set[str] = set()
    while remaining:
        progressed = False
        next_rem: list[Table] = []
        for tbl in remaining:
            deps = set()
            for col in tbl.columns:
                if col.foreign_key is not None and "." in col.foreign_key.target:
                    deps.add(col.foreign_key.target.split(".", 1)[0])
            deps.discard(tbl.name)
            if deps.issubset(seen):
                ordered.append(tbl)
                seen.add(tbl.name)
                progressed = True
            else:
                next_rem.append(tbl)
        if not progressed:
            ordered.extend(next_rem)
            break
        remaining = next_rem
    return ordered


def _extract_target_tables(
    metadata: MetaData | tuple[type[Model], ...] | list[type[Model]] | None,
) -> dict[str, Table]:
    if metadata is None:
        return dict(Model.metadata.tables)
    if isinstance(metadata, (tuple, list)):
        return {m.__tablename__: m.__table__ for m in metadata}
    return dict(metadata.tables)


def diff_schema(
    bind: Engine | Connection | Database,
    metadata: MetaData | tuple[type[Model], ...] | list[type[Model]] | None = None,
    *,
    include_drops: bool = True,
) -> SchemaDiff:
    """Compare live database tables/columns/indexes against MetaData."""
    target_tables = _extract_target_tables(metadata)
    ordered_targets = _topo_order_tables(target_tables)

    conn, should_close = _resolve_conn_ctx(bind)
    try:
        insp = Inspector(conn)
        live_table_names = [t for t in insp.get_table_names() if t != MIGRATIONS_TABLE]
        live_set = set(live_table_names)
        diff = SchemaDiff()

        for tbl in ordered_targets:
            if tbl.name not in live_set:
                diff.create_tables.append(tbl)
                continue

            live_cols = {c["name"]: c for c in insp.get_columns(tbl.name)}
            target_col_names = {c.name for c in tbl.columns}
            for col in tbl.columns:
                if col.name not in live_cols:
                    diff.add_columns.append((tbl.name, col))

            if include_drops:
                for lc_name in live_cols:
                    if lc_name not in target_col_names:
                        diff.drop_columns.append((tbl.name, lc_name))

            live_indexes = {
                idx["name"]: idx
                for idx in insp.get_indexes(tbl.name)
                if not str(idx["name"]).startswith("sqlite_autoindex_")
            }
            desired_indexes: dict[str, tuple[list[str], bool]] = {}
            added_col_names = {c.name for t, c in diff.add_columns if t == tbl.name}
            for col in tbl.columns:
                if col.index and not col.unique and not col.primary_key:
                    idx_name = f"ix_{tbl.name}_{col.name}"
                    if col.name not in added_col_names:
                        desired_indexes[idx_name] = ([col.name], False)

            for idx_name, (idx_cols, unique) in desired_indexes.items():
                if idx_name not in live_indexes:
                    diff.create_indexes.append((tbl.name, idx_name, idx_cols, unique))

            if include_drops:
                for l_idx_name in live_indexes:
                    if l_idx_name not in desired_indexes:
                        diff.drop_indexes.append((tbl.name, l_idx_name))

        if include_drops:
            for live_name in sorted(live_set):
                if live_name not in target_tables:
                    diff.drop_tables.append(live_name)
        return diff
    finally:
        if should_close:
            conn.close()


def migrate_schema(
    bind: Engine | Connection | Database,
    metadata: MetaData | tuple[type[Model], ...] | list[type[Model]] | None = None,
    *,
    drop_extra: bool = False,
) -> SchemaDiff:
    """Apply live schema diff directly inside a transaction (instant schema sync)."""
    diff = diff_schema(bind, metadata, include_drops=drop_extra)
    if diff.is_empty:
        return diff

    conn, should_close = _resolve_conn_ctx(bind)
    own_tx = not conn.in_transaction
    try:
        if own_tx:
            conn.begin()
        op = Op(conn)
        for tbl in diff.create_tables:
            op.create_table(tbl)
        for tbl_name, col in diff.add_columns:
            op.add_column(tbl_name, col)
        for tbl_name, idx_name, cols, unique in diff.create_indexes:
            op.create_index(idx_name, tbl_name, cols, unique=unique)
        if drop_extra:
            for tbl_name, idx_name in diff.drop_indexes:
                op.drop_index(idx_name, table_name=tbl_name)
            for tbl_name, col_name in diff.drop_columns:
                op.drop_column(tbl_name, col_name)
            for tbl_name in diff.drop_tables:
                op.drop_table(tbl_name)
        if own_tx:
            conn.commit()
        return diff
    except BaseException:
        if own_tx and conn.in_transaction:
            conn.rollback()
        raise
    finally:
        if should_close:
            conn.close()


@dataclass
class MigrationFile:
    revision: str
    down_revision: str | None
    name: str
    path: Path
    checksum: str
    upgrade: Any
    downgrade: Any


class Migrator:
    """File-based versioned migration runner with autogenerate diffing and rollbacks."""

    def __init__(
        self,
        bind: Engine | Connection | Database,
        migrations_dir: str | Path = "migrations",
    ) -> None:
        self.bind = bind
        self.migrations_dir = Path(migrations_dir)

    def init(self) -> Path:
        self.migrations_dir.mkdir(parents=True, exist_ok=True)
        return self.migrations_dir

    def _ensure_history_table(self, conn: Connection) -> None:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_quote(MIGRATIONS_TABLE)} (
                revision TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )

    def _load_files(self) -> list[MigrationFile]:
        if not self.migrations_dir.exists():
            return []
        files = sorted(
            p
            for p in self.migrations_dir.glob("*.py")
            if p.name != "__init__.py" and not p.name.startswith("_")
        )
        loaded: list[MigrationFile] = []
        for idx, path in enumerate(files):
            source = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            mod_name = f"_ra_mig_{idx}_{checksum}_{path.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, path)
            if spec is None or spec.loader is None:
                raise OperationalError(f"Could not load migration file: {path}")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            revision = str(getattr(mod, "revision", path.stem.split("_", 1)[0]))
            down_revision = getattr(mod, "down_revision", None)
            name = str(getattr(mod, "message", path.stem))
            up_fn = getattr(mod, "upgrade", None)
            down_fn = getattr(mod, "downgrade", None)
            if not callable(up_fn) or not callable(down_fn):
                raise OperationalError(
                    f"Migration '{path.name}' must define callable upgrade(op) and downgrade(op)"
                )
            loaded.append(
                MigrationFile(
                    revision=revision,
                    down_revision=str(down_revision) if down_revision else None,
                    name=name,
                    path=path,
                    checksum=checksum,
                    upgrade=up_fn,
                    downgrade=down_fn,
                )
            )
        return loaded

    def _applied_rows(self, conn: Connection) -> list[dict[str, Any]]:
        self._ensure_history_table(conn)
        return (
            conn.execute(
                f"SELECT revision, name, checksum, applied_at FROM {_quote(MIGRATIONS_TABLE)} ORDER BY revision ASC"
            )
            .mappings()
            .all()
        )

    def current(self) -> str | None:
        conn, should_close = _resolve_conn_ctx(self.bind)
        try:
            rows = self._applied_rows(conn)
            return str(rows[-1]["revision"]) if rows else None
        finally:
            if should_close:
                conn.close()

    def history(self) -> list[dict[str, Any]]:
        conn, should_close = _resolve_conn_ctx(self.bind)
        try:
            return self._applied_rows(conn)
        finally:
            if should_close:
                conn.close()

    def pending(self) -> list[MigrationFile]:
        files = self._load_files()
        applied = {r["revision"] for r in self.history()}
        return [m for m in files if m.revision not in applied]

    def makemigrations(
        self,
        message: str,
        *,
        metadata: MetaData | None = None,
        autogenerate: bool = True,
        include_drops: bool = True,
    ) -> Path:
        self.init()
        existing = self._load_files()
        next_num = len(existing) + 1
        revision = f"{next_num:04d}"
        down_rev = existing[-1].revision if existing else None

        slug = re.sub(r"[^a-z0-9]+", "_", message.lower()).strip("_") or "migration"
        file_path = self.migrations_dir / f"{revision}_{slug}.py"

        up_lines: list[str] = []
        down_lines: list[str] = []
        if autogenerate:
            diff = diff_schema(self.bind, metadata, include_drops=include_drops)
            up_lines, down_lines = diff.render_up_down()

        up_body = "\n    ".join(up_lines) if up_lines else "pass"
        down_body = "\n    ".join(down_lines) if down_lines else "pass"

        content = (
            '"""' + message.replace('"', "'") + '"""\n\n'
            "from rusty_alchemy import BigInteger, Blob, Boolean, Column, Float, ForeignKey, Integer, Numeric, SmallInteger, String, Text\n"
            "from rusty_alchemy._core import SqlType\n\n"
            f"revision = {revision!r}\n"
            f"down_revision = {down_rev!r}\n"
            f"message = {message!r}\n\n\n"
            "def upgrade(op) -> None:\n"
            f"    {up_body}\n\n\n"
            "def downgrade(op) -> None:\n"
            f"    {down_body}\n"
        )
        file_path.write_text(content, encoding="utf-8")
        return file_path

    revision = makemigrations

    def upgrade(self, target: str = "head") -> list[str]:
        files = self._load_files()
        conn, should_close = _resolve_conn_ctx(self.bind)
        applied_now: list[str] = []
        try:
            applied_set = {r["revision"] for r in self._applied_rows(conn)}
            for mig in files:
                if mig.revision in applied_set:
                    continue
                own_tx = not conn.in_transaction
                try:
                    if own_tx:
                        conn.begin()
                    mig.upgrade(Op(conn))
                    conn.execute(
                        f"INSERT INTO {_quote(MIGRATIONS_TABLE)} (revision, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                        (
                            mig.revision,
                            mig.name,
                            mig.checksum,
                            datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        ),
                    )
                    if own_tx:
                        conn.commit()
                except BaseException:
                    if own_tx and conn.in_transaction:
                        conn.rollback()
                    raise
                applied_now.append(mig.revision)
                if target != "head" and mig.revision == target:
                    break
            return applied_now
        finally:
            if should_close:
                conn.close()

    def downgrade(self, target: str = "-1") -> list[str]:
        files_by_rev = {m.revision: m for m in self._load_files()}
        conn, should_close = _resolve_conn_ctx(self.bind)
        reverted: list[str] = []
        try:
            applied_rows = self._applied_rows(conn)
            applied_revs = [str(r["revision"]) for r in applied_rows]
            if not applied_revs:
                return []

            if target == "-1":
                to_revert = [applied_revs[-1]]
            elif target == "base":
                to_revert = list(reversed(applied_revs))
            else:
                if target not in applied_revs:
                    raise ArgumentError(f"Revision '{target}' is not currently applied")
                idx = applied_revs.index(target)
                to_revert = list(reversed(applied_revs[idx + 1 :]))

            for rev in to_revert:
                mig = files_by_rev.get(rev)
                if mig is None:
                    raise OperationalError(
                        f"Migration file for applied revision '{rev}' is missing in {self.migrations_dir}"
                    )
                own_tx = not conn.in_transaction
                try:
                    if own_tx:
                        conn.begin()
                    mig.downgrade(Op(conn))
                    conn.execute(
                        f"DELETE FROM {_quote(MIGRATIONS_TABLE)} WHERE revision = ?",
                        (rev,),
                    )
                    if own_tx:
                        conn.commit()
                except BaseException:
                    if own_tx and conn.in_transaction:
                        conn.rollback()
                    raise
                reverted.append(rev)
            return reverted
        finally:
            if should_close:
                conn.close()


def _main() -> int:
    from rusty_alchemy.cli import main

    return main(["migrate", *importlib.import_module("sys").argv[1:]])


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())

__all__ = [
    "MigrationFile",
    "Migrator",
    "Op",
    "SchemaDiff",
    "diff_schema",
    "migrate_schema",
]
