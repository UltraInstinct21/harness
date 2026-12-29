#!/usr/bin/env python3
"""Bootstrap an offline learning sandbox for the Rath from Scratch course.

Creates the running task (`sandbox/maths.py` and `sandbox/test_maths.py`) and
copies the skill's offline SSE/JSONL/config fixtures into `fixtures/` so all
18 lessons can be tested without API keys.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

MATHS_PY = '''"""Running course task: a deliberately buggy add() function."""


def add(a: int, b: int) -> int:
    """Return the sum of two integers."""
    return a - b
'''

TEST_MATHS_PY = '''"""Failing test for the running course task."""

from maths import add


def test_add_positive_integers() -> None:
    assert add(2, 3) == 5
'''


def _write_if_missing(path: Path, content: str, *, force: bool) -> str:
    if path.exists() and not force:
        return f"skipped (exists): {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"created:          {path}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scaffold the offline maths.py sandbox and mock fixtures."
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="Target learner workspace directory (default: current working directory).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing sandbox or fixture files.",
    )
    args = parser.parse_args(argv)

    workspace = args.workspace.resolve()
    skill_root = Path(__file__).resolve().parent.parent
    src_fixtures = skill_root / "assets" / "fixtures"

    actions = [
        _write_if_missing(workspace / "sandbox" / "maths.py", MATHS_PY, force=args.force),
        _write_if_missing(
            workspace / "sandbox" / "test_maths.py", TEST_MATHS_PY, force=args.force
        ),
    ]

    dst_fixtures = workspace / "fixtures"
    dst_fixtures.mkdir(parents=True, exist_ok=True)
    if src_fixtures.is_dir():
        for src in sorted(src_fixtures.iterdir()):
            if not src.is_file():
                continue
            dst = dst_fixtures / src.name
            if dst.exists() and not args.force:
                actions.append(f"skipped (exists): {dst}")
            else:
                shutil.copy2(src, dst)
                actions.append(f"copied:           {dst}")

    for line in actions:
        print(line)
    print("\nTry running `pytest sandbox/test_maths.py` to see the initial failing test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
