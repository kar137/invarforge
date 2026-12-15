# Contributing

Issues and pull requests are welcome, particularly:

* **Spec or test disputes.** If you believe a blocker rejects a correct implementation, open an issue with a patch that satisfies the instruction and fails the blocker. This is the most valuable kind of report.
* **New tasks**, following [`docs/ADDING_A_TASK.md`](docs/ADDING_A_TASK.md).
* **Script and documentation fixes.**

Development setup (needs [uv](https://docs.astral.sh/uv/) and [just](https://just.systems)):

```bash
uv sync                         # the invarforge package and the dev tools, from uv.lock
just ci                         # ruff, ruff format --check, mypy --strict, Docker-free unit tests
just build-base                 # builds invarforge-rms-base:local from codebases/rms (Docker)
just validate                   # builds the base image, then base / near-miss / golden for every task; slow on first run
```

Do not edit anything under `codebases/rms/src` casually: it is the pinned base commit, shared by every task. A change means a new tree id: write it to `codebases/rms/BASE_TREE` (compute it the way `codebases/rms/Dockerfile` commits the tree) and run `uv run invarforge tasks sync` to re-pin each task's `run_checks.sh`. `uv run invarforge tasks sync --check` and `just ci` fail while any task disagrees with the base.

The codebase contains paths that its own nested `.gitignore` files ignore (for example `.idea/`). Add it with `git add -f codebases` so a fresh clone still matches the pinned tree; `just ci` fails otherwise.
