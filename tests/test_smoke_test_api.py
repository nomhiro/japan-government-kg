"""`scripts/smoke-test-api.py` が、渡した全部の年度を見ること。"""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "smoke-test-api.py"


@pytest.fixture
def smoke(monkeypatch):
    spec = importlib.util.spec_from_file_location("smoke_test_api", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in vars(module).copy():
        if name.startswith("check_") and name != "check_latest_sheet":
            monkeypatch.setattr(module, name, lambda *args: None)
    held = [{"fiscal_year": year, "project_count": 3} for year in (2025, 2026)]
    monkeypatch.setattr(module, "_get", lambda *args, **params: {"ministries": held})
    return module


def test_every_given_year_must_be_there(smoke):
    assert smoke.main(["--sheet-year", "2025", "2026"]) == 0
    with pytest.raises(smoke.VacuousResponse, match="2024"):
        smoke.main(["--sheet-year", "2024", "2026"])


def test_the_default_is_the_newest_sheet(smoke):
    assert smoke.main([]) == 0
