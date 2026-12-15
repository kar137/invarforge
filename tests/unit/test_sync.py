"""``invarforge tasks sync``: rewriting the pinned base tree and base image in every task."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from invarforge import sync
from invarforge.cli import app

TREE = "a" * 40
NEW_TREE = "b" * 40
DIGEST_IMAGE = f"ghcr.io/kar137/invarforge-rms-base@sha256:{'c' * 64}"
runner = CliRunner()


def make_root(tmp_path: Path, *, tasks: tuple[str, ...] = ("rms-01-x", "rms-02-y")) -> Path:
    base = tmp_path / "codebases" / "rms"
    base.mkdir(parents=True)
    (base / "BASE_TREE").write_text(NEW_TREE + "\n")
    (base / "BASE_IMAGE").write_text(sync.LOCAL_IMAGE + "\n")
    for name in tasks:
        task = tmp_path / "tasks" / name
        (task / "environment").mkdir(parents=True)
        (task / "tests" / "task" / "tests").mkdir(parents=True)
        (task / "environment" / "Dockerfile").write_text("FROM old/image:1\nRUN true\n")
        (task / "tests" / "run_checks.sh").write_text(f"#!/bin/bash\nBASE_TREE={TREE}\necho hi\n")
    prose = tmp_path / "tasks" / tasks[0] / "tests" / "task" / "tests" / "README.md"
    prose.write_text(f"- the tree is `{TREE}`, the base commit's tree.\n")
    return tmp_path


def sync_cmd(root: Path, *args: str):
    return runner.invoke(app, ["tasks", "sync", "--root", str(root), *args])


def test_plan_rewrites_from_tree_and_prose(tmp_path):
    root = make_root(tmp_path)
    edits = sync.plan(root, image=sync.LOCAL_IMAGE, tree=NEW_TREE)
    assert {e.path.name for e in edits} == {"Dockerfile", "run_checks.sh", "README.md"}
    assert len(edits) == 5  # two Dockerfiles, two run_checks.sh, one prose README
    sync.apply(edits)
    assert (root / "tasks/rms-01-x/environment/Dockerfile").read_text() == (
        f"FROM {sync.LOCAL_IMAGE}\nRUN true\n"
    )
    assert f"BASE_TREE={NEW_TREE}\n" in (root / "tasks/rms-02-y/tests/run_checks.sh").read_text()
    assert NEW_TREE in (root / "tasks/rms-01-x/tests/task/tests/README.md").read_text()
    assert sync.plan(root, image=sync.LOCAL_IMAGE, tree=NEW_TREE) == []


def test_check_fails_on_drift_and_passes_after_sync(tmp_path):
    root = make_root(tmp_path)
    drifted = sync_cmd(root, "--check")
    assert drifted.exit_code == 1
    assert "drift: tasks/rms-01-x/environment/Dockerfile" in drifted.output
    assert sync_cmd(root).exit_code == 0
    assert sync_cmd(root, "--check").exit_code == 0


def test_check_does_not_write(tmp_path):
    root = make_root(tmp_path)
    before = (root / "tasks/rms-01-x/environment/Dockerfile").read_text()
    sync_cmd(root, "--check")
    assert (root / "tasks/rms-01-x/environment/Dockerfile").read_text() == before


def test_local_points_at_the_local_tag_and_leaves_base_image_alone(tmp_path):
    root = make_root(tmp_path)
    (root / "codebases/rms/BASE_IMAGE").write_text(DIGEST_IMAGE + "\n")
    assert sync_cmd(root, "--local").exit_code == 0
    assert (
        f"FROM {sync.LOCAL_IMAGE}\n" in (root / "tasks/rms-01-x/environment/Dockerfile").read_text()
    )
    assert (root / "codebases/rms/BASE_IMAGE").read_text() == DIGEST_IMAGE + "\n"
    assert sync_cmd(root, "--check").exit_code == 1  # still drifted from the recorded image


def test_image_records_the_digest_and_satisfies_require_digest(tmp_path):
    root = make_root(tmp_path)
    assert sync_cmd(root, "--image", DIGEST_IMAGE).exit_code == 0
    assert (root / "codebases/rms/BASE_IMAGE").read_text() == DIGEST_IMAGE + "\n"
    assert sync_cmd(root, "--check", "--require-digest").exit_code == 0


def test_require_digest_fails_for_an_unpinned_image(tmp_path):
    root = make_root(tmp_path)
    assert sync_cmd(root).exit_code == 0
    result = sync_cmd(root, "--check", "--require-digest")
    assert result.exit_code == 3
    assert "not pinned by digest" in result.output


@pytest.mark.parametrize("bad", ["", "no tag", "name@sha256:short", "a b:c"])
def test_image_must_be_a_reference(tmp_path, bad):
    root = make_root(tmp_path)
    result = sync_cmd(root, "--image", bad)
    assert result.exit_code == 2


def test_incompatible_flags_are_usage_errors(tmp_path):
    root = make_root(tmp_path)
    assert sync_cmd(root, "--local", "--image", DIGEST_IMAGE).exit_code == 2
    assert sync_cmd(root, "--local", "--require-digest").exit_code == 2


def test_a_dockerfile_without_exactly_one_from_is_refused(tmp_path):
    root = make_root(tmp_path)
    (root / "tasks/rms-01-x/environment/Dockerfile").write_text("FROM a:1\nFROM b:2\n")
    result = sync_cmd(root)
    assert result.exit_code == 2
    assert "expected exactly one line" in result.output


def test_find_root_walks_up(tmp_path):
    root = make_root(tmp_path)
    deep = root / "tasks" / "rms-01-x" / "environment"
    assert sync.find_root(deep) == root.resolve()
    with pytest.raises(sync.SyncError):
        sync.find_root(tmp_path.parent)
