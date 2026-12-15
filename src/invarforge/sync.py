"""Keep every task in step with the shared base codebase.

Three facts about the base live in ``codebases/rms/`` and are repeated in each task:

* ``BASE_TREE``: the git tree id of the committed application (pinned in each task's
  ``tests/run_checks.sh`` and, as prose, in a hidden-test README).
* ``BASE_IMAGE``: the image reference the task Dockerfiles start from (their ``FROM`` line).

``plan`` computes the edits that would make every task agree with them, ``apply`` writes them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from invarforge.tasks import task_dirs

LOCAL_IMAGE = "invarforge-rms-base:local"
IMAGE_NAME = "ghcr.io/kar137/invarforge-rms-base"

TREE_RE = re.compile(r"[0-9a-f]{40}")
DIGEST_REF_RE = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")
IMAGE_REF_RE = re.compile(r"^[^\s@]+(:[^\s@/]+|@sha256:[0-9a-f]{64})$")

_FROM_RE = re.compile(r"^FROM[ \t]+\S+[ \t]*$", re.MULTILINE)
_CHECKS_RE = re.compile(r"^BASE_TREE=[0-9a-f]{40}[ \t]*$", re.MULTILINE)
_PROSE_RE = re.compile(r"(tree is `)[0-9a-f]{40}(`)")


class SyncError(Exception):
    """The repository does not have the shape ``tasks sync`` expects."""


@dataclass(frozen=True)
class Edit:
    """One file whose content differs from what the base says it should be."""

    path: Path
    old: str
    new: str


def find_root(start: Path) -> Path:
    """The repository root: the nearest parent holding ``codebases/rms/BASE_TREE``."""
    here = start.resolve()
    for candidate in (here, *here.parents):
        if (candidate / "codebases" / "rms" / "BASE_TREE").is_file():
            return candidate
    msg = f"no codebases/rms/BASE_TREE above {start}"
    raise SyncError(msg)


def read_base_tree(root: Path) -> str:
    tree = (root / "codebases" / "rms" / "BASE_TREE").read_text().strip()
    if not TREE_RE.fullmatch(tree):
        msg = "codebases/rms/BASE_TREE must hold one 40-character git tree id"
        raise SyncError(msg)
    return tree


def read_base_image(root: Path) -> str:
    image = (root / "codebases" / "rms" / "BASE_IMAGE").read_text().strip()
    check_image(image)
    return image


def check_image(image: str) -> None:
    if not IMAGE_REF_RE.fullmatch(image):
        msg = f"not an image reference (name:tag or name@sha256:digest): {image!r}"
        raise SyncError(msg)


def is_digest_pinned(image: str) -> bool:
    return bool(DIGEST_REF_RE.fullmatch(image))


def _sub_once(pattern: re.Pattern[str], repl: str, text: str, where: Path) -> str:
    if len(pattern.findall(text)) != 1:
        msg = f"{where}: expected exactly one line matching {pattern.pattern!r}"
        raise SyncError(msg)
    return pattern.sub(lambda _match: repl, text)


def plan(root: Path, *, image: str, tree: str) -> list[Edit]:
    """Every file under ``tasks/`` that does not yet agree with ``image`` and ``tree``."""
    edits: list[Edit] = []
    for task in task_dirs(root):
        dockerfile = task / "environment" / "Dockerfile"
        checks = task / "tests" / "run_checks.sh"
        prose = task / "tests" / "task" / "tests" / "README.md"
        rewritten = [
            (dockerfile, _sub_once(_FROM_RE, f"FROM {image}", dockerfile.read_text(), dockerfile)),
            (checks, _sub_once(_CHECKS_RE, f"BASE_TREE={tree}", checks.read_text(), checks)),
        ]
        if prose.is_file() and _PROSE_RE.search(prose.read_text()):
            rewritten.append(
                (prose, _PROSE_RE.sub(lambda m: f"{m[1]}{tree}{m[2]}", prose.read_text()))
            )
        for path, new in rewritten:
            old = path.read_text()
            if new != old:
                edits.append(Edit(path, old, new))
    return edits


def apply(edits: list[Edit]) -> None:
    for edit in edits:
        edit.path.write_text(edit.new)


def unpinned_dockerfiles(root: Path) -> list[Path]:
    """Task Dockerfiles whose ``FROM`` is not a digest-pinned image reference."""
    bad = []
    for task in task_dirs(root):
        dockerfile = task / "environment" / "Dockerfile"
        match = _FROM_RE.search(dockerfile.read_text())
        if match is None or not is_digest_pinned(match.group().split()[1]):
            bad.append(dockerfile)
    return bad
