# Contributing

Issues and pull requests are welcome, particularly:

* **Spec or test disputes.** If you believe a blocker rejects a correct implementation, open an issue with a patch that satisfies the instruction and fails the blocker. This is the most valuable kind of report.
* **New tasks**, following [`docs/ADDING_A_TASK.md`](docs/ADDING_A_TASK.md).
* **Script and documentation fixes.**

Development setup (needs [uv](https://docs.astral.sh/uv/) and [just](https://just.systems)):

```bash
uv sync                         # the invarforge package and the dev tools, from uv.lock
just ci                         # ruff, ruff format --check, mypy --strict, Docker-free unit tests
just build-base                 # builds invarforge-rms-base:local from base-image/ (Docker)
just validate                   # builds the base image, then base / near-miss / golden for every task; slow on first run
```

Each task's `environment/codebase.zip` carries the pinned application source. Keep all three archives identical; a source change means recomputing the tree id in `base-image/BASE_TREE` (as `base-image/Dockerfile` commits it) and running `uv run invarforge tasks sync` to re-pin each task's `tests/run_checks.sh`. `uv run invarforge tasks sync --check` and `just ci` fail while any task disagrees with the base.

The source archives contain paths ignored by nested `.gitignore` files (for example `.idea/`). Preserve those entries when updating the archives; `just ci` verifies the archive contents against the pinned tree.
