"""Reusable temporary repository fixtures for end-to-end agent tests."""

from __future__ import annotations

from pathlib import Path


def make_buggy_python_repo(tmp_path: Path) -> Path:
    """Create a minimal Python repository with a failing unittest suite."""
    repo = tmp_path / "sample_repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "calculator.py").write_text(
        '"""Simple arithmetic module."""\n\n\n'
        "def add(a: int, b: int) -> int:\n"
        "    return a - b  # BUG: subtracts instead of adding\n",
        encoding="utf-8",
    )
    (repo / "test_calculator.py").write_text(
        "import unittest\n"
        "from calculator import add\n\n\n"
        "class TestCalculator(unittest.TestCase):\n"
        "    def test_add_positive(self) -> None:\n"
        "        self.assertEqual(add(2, 3), 5)\n\n"
        "    def test_add_negative(self) -> None:\n"
        "        self.assertEqual(add(-1, 4), 3)\n\n\n"
        'if __name__ == "__main__":\n'
        "    unittest.main()\n",
        encoding="utf-8",
    )
    return repo
