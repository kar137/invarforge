# Contributing

Issues and pull requests are welcome, particularly:

* **Spec or test disputes.** If you believe a blocker rejects a correct implementation, open an issue with a patch that passes the prompt's requirements and fails the blocker. This is the most valuable kind of report.
* **Harness improvements** (`rmsbench/`), with tests.
* **New tasks**, following [`docs/ADDING_A_TASK.md`](docs/ADDING_A_TASK.md).

Development setup:

```bash
pip install -e '.[dev]'
ruff check . && ruff format --check .
pytest                      # Docker-free
rmsbench verify-base        # Docker-free
rmsbench validate           # needs Docker; slow on first run
```

Do not edit anything under `repo/`: it is hash-pinned and checked by `verify-base`. A change to the base snapshot means re-pinning the manifest of every task.

The snapshot contains paths that its own nested `.gitignore` files ignore (for example `repo/.idea/`). Add it with `git add -f repo` so a fresh clone still matches the manifest; CI's `verify-base` fails otherwise.
