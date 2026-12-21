# Multi-Dialect SQL & Database Drivers

`rusty_alchemy` compiles queries and DDL in Rust across **SQLite**, **PostgreSQL**, and **MySQL** using dialect-isolated compile cache keys.

## Compiling SQL & DDL Per Dialect

```python
from rusty_alchemy import Column, Integer, MetaData, String, Table, select
from rusty_alchemy.dialects import mysql, postgresql

md = MetaData()
users = Table(
    "users",
    md,
    Column("id", Integer, primary_key=True),
    Column("name", String(50), nullable=False),
    Column("meta", postgresql.JSONB, nullable=True),
)

# Dialect-specific DDL
pg_ddl = users.create_sql(dialect="postgresql")   # SERIAL, VARCHAR(50), JSONB, BOOLEAN
my_ddl = users.create_sql(dialect="mysql")        # INT AUTO_INCREMENT, `users`, JSON

# Dialect-specific SQL placeholders, functions, and upserts
stmt = select(users.c.id).where(users.c.name.ilike("%ali%")).offset(5)
pg_sql, pg_params = stmt.compile(dialect="postgresql")  # uses $1, $2 and ILIKE
my_sql, my_params = stmt.compile(dialect="mysql")       # uses `users`, LOWER(...) LIKE LOWER(...)

pg_ins = postgresql.insert(users)
pg_upsert = pg_ins.values(id=1, name="Alice").on_conflict_do_update(
    index_elements=[users.c.id],
    set_={"name": pg_ins.excluded.name},
)

my_ins = mysql.insert(users)
my_upsert = my_ins.values(id=1, name="Alice").on_duplicate_key_update(
    name=my_ins.excluded.name
)
```

## External DBAPI2 Execution (`postgresql://`, `mysql://`)

- `sqlite://...`: handled natively in Rust via bundled `rusqlite` (`PRAGMA foreign_keys = ON`, WAL mode, `r2d2` pool).
- `postgresql://` / `postgresql+psycopg://` / `postgresql+psycopg2://`: compiles PostgreSQL SQL/DDL in Rust and executes via installed `psycopg` / `psycopg2` DBAPI2 drivers (wrapped cleanly into `Database`, `Session`, `Result`, and `migrate`).
- `mysql://` / `mysql+pymysql://`: compiles MySQL SQL/DDL in Rust and executes via installed `pymysql` / `mysqlclient` drivers.
- Custom DBAPI2 driver factories can be registered via `rusty_alchemy.dialects.dbapi.register_driver(scheme_or_dialect, factory)`.
