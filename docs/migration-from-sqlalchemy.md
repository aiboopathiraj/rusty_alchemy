# Migrating from SQLAlchemy 2.0

You can migrate incrementally—`rusty_alchemy` includes SQLAlchemy 2.0 compatibility aliases (`DeclarativeBase`, `Mapped`, `mapped_column`, `Session`, `create_engine`, `selectinload`), or you can simplify to `Database` + `Model` + `Field`.

## Side-by-Side Comparison

| Task | SQLAlchemy 2.0 | `rusty_alchemy` (Easy Mode) | `rusty_alchemy` (Compat Mode) |
| :--- | :--- | :--- | :--- |
| Connect | `create_engine(...)` + `Session(engine)` | `db = Database("sqlite:///app.db")` | `create_engine(...)` + `Session(engine)` |
| Define model | `class User(DeclarativeBase): ...` | `class User(Model): ...` | `class User(DeclarativeBase): ...` |
| Create tables | `Base.metadata.create_all(engine)` | `db.create_tables()` | `Base.metadata.create_all(engine)` |
| Insert 1 row | `session.add(u); session.commit()` | `db.save(u)` | `session.add(u); session.commit()` |
| Query rows | `session.scalars(select(User)).all()` | `db.find(User, ...)` or `db.scalars(select(User)).all()` | `session.scalars(select(User)).all()` |
| Eager load | `.options(selectinload(User.posts))` | `.include(User.posts)` | `.options(selectinload(User.posts))` |
| Async | `create_async_engine` + `AsyncSession` | `AsyncDatabase` | `rusty_alchemy.ext.asyncio` |
| Factories | `sessionmaker` / `async_sessionmaker` | `Database` / `AsyncDatabase` | `sessionmaker` / `async_sessionmaker` |
| Introspect | `inspect(engine)` | `inspect(db)` | `inspect(engine)` |
| After close | `DetachedInstanceError` | Plain attributes stay readable | Plain attributes stay readable |
