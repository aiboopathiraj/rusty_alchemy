from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"

EXPECTED_OUTPUTS = {
    "01_quickstart_todo": ["Fetched by ID:", "Still readable after close: Learn rusty_alchemy done = True"],
    "02_relationships_blog": ["Joined-loaded titles:", "Articles left after orphan delete: 1"],
    "03_queries_windows_and_ctes": ["Top engineering staff from CTE:", "Updated Liam salary via upsert: 165"],
    "04_sqlalchemy_session_and_hybrids": ["After dirty commit: Alice Taylor", "before_insert"],
    "05_migrations_step_by_step": ["Current revision: 0002", "Rolled back: ['0002']"],
    "06_async_notes_app": ["Streamed titles:", "AsyncSession total rows: 4"],
    "07_inheritance_and_composite_keys": ["STI classes hydrated: ['Staff', 'Manager']", "JTI car loaded: Honda doors = 4"],
    "08_fastapi_web_api": ["'total': 12", "'pages': 3", "Page 2 item names:"],
}


@pytest.mark.parametrize("example_name", sorted(EXPECTED_OUTPUTS))
def test_beginner_example_runs_end_to_end(example_name: str, capsys) -> None:
    script = EXAMPLES_DIR / example_name / "main.py"
    assert script.exists(), f"Missing example script: {script}"

    spec = importlib.util.spec_from_file_location(f"_example_{example_name}", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    mod.main()
    captured = capsys.readouterr().out
    for expected in EXPECTED_OUTPUTS[example_name]:
        assert expected in captured
