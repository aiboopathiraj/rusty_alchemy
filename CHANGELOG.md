# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased

### Added
- Rust + PyO3 core engine with bundled SQLite (`rusqlite`), connection pooling, GIL-released execution, transactions, and savepoints.
- SQLAlchemy-style Core expression AST (`MetaData`, `Table`, `Column`, `ForeignKey`, `Index`, `select`, `insert`, `update`, `delete`, `func`, `and_`, `or_`, `not_`) with dialect compiler and structural SQL template cache.
- Python-first ORM (`Database`, `Model`, `Field`, `relationship`, `.include(...)`) with auto-generated `__init__`, `__repr__`, `to_dict()`, `from_dict()`, no `DetachedInstanceError`, and direct Rust-to-Python model hydration.
- SQLAlchemy 2.0 compatibility aliases (`create_engine`, `DeclarativeBase`, `Mapped`, `mapped_column`, `Session`).
- `.pyi` type stubs, `py.typed`, MkDocs documentation in `docs/`, test suites, and SQLAlchemy 2.0 benchmark script.
