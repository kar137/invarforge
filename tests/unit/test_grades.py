"""Recording and comparing per-blocker grades, and the integrity of the committed baseline."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from typer.testing import CliRunner

from invarforge import grades
from invarforge.cli import app

ROOT = Path(__file__).resolve().parents[2]
runner = CliRunner()


def junit(*cases: tuple[str, str, str]) -> str:
    """A junit file; each case is (classname, name, outcome) with outcome pass|fail|skip|error."""
    body = ""
    for classname, name, outcome in cases:
        child = {"pass": "", "fail": "<failure/>", "error": "<error/>", "skip": "<skipped/>"}[
            outcome
        ]
        body += f'<testcase classname="{classname}" name="{name}">{child}</testcase>'
    return f"<testsuite>{body}</testsuite>"


def write_logs(logs: Path, task: str, patch: str, reward: int, blockers: dict[str, str]) -> None:
    logdir = logs / task / patch
    logdir.mkdir(parents=True)
    (logdir / "reward.txt").write_text(f"{reward}\n")
    (logdir / "junit-existing.xml").write_text(
        junit(("tests.test_api", "test_a", "pass"), ("tests.test_api", "test_b", "pass"))
    )
    (logdir / "junit-suite.xml").write_text(
        junit(*((f"test_{b}_thing", f"test_{b}[1]", outcome) for b, outcome in blockers.items()))
    )


def sample(tmp_path: Path) -> grades.Grades:
    logs = tmp_path / "logs"
    write_logs(logs, "rms-01", "base", 0, {"A1": "fail", "A2": "fail"})
    write_logs(logs, "rms-01", "golden", 1, {"A1": "pass", "A2": "pass"})
    write_logs(logs, "rms-01", "run-1", 0, {"A1": "pass", "A2": "fail"})
    return grades.collect(logs, "abc")


def test_collect_reads_reward_existing_counts_and_every_blocker_test(tmp_path):
    recording = sample(tmp_path)
    run = recording["tasks"]["rms-01"]["run-1"]
    assert run["reward"] == 0
    assert run["existing"] == {"passed": 2, "failed": 0, "skipped": 0, "failed_ids": []}
    assert run["blockers"] == {"A1": True, "A2": False}
    assert run["tests"]["A2"] == {"test_A2_thing::test_A2[1]": "fail"}
    assert recording["tasks"]["rms-01"]["golden"]["reward"] == 1


def test_collect_names_a_blocker_by_its_test_file_and_treats_a_skip_as_not_passing(tmp_path):
    logs = tmp_path / "logs"
    write_logs(logs, "t", "p", 0, {"B3": "skip"})
    (logs / "t/p/junit-suite.xml").write_text(junit(("test_B3", "test_B3", "skip")))
    entry = grades.collect(logs, "x")["tasks"]["t"]["p"]
    assert entry["blockers"] == {"B3": False}
    assert entry["tests"]["B3"] == {"test_B3::test_B3": "skip"}


def test_identical_recordings_compare_equal_even_if_the_base_tree_differs(tmp_path):
    first = sample(tmp_path)
    second = copy.deepcopy(first)
    second["base_tree"] = "def"
    assert all(row.same for row in grades.compare(first, second))


def test_a_changed_reward_and_blocker_outcome_are_reported(tmp_path):
    first = sample(tmp_path)
    second = copy.deepcopy(first)
    second["tasks"]["rms-01"]["run-1"]["reward"] = 1
    second["tasks"]["rms-01"]["run-1"]["tests"]["A2"]["test_A2_thing::test_A2[1]"] = "pass"
    rows = {(r.task, r.patch): r for r in grades.compare(first, second)}
    assert rows["rms-01", "base"].same
    changed = rows["rms-01", "run-1"]
    assert not changed.same
    assert "reward 0 -> 1" in changed.differences
    assert "A2 test_A2_thing::test_A2[1]: fail -> pass" in changed.differences


def test_a_missing_entry_is_a_difference(tmp_path):
    first = sample(tmp_path)
    second = copy.deepcopy(first)
    del second["tasks"]["rms-01"]["golden"]
    row = next(r for r in grades.compare(first, second) if r.patch == "golden")
    assert not row.same
    assert row.differences == ("missing from the new recording",)


def test_compare_command_exit_codes(tmp_path):
    first = sample(tmp_path)
    second = copy.deepcopy(first)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    grades.dump(first, a)
    grades.dump(second, b)
    same = runner.invoke(app, ["grades", "compare", str(a), str(b)])
    assert same.exit_code == 0
    assert "3 entries compared, 0 different" in same.output
    second["tasks"]["rms-01"]["base"]["reward"] = 1
    grades.dump(second, b)
    different = runner.invoke(app, ["grades", "compare", str(a), str(b)])
    assert different.exit_code == 1
    assert "DIFFERS" in different.output


def test_compare_refuses_an_unknown_schema(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": 99, "tasks": {}}))
    assert runner.invoke(app, ["grades", "compare", str(bad), str(bad)]).exit_code == 2


# --- the committed baseline ---------------------------------------------------------------------


def test_the_committed_baseline_has_9_reference_entries_and_7_runs_that_agree_with_results_json():
    baseline = grades.load(ROOT / "results" / "baseline_grades.json")
    recorded = json.loads((ROOT / "runs" / "results.json").read_text())["runs"]
    references = {"base": 0, "near-miss": 0, "golden": 1}
    entries = [(t, p, e) for t, ps in baseline["tasks"].items() for p, e in ps.items()]
    assert sum(p in references for _, p, _ in entries) == 9
    assert sum(p.startswith("run-") for _, p, _ in entries) == 7
    for task, patch, entry in entries:
        if patch in references:
            assert entry["reward"] == references[patch], (task, patch)
            continue
        run = next(r for r in recorded if (r["task"], r["run"]) == (task, patch))
        assert bool(entry["reward"]) == run["resolved"]
        assert entry["blockers"] == run["blockers"]
        assert entry["existing"]["passed"] == run["existing_tests"]["passed"]
        assert entry["existing"]["failed"] == run["existing_tests"]["failed"]
