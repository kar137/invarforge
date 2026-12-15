"""Mark tests by the directory they live in, so ``-m "not integration"`` needs no per-file marks."""

from __future__ import annotations

from pathlib import Path

import pytest

_BY_DIR = {"unit": pytest.mark.unit, "integration": pytest.mark.integration}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        parts = Path(item.fspath).parts
        for name, mark in _BY_DIR.items():
            if name in parts:
                item.add_marker(mark)
