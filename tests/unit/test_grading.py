"""``invarforge grade`` / ``validate``: argument handling, patch extraction and failure exit codes.

Docker is replaced by a scripted fake, so these run anywhere. The real thing is exercised by
``tests/integration``.
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from typer.testing import CliRunner

from invarforge import grading, tasks
from invarforge.cli import app
from invarforge.grading import ExitCode

ROOT = Path(__file__).resolve().parents[2]
TASK_DIRS = sorted(p for p in (ROOT / "tasks").iterdir() if p.is_dir())
runner = CliRunner()


def awk_golden(solve_sh: str) -> str:
    """What ``scripts/validate.sh`` extracts: the lines between ``<<'DIFF'`` and ``DIFF``."""
    out, on = [], False
    for line in solve_sh.splitlines():
        if line == "DIFF":
            on = False
        if on:
            out.append(line)
        if "<<'DIFF'" in line:
            on = True
    return "\n".join(out) + "\n"


@pytest.mark.parametrize("task", TASK_DIRS, ids=[t.name for t in TASK_DIRS])
def test_golden_patch_extraction_matches_validate_sh(task):
    assert tasks.golden_patch(task) == awk_golden((task / "solution/solve.sh").read_text())


def test_golden_patch_needs_a_heredoc(tmp_path):
    (tmp_path / "solution").mkdir()
    (tmp_path / "solution/solve.sh").write_text("#!/bin/bash\necho no patch here\n")
    with pytest.raises(tasks.TaskError, match="DIFF"):
        tasks.golden_patch(tmp_path)


def make_task(tmp_path: Path) -> Path:
    task = tmp_path / "rms-99-fake"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("#!/bin/bash\n")
    return task


def test_help_lists_the_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("grade", "validate", "tasks", "version"):
        assert command in result.output


def test_grade_rejects_what_is_not_a_task(tmp_path):
    result = runner.invoke(app, ["grade", str(tmp_path), "x.patch"])
    assert result.exit_code == ExitCode.USAGE
    assert "not a task directory" in result.output


def test_grade_rejects_a_missing_patch_file_instead_of_grading_the_base(tmp_path):
    task = make_task(tmp_path)
    result = runner.invoke(app, ["grade", str(task), str(tmp_path / "nope.patch")])
    assert result.exit_code == ExitCode.USAGE
    assert "patch file not found" in result.output


def test_grade_needs_both_arguments():
    assert runner.invoke(app, ["grade", "only-a-task"]).exit_code == ExitCode.USAGE


def test_validate_rejects_an_unknown_task(tmp_path):
    result = runner.invoke(app, ["validate", str(tmp_path / "nope")])
    assert result.exit_code == ExitCode.USAGE


# --- a scripted Docker -------------------------------------------------------------------------


def result(code: int | None, text: str = "") -> SimpleNamespace:
    return SimpleNamespace(exit_code=code, output=text.encode())


class FakeContainer:
    def __init__(self, script: dict[str, SimpleNamespace], status: str = "running") -> None:
        self.script, self.status = script, status
        self.removed = False
        self.uploads: list[str] = []

    def reload(self) -> None:
        pass

    def logs(self, tail: int = 20) -> bytes:
        return b"entrypoint exploded"

    def exec_run(self, cmd: list[str], user: str | None = None, workdir: str | None = None):
        key = cmd[0] if cmd[0] != "git" else "git-apply"
        if cmd[0] == "bash":
            key = "test.sh"
        outcome = self.script.get(key, result(0))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def put_archive(self, path: str, data: bytes) -> bool:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.uploads += [f"{path}:{n}" for n in tar.getnames()]
        return True

    def get_archive(self, path: str):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            info = tarfile.TarInfo("verifier/reward.txt")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"1"))
        return iter([buf.getvalue()]), {}

    def remove(self, force: bool = False) -> None:
        self.removed = True


class FakeClient:
    def __init__(self, container: FakeContainer) -> None:
        self.container = container
        self.containers = SimpleNamespace(run=lambda *a, **k: container)


@pytest.fixture
def docker_stub(monkeypatch):
    def install(script: dict[str, SimpleNamespace] | None = None, status: str = "running"):
        container = FakeContainer(
            {"pg_isready": result(0), "cat": result(0, "1\n"), **(script or {})}, status
        )
        monkeypatch.setattr(grading, "connect", lambda: FakeClient(container))
        monkeypatch.setattr(grading, "build_image", lambda task, tag=None: "img")
        return container

    return install


def grade_cli(tmp_path: Path, patch: bytes = b"diff --git a/x b/x\n"):
    task = make_task(tmp_path)
    patch_file = tmp_path / "p.patch"
    patch_file.write_bytes(patch)
    return runner.invoke(app, ["grade", str(task), str(patch_file)])


def test_resolved_exits_zero_and_prints_the_reward(docker_stub, tmp_path):
    container = docker_stub({"test.sh": result(0, "one\ntwo\n")})
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.RESOLVED
    assert out.output.endswith("reward: 1\n")
    assert container.removed
    assert "/tmp:agent.patch" in container.uploads  # noqa: S108 - a path inside the container
    assert "/:tests/test.sh" in container.uploads


def test_reward_zero_exits_one(docker_stub, tmp_path):
    docker_stub({"cat": result(0, "0\n")})
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.UNRESOLVED
    assert out.output.endswith("reward: 0\n")


def test_a_patch_that_does_not_apply_is_reward_zero_with_the_reason(docker_stub, tmp_path):
    container = docker_stub({"git-apply": result(1, "error: patch failed: a.py:1")})
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.PATCH_REJECTED
    assert "patch does not apply to the base commit" in out.output
    assert "error: patch failed: a.py:1" in out.output
    assert out.output.endswith("reward: 0\n")
    assert "/:tests" not in container.uploads, "the verifier must not run on a rejected patch"


def test_a_verifier_without_a_reward_is_a_crash_not_reward_zero(docker_stub, tmp_path):
    docker_stub({"cat": result(1, "cat: no such file"), "test.sh": result(1, "boom")})
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.VERIFIER_CRASHED
    assert "reward: 0" not in out.output
    assert "no usable /logs/verifier/reward.txt" in out.output


def test_a_garbled_reward_is_a_crash(docker_stub, tmp_path):
    docker_stub({"cat": result(0, "maybe\n")})
    assert grade_cli(tmp_path).exit_code == ExitCode.VERIFIER_CRASHED


def test_a_container_that_exits_is_a_start_failure(docker_stub, tmp_path):
    docker_stub({"pg_isready": result(1)}, status="exited")
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.START_FAILED
    assert "entrypoint exploded" in out.output
    assert "reward: 0" not in out.output


def test_postgres_that_never_answers_is_a_start_failure(docker_stub, tmp_path, monkeypatch):
    docker_stub({"pg_isready": result(2)})
    monkeypatch.setattr(grading, "SERVICES_TIMEOUT_S", 0)
    assert grade_cli(tmp_path).exit_code == ExitCode.START_FAILED


def test_a_lost_docker_connection_mid_verifier_is_not_reward_zero(docker_stub, tmp_path):
    docker_stub({"test.sh": requests.exceptions.ReadTimeout("read timed out")})
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.NO_DOCKER
    assert "lost the connection to Docker" in out.output
    assert "reward: 0" not in out.output


def test_a_failed_build_has_its_own_exit_code(monkeypatch, tmp_path):
    def broken(task: Path, tag: str | None = None) -> str:
        raise grading.BuildFailedError("environment build failed")

    monkeypatch.setattr(grading, "connect", object)
    monkeypatch.setattr(grading, "build_image", broken)
    out = grade_cli(tmp_path)
    assert out.exit_code == ExitCode.BUILD_FAILED
    assert "environment build failed" in out.output


def test_no_docker_has_its_own_exit_code(monkeypatch, tmp_path):
    def down() -> None:
        raise grading.DockerUnavailableError("cannot reach the Docker daemon")

    monkeypatch.setattr(grading, "connect", down)
    assert grade_cli(tmp_path).exit_code == ExitCode.NO_DOCKER


def test_keep_logs_unpacks_the_verifier_directory(docker_stub, tmp_path):
    docker_stub()
    task = make_task(tmp_path)
    patch = tmp_path / "p.patch"
    patch.write_bytes(b"diff\n")
    logs = tmp_path / "logs"
    out = runner.invoke(app, ["grade", str(task), str(patch), "--keep-logs", str(logs)])
    assert out.exit_code == ExitCode.RESOLVED
    assert (logs / "reward.txt").read_text() == "1"


def test_validate_reports_expectations_in_the_validate_sh_format(docker_stub, tmp_path):
    docker_stub({"cat": result(0, "0\n")})  # every case scores 0, so golden fails its expectation
    task = make_task(tmp_path)
    (task / "tests/near-miss.patch").write_text("diff\n")
    (task / "solution").mkdir()
    (task / "solution/solve.sh").write_text("git apply <<'DIFF'\ndiff\nDIFF\n")
    out = runner.invoke(app, ["validate", str(task)])
    assert out.exit_code == ExitCode.UNRESOLVED
    assert "ok   rms-99-fake: base -> reward 0" in out.output
    assert "ok   rms-99-fake: near-miss -> reward 0" in out.output
    assert "FAIL rms-99-fake: golden -> reward 0, expected 1" in out.output


def test_validate_does_not_call_an_infrastructure_failure_a_failed_expectation(
    docker_stub, tmp_path
):
    docker_stub({"cat": result(1, "")})
    task = make_task(tmp_path)
    (task / "tests/near-miss.patch").write_text("diff\n")
    (task / "solution").mkdir()
    (task / "solution/solve.sh").write_text("git apply <<'DIFF'\ndiff\nDIFF\n")
    out = runner.invoke(app, ["validate", str(task)])
    assert out.exit_code == ExitCode.VERIFIER_CRASHED
    assert "FAIL" not in out.output
    assert "ERROR rms-99-fake: base" in out.output
