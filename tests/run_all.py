"""Run every Phase 1 test with the project interpreter.

    C:\\Users\\kavet\\anaconda3\\envs\\skynexius\\python.exe tests/run_all.py

Each test is a standalone script (pytest is not installed in this environment),
so this runner executes them in separate processes and reports a summary.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    tests = sorted(ROOT.glob('test_*.py'))
    if not tests:
        print('no test files found')
        return 1
    failures = []
    started = time.time()
    for path in tests:
        begin = time.time()
        process = subprocess.run([sys.executable, str(path)], cwd=str(ROOT),
                                 capture_output=True, text=True)
        seconds = time.time() - begin
        status = 'PASS' if process.returncode == 0 else 'FAIL'
        print(f'{status}  {path.name:<32} {seconds:6.1f} s')
        if process.returncode != 0:
            failures.append(path.name)
            print('-' * 70)
            print(process.stdout[-4000:])
            if process.stderr:
                print(process.stderr[-2000:])
            print('-' * 70)
    total = time.time() - started
    print()
    if failures:
        print(f'{len(tests) - len(failures)}/{len(tests)} test files passed '
              f'in {total:.1f} s; failed: {failures}')
        return 1
    print(f'all {len(tests)} test files passed in {total:.1f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
