"""Self-test: the restarted server is deterministic.

Three fresh servers on the blocker world's own catalog, one after another, answer the whole
battery identically: the same statuses and, for 200s, exactly the same projections, scores
included.
"""
import tempfile
from pathlib import Path

import pytest

import battery
from conftest import RESTART, WORLD, start

pytestmark = pytest.mark.selftest
RUNS = 3


def test_restart_is_deterministic():
    text = (WORLD / "data" / "recipes.csv").read_text()
    runs = []
    with tempfile.TemporaryDirectory(prefix="restart-") as tmp:
        for k in range(RUNS):
            server = start(RESTART, Path(tmp) / f"run-{k}", text)
            try:
                runs.append({r.name: server.ask(r) for r in battery.ALL})
            finally:
                server.stop()
    not_found = sorted(name for name, (status, _) in runs[0].items() if status != 200)
    assert not_found == ["sim-mapped-new", "sim-unknown", "sim-unmapped"], f"unexpected statuses: {not_found}"
    for k in range(1, RUNS):
        differing = [name for name in runs[0] if runs[k][name] != runs[0][name]]
        assert not differing, f"run {k + 1} differs from run 1 on {differing}"
