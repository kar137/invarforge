"""Self-test: of all the battery's answers, only cold-start's depend on the catalog's row order.

Cold-start returns its matches in catalog row order, so an edit must stay in its row and a new
recipe must be appended. This restarts the service on scenario B3's merged catalog and on the
same catalog with its unchanged rows shuffled (seeded): every answer must compare equal except
cold-start's, and at least one cold-start answer must differ.
"""
import random
import tempfile
from pathlib import Path

import pytest

import battery
import oracle
from conftest import RESTART, SCORE_TOL, SPEC, WORLD, load_scenario, start

pytestmark = pytest.mark.selftest
SEED = 3


def answers(path, text):
    server = start(RESTART, path, text)
    try:
        return {r.name: server.ask(r) for r in battery.ALL}
    finally:
        server.stop()


def test_only_cold_start_sees_row_order():
    start_text = (WORLD / "data" / "recipes.csv").read_text()
    merged = oracle.merge(start_text, load_scenario("B3")["syncs"], SPEC["kinds"])[0]
    header, *rows = merged.splitlines(keepends=True)
    original = set(start_text.splitlines(keepends=True)[1:])
    unchanged = [i for i, row in enumerate(rows) if row in original]
    order = unchanged[:]
    random.Random(SEED).shuffle(order)
    shuffled = rows[:]
    for i, j in zip(unchanged, order):
        shuffled[i] = rows[j]
    assert shuffled != rows and sorted(shuffled) == sorted(rows)
    with tempfile.TemporaryDirectory(prefix="row-order-") as tmp:
        merged_answers = answers(Path(tmp) / "merged", merged)
        shuffled_answers = answers(Path(tmp) / "shuffled", header + "".join(shuffled))
    differing = {name for name in merged_answers
                 if battery.differences(merged_answers[name], shuffled_answers[name], SCORE_TOL)}
    cold = {r.name for r in battery.ALL if r.path == battery.COLD_START}
    assert differing <= cold, f"answers other than cold-start depend on row order: {sorted(differing - cold)}"
    assert differing, "no cold-start answer depends on row order"
