# Queries & Expressions

`rusty_alchemy` supports both one-liner `Database` methods and full SQLAlchemy-style expressions compiled in Rust.

## Everyday `Database` Helpers

```python
user = db.get(User, 1)
users = db.find(User, active=True, order_by=User.id.desc(), limit=20)
one = db.one(User, email="alice@example.com")
total = db.count(User, active=True)
```

## Fluent SQL Expressions

```python
from rusty_alchemy import and_, or_, not_, func, select, update, delete

stmt = (
    select(User)
    .where(
        and_(
            User.active == True,
            or_(User.name.startswith("Al"), User.email.contains("example")),
        )
    )
    .order_by(User.id.asc())
    .limit(50)
    .offset(0)
)
users = db.scalars(stmt).all()
```

### Supported Operators & Functions
- Comparisons: `==`, `!=`, `<`, `<=`, `>`, `>=`, `.between(low, high)`
- Null checks: `col == None`, `col != None`, `.is_(None)`, `.is_not(None)`
- Membership: `.in_(seq)`, `.not_in(seq)` (empty lists compile safely to `1 != 1` / `1 = 1`)
- Pattern matching: `.like()`, `.not_like()`, `.ilike()`, `.contains()`, `.startswith()`, `.endswith()` (escaped safely)
- Combinators: `&`, `|`, `~`, `and_()`, `or_()`, `not_()`
- Aggregates & SQL functions: `func.count()`, `func.sum()`, `func.avg()`, `func.min()`, `func.max()`, `func.lower()`, `func.upper()`
- Conditionals, casting, subqueries & unions: `case()`, `cast()`, `distinct()`, `between()`, `exists()`, `null()`, `true()`, `false()`, `.in_(select(...))`, `.scalar_subquery()`, `union()`, `union_all()`
- Joins: `.join(Post)` (auto-infers `ON` from `ForeignKey`!) or explicit `.join(Post, User.id == Post.user_id)`, `.outerjoin(...)`
- `RETURNING`: `insert(...).returning(...)`, `update(...).returning(...)`, `delete(...).returning(...)`

## CTEs (`WITH`)

Turn any `Select` into a Common Table Expression with `.cte(name)`:

```python
from rusty_alchemy import select

eng_cte = select(User.id, User.name).where(User.dept == "eng").cte("eng_users")
rows = db.execute(select(eng_cte.c.id, eng_cte.c.name).order_by(eng_cte.c.id)).all()
```

Use `.with_cte(cte1, cte2)` when referencing CTEs inside joins or complex pipelines.

## Window Functions (`.over()`)

```python
from rusty_alchemy import func, select

stmt = select(
    Employee.name,
    func.row_number()
    .over(partition_by=Employee.dept, order_by=Employee.salary.desc())
    .label("rank_in_dept"),
    func.sum(Employee.salary).over(partition_by=Employee.dept).label("dept_total"),
)
```

## SQLite Upserts (`ON CONFLICT`)

```python
from rusty_alchemy.dialects.sqlite import insert

stmt = insert(User).values(email="a@example.com", name="Alice")
upsert = stmt.on_conflict_do_update(
    index_elements=[User.email],
    set_={"name": stmt.excluded.name},
)
db.execute(upsert)
```

Use `.on_conflict_do_nothing(index_elements=[...])` to ignore duplicates, and `where_=...` on `.on_conflict_do_update(...)` for conditional updates.

## Self-Joins & Aliases (`aliased()`)

```python
from rusty_alchemy import aliased, select

mgr = aliased(Employee, name="mgr")
rows = db.execute(
    select(Employee.name, mgr.name.label("manager"))
    .join(mgr, Employee.manager_id == mgr.id, isouter=True)
).all()
```

