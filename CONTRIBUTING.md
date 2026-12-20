# Contributing to `rusty_alchemy`

Thank you for your interest in contributing to `rusty_alchemy`! We welcome bug reports, documentation improvements, benchmarks, and pull requests.

## Development Setup

### Prerequisites
- **Rust** (1.80+ recommended) via [rustup](https://rustup.rs/)
- **Python** (3.10–3.13)
- **maturin** (`pip install maturin` or `uv tool install maturin`)
- **pytest** (plus optional `ruff`, `mypy`, `sqlalchemy` for benchmarks)

### Clone and Build Locally

```bash
git clone <your-fork-url>
cd rusty_alchemy

# Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dev dependencies
pip install pytest ruff mypy sqlalchemy

# Build the Rust PyO3 extension in editable mode
maturin develop
```

## Running Tests & Quality Checks

Run both the Rust unit tests and Python integration tests before submitting a PR:

```bash
# 1. Rust formatting, lints, and unit tests
cargo fmt --check
cargo clippy -- -D warnings
cargo test

# 2. Rebuild extension & run Python tests
maturin develop
pytest
```

## Benchmarks

Compare `rusty_alchemy` against SQLAlchemy 2.0:

```bash
maturin develop --release
python benches/compare_sqlalchemy.py
```

## Pull Request Checklist

- [ ] Added or updated unit/integration tests for your changes.
- [ ] Updated relevant documentation in `docs/` or `README.md`.
- [ ] Kept public Python DX clean, typed (`.pyi` stubs), and documented.
- [ ] `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings`, `cargo test`, and `pytest` all pass.

## Releasing & Publishing to PyPI

Releases are automated by [`.github/workflows/release.yml`](.github/workflows/release.yml) using PyPI Trusted Publishing (OIDC):

1. On [PyPI](https://pypi.org/), add a **Trusted Publisher** for your GitHub repository with:
   - Workflow name: `release.yml`
   - Environment name: `pypi`
2. In GitHub repository **Settings → Environments**, create an environment named `pypi`.
3. Bump the version in `Cargo.toml`, `pyproject.toml`, `python/rusty_alchemy/__init__.py`, and `CHANGELOG.md`.
4. Tag and push to trigger multi-platform wheel builds, PyPI upload, and a GitHub Release:
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```
