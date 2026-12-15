"""The project has one name. The retired names may survive only where history is the point."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# Case-insensitive: the two retired project names, with a hyphen or underscore before "bench".
RETIRED = re.compile(rb"(rms|invariant)[-_]bench", re.IGNORECASE)
# Recorded agent sessions and the changelog describe the past; nothing else may use a retired name.
ALLOWED = ("runs/", "CHANGELOG.md")


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],  # noqa: S607
        cwd=ROOT, check=True, capture_output=True,
    ).stdout  # fmt: skip
    return [f for f in out.decode().split("\0") if f and (ROOT / f).is_file()]


def test_retired_names_appear_only_in_allowed_places():
    offenders = [
        f
        for f in tracked_files()
        if not f.startswith(ALLOWED) and RETIRED.search((ROOT / f).read_bytes())
    ]
    assert not offenders, f"retired project name in: {offenders}"


@pytest.mark.parametrize(
    ("path", "needle"),
    [
        ("README.md", "# InvarForge"),
        ("CITATION.cff", "https://github.com/kar137/invarforge"),
        ("CITATION.cff", "version: 1.0.0"),
        ("README.md", "invarforge2026"),
        ("NOTICE", "InvarForge"),
        ("pyproject.toml", 'name = "invarforge"'),
    ],
)
def test_the_new_name_is_where_it_belongs(path: str, needle: str):
    assert needle in (ROOT / path).read_text()
