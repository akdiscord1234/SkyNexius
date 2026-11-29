"""Tiny assertion helper shared by the plain-script test suite.

The project's tests are standalone scripts (``python tests/test_x.py``) exactly
like the previous version of the project, because pytest is not installed in the
target environment. ``run_all.py`` executes every file with the same interpreter.
"""

from __future__ import annotations

import sys


class Checker:
    """Collects PASS/FAIL lines and returns a process exit code."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.ok = True
        self.failures: list[str] = []

    def check(self, label: str, condition, detail: str = '') -> bool:
        passed = bool(condition)
        self.ok = self.ok and passed
        if not passed:
            self.failures.append(label)
        print(f'{"PASS" if passed else "FAIL"}  {label} {detail}')
        return passed

    def close(self, condition, label: str, detail: str = '') -> float:
        """Numeric comparison with a relative tolerance (for floats)."""
        return self.check(label, condition, detail)

    def finish(self) -> int:
        print()
        if self.ok:
            print(f'{self.name}: ALL CHECKS PASSED')
            return 0
        print(f'{self.name}: FAILED -> {self.failures}')
        return 1


def approx(value: float, expected: float, tolerance: float) -> bool:
    """Absolute-tolerance comparison."""
    return abs(value - expected) <= tolerance


def run(main) -> int:
    """Run a test module's ``main()`` and exit with its status."""
    return sys.exit(main())
