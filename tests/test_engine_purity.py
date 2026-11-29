"""Architecture guard: the engine cannot reach a UI, a simulator or a radio.

Scans the source of ``skynexius/engine`` and ``skynexius/sources`` with the
``ast`` module and asserts:

* no import of PyQt6, bluesky, zmq or socket (the BlueSky adapter, when it is
  added, is the single documented exception);
* no function named ``transmit``/``send`` in the engine;
* the pipeline's only inputs are the clock and observations - there is no
  truth parameter to leak;
* the pipeline does not import the scoring module (which owns landing truth).

Run:  python tests/test_engine_purity.py
"""

from __future__ import annotations

import ast
import sys
from inspect import signature
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import Engine                             # noqa: E402

FORBIDDEN_TOP_LEVEL = {'PyQt6', 'bluesky', 'zmq', 'socket', 'fastapi'}
#: Files allowed to import something from the forbidden list.
EXCEPTIONS = {'bluesky_adapter.py'}
#: Skill modules that may legitimately mention network terms in docstrings.


def python_files(directory: Path) -> list[Path]:
    return sorted(directory.rglob('*.py'))


def imported_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split('.')[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module.split('.')[0])
            for alias in node.names:
                names.add(alias.name.split('.')[0])
    return names


def function_names(tree: ast.AST) -> set[str]:
    return {node.name.lower() for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def argument_names(tree: ast.AST) -> set[str]:
    """Every parameter name of every function in a module."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for argument in (node.args.args + node.args.kwonlyargs
                             + node.args.posonlyargs):
                names.add(argument.arg.lower())
    return names


def attribute_calls(tree: ast.AST, name: str) -> int:
    """How many times ``x.name(...)`` is called in a module."""
    return sum(1 for node in ast.walk(tree)
               if isinstance(node, ast.Call)
               and isinstance(node.func, ast.Attribute)
               and node.func.attr == name)


def main() -> int:
    checker = Checker('ENGINE PURITY')
    check = checker.check
    engine_dir = ROOT / 'skynexius' / 'engine'
    sources_dir = ROOT / 'skynexius' / 'sources'

    engine_files = python_files(engine_dir)
    source_files = [path for path in python_files(sources_dir)
                    if path.name not in EXCEPTIONS]
    check('the engine has modules to scan', len(engine_files) >= 10,
          f'-> {len(engine_files)}')

    offenders = []
    for path in engine_files + source_files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        bad = imported_names(tree) & FORBIDDEN_TOP_LEVEL
        if bad:
            offenders.append((path.name, sorted(bad)))
    check('no UI, simulator, socket or web import in engine or sources',
          not offenders, f'-> {offenders}')

    transmitters = []
    for path in engine_files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for name in function_names(tree):
            if 'transmit' in name or name in ('send', 'key_tx', 'push_to_talk'):
                transmitters.append((path.name, name))
    check('the engine defines no transmit function', not transmitters,
          f'-> {transmitters}')

    parameters = list(signature(Engine.update).parameters)
    check('Engine.update takes exactly the clock and observations',
          parameters == ['self', 'now_s', 'observations'],
          f'-> {parameters}')

    pipeline_source = (engine_dir / 'pipeline.py').read_text(encoding='utf-8')
    check('the pipeline does not import the scoring module',
          'metrics' not in pipeline_source)
    pipeline_tree = ast.parse(pipeline_source)
    truth_arguments = [name for name in argument_names(pipeline_tree)
                       if 'truth' in name]
    check('no engine function takes a truth argument', not truth_arguments,
          f'-> {truth_arguments}')

    live_source = (sources_dir / 'live_receiver.py').read_text(encoding='utf-8')
    check('the live receiver declares that it cannot transmit',
          'TRANSMIT_SUPPORTED = False' in live_source)
    live_tree = ast.parse(live_source)
    check('the live receiver calls no send method',
          attribute_calls(live_tree, 'send') == 0)
    check('the live receiver has no transmit function',
          not [name for name in function_names(live_tree)
               if 'transmit' in name])
    return checker.finish()


if __name__ == '__main__':
    sys.exit(main())
