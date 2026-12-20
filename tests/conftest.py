from pathlib import Path

import pytest
from rusty_alchemy import Engine, create_engine


@pytest.fixture
def memory_engine() -> Engine:
    eng = create_engine("sqlite:///:memory:")
    yield eng
    eng.dispose()


@pytest.fixture
def file_engine(tmp_path: Path) -> Engine:
    db_file = tmp_path / "test.db"
    eng = create_engine(f"sqlite:///{db_file}")
    yield eng
    eng.dispose()
