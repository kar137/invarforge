#!/usr/bin/env python3
"""Rewrite this repository's history to drop bulky and secret-looking files.

Runs ``git filter-repo`` on a FRESH CLONE of the repository and never touches the working copy.
Nothing is pushed: the rewritten clone is left for the owner to inspect and push.

Removed from every commit:
  * both ``uploads/`` trees (uploaded media), wherever the application copy lived
  * ``*.pkl`` and ``*.pth`` (trained models and training output), ``events.out.tfevents.*``
  * ``.idea/``, the frontend ``.env*`` files and ``*.srt``
Replaced in the files that stay: the development database password found in the first revision
below (``--replace-text``), by ``change-me``. The password is read at run time from the old tag and
is never printed or written inside the repository.

    scripts/maintenance/rewrite_history.py --dest /tmp/invarforge-rewritten.git [--mailmap FILE]
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Matched with re.match against the full path, so every pattern is anchored at both ends.
REMOVE_PATH_REGEXES = (
    r".*/src/main/resources/uploads/.*",
    r".*\.(pkl|pth)$",
    r"(.*/)?events\.out\.tfevents\.[^/]*$",
    r"(.*/)?\.idea/.*",
    r"(.*/)?recipe_frontend/\.env(\.[^/]*)?$",
    r".*\.srt$",
)
# Where the development password can be read from: <tag>:<path>, line KEY=value.
OLD_REV = "v0.1.0"
OLD_ENV_PATH = "tasks/rms-01-paged-recommendations/environment/repo/ML_Backend/.env.example"
OLD_ENV_VAR = "POSTGRES_PASSWORD"
REPLACEMENT = "change-me"


def say(message: str) -> None:
    sys.stdout.write(message + "\n")


def run(*cmd: str | Path, cwd: Path | None = None, capture: bool = False) -> str:
    result = subprocess.run(  # noqa: S603 - argv built from fixed names and checked paths
        [str(c) for c in cmd], cwd=cwd, check=True, capture_output=capture, text=True
    )
    return result.stdout if capture else ""


def count_objects(repo: Path) -> str:
    return run("git", "count-objects", "-vH", cwd=repo, capture=True).rstrip()


def dev_password(source: Path) -> str:
    text = run("git", "show", f"{OLD_REV}:{OLD_ENV_PATH}", cwd=source, capture=True)
    match = re.search(rf"^{OLD_ENV_VAR}=(.+)$", text, re.MULTILINE)
    if match is None or not match[1].strip():
        msg = f"no {OLD_ENV_VAR} in {OLD_REV}:{OLD_ENV_PATH}"
        raise SystemExit(msg)
    return match[1].strip()


def disk_usage(path: Path) -> str:
    return run("du", "-sh", path, capture=True).split()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, default=Path.cwd(), help="repository to rewrite")
    parser.add_argument("--dest", type=Path, required=True, help="new directory for the clone")
    parser.add_argument("--mailmap", type=Path, help="optional git mailmap to re-author commits")
    args = parser.parse_args(argv)

    source, dest = args.source.resolve(), args.dest.resolve()
    if dest.exists():
        say(f"refusing to overwrite {dest}")
        return 2
    if dest == source or source in dest.parents:
        say("the destination must be outside the repository being rewritten")
        return 2
    if shutil.which("git-filter-repo") is None:
        say("git-filter-repo is not installed")
        return 2

    run("git", "clone", "--no-local", "--mirror", "--quiet", source, dest)
    say(f"fresh clone: {dest}\n--- before ---\n{count_objects(dest)}")

    with tempfile.TemporaryDirectory(prefix="rewrite-") as tmp:
        expressions = Path(tmp) / "replace.txt"
        expressions.write_text(f"literal:{dev_password(source)}==>{REPLACEMENT}\n")
        expressions.chmod(0o600)
        cmd: list[str | Path] = ["git", "filter-repo", "--force", "--invert-paths"]
        for regex in REMOVE_PATH_REGEXES:
            cmd += ["--path-regex", regex]
        cmd += ["--replace-text", expressions]
        if args.mailmap:
            cmd += ["--mailmap", args.mailmap.resolve()]
        run(*cmd, cwd=dest)
    run("git", "reflog", "expire", "--expire=now", "--all", cwd=dest)
    run("git", "gc", "--prune=now", "--quiet", cwd=dest)
    say(f"--- after ---\n{count_objects(dest)}")

    with tempfile.TemporaryDirectory(prefix="measure-") as tmp:
        checkout = Path(tmp) / "clone"
        run("git", "clone", "--no-local", "--quiet", dest, checkout)
        say(f"a normal clone (working tree and .git) is {disk_usage(checkout)}")

    leaks = shutil.which("gitleaks")
    if leaks is None:
        say("gitleaks not installed: scan the result before pushing it")
        return 0
    report = Path(tempfile.gettempdir()) / f"gitleaks-{os.getpid()}.json"
    code = subprocess.run(  # noqa: S603 - fixed argv
        [leaks, "detect", "--source", str(dest), "--log-opts=--all", "--redact", "--no-banner",
         "--report-path", str(report)],
        check=False, capture_output=True,
    ).returncode  # fmt: skip
    report.unlink(missing_ok=True)
    say(
        "gitleaks on the rewritten history: "
        + ("clean" if code == 0 else f"FINDINGS (exit {code})")
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
