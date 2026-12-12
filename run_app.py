"""PyInstaller entry point (equivalent to `python -m pcb2lburn`)."""
import os
import sys

# A windowed (no-console) build has no stdout/stderr; keep print() working.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from pcb2lburn.cli import main  # noqa: E402

raise SystemExit(main())
