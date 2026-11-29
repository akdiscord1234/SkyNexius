"""Advisory-language guard: fixed templates, no instruction words, ever.

This is the test the project specification asks for: generate a large number of
advisories across every template and every plausible parameter, and assert that
none of them contains ``cleared``, ``follow``, ``extend``, ``number one``,
``you must``, ``hold`` or ``turn``.

Run:  python tests/test_advisories.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import Checker                                     # noqa: E402
from skynexius.engine import advisories                        # noqa: E402
from skynexius.engine import config as cfg                      # noqa: E402
from skynexius.engine.types import (CAUTION, FINAL, INFO,       # noqa: E402
                                    WARNING, Advisory, Breakdown, OrderEntry)

EXPECTED_FORBIDDEN = ('cleared', 'follow', 'extend', 'number one', 'you must',
                      'hold', 'turn')
SETTINGS = cfg.EngineSettings()


def main() -> int:
    checker = Checker('ADVISORY LANGUAGE')
    check = checker.check

    check('the forbidden list matches the specification exactly',
          advisories.FORBIDDEN == EXPECTED_FORBIDDEN,
          f'-> {advisories.FORBIDDEN}')

    generated: list[str] = []
    for template_kind, template in advisories.TEMPLATES.items():
        check(f'template {template_kind!r} contains no forbidden word on its own',
              not advisories.guard(template), f'-> {advisories.guard(template)}')

    identifiers = ['N1', 'N571AB', 'SKY01', 'N824CD']
    for rank in range(1, 11):
        for acid in identifiers:
            if rank == 1:
                generated.append(advisories.build(
                    'order', 0.0, acid=acid, rank=rank,
                    severity=INFO).text)
            else:
                generated.append(advisories.build(
                    'order_behind', 0.0, acid=acid, rank=rank,
                    leader=identifiers[0], severity=INFO).text)
    for gap in (0, 1, 15, 59, 60, 61, 120):
        generated.append(advisories.build(
            'spacing', 0.0, acid='N2', leader='N1', gap=gap,
            severity=WARNING).text)
    for probability in (0.0, 0.25, 0.5, 0.74, 1.0):
        generated.append(advisories.build(
            'order_change', 0.0, acid='N2', other='N1',
            probability=probability, severity=CAUTION).text)
    for seconds in (0, 5, 30, 60):
        generated.append(advisories.build(
            'runway', 0.0, acid='N3', gap=seconds, severity=WARNING).text)
    for hint, leg in (('DOWNWIND', 'FINAL'), ('BASE', 'DOWNWIND'),
                      ('ENTRY', 'BASE')):
        generated.append(advisories.build(
            'report', 0.0, acid='N4', hint=hint, leg=leg,
            severity=CAUTION).text)
    for leg in ('ENTRY', 'DOWNWIND', 'BASE', 'FINAL'):
        generated.append(advisories.build(
            'ghost', 0.0, leg=leg).text)

    offenders = [(text, advisories.guard(text)) for text in generated
                 if advisories.guard(text)]
    check(f'none of {len(generated)} generated advisories contains a forbidden '
          f'phrase', not offenders, f'-> {offenders[:3]}')
    check('every advisory is non-empty', all(text.strip() for text in generated))

    # A hostile callsign must not be able to inject a forbidden word.
    hostile = advisories.build('order', 0.0, acid='N1TURN', rank=1,
                               severity=INFO)
    check('a hostile callsign is neutralised',
          not advisories.guard(hostile.text), f'-> {hostile.text!r}')
    check('the neutralised callsign keeps its readable shape',
          hostile.text.startswith('N1'), f'-> {hostile.text!r}')

    check('an unknown template raises', _raises(KeyError, advisories.build,
                                                'nope', 0.0))

    entries = tuple(OrderEntry(rank=index + 1, track_id=name, callsign=name,
                               eta_s=100.0 + index * 70.0, eta_sigma_s=5.0,
                               confidence=0.9)
                    for index, name in enumerate(['N1', 'N2', 'N3']))
    breakdowns = (
        Breakdown('spacing|N2|N1', 'spacing', WARNING, ('N2', 'N1'), 5.0,
                  gap_s=30.0),
        Breakdown('runway|N1', 'runway', WARNING, ('N1',), 5.0, gap_s=12.0),
        Breakdown('report|N3|BASE|FINAL', 'report', CAUTION, ('N3',), 5.0,
                  hint='BASE', observed_leg=FINAL),
    )
    built = advisories.advisories_for(entries, breakdowns, 5.0, SETTINGS)
    check('order advisories are produced for the leading aircraft',
          sum(1 for a in built if a.kind in ('order', 'order_behind')) == 3)
    check('one advisory is produced per breakdown',
          sum(1 for a in built if a.kind not in ('order', 'order_behind')) == 3)
    check('all pipeline advisories pass the guard',
          not [a for a in built if advisories.guard(a.text)])
    check('advisory ids are unique inside one update',
          len({a.advisory_id for a in built}) == len(built),
          f'-> {[a.advisory_id for a in built]}')
    return checker.finish()


def _raises(exception, function, *args, **kwargs) -> bool:
    """True when ``function`` raises ``exception``."""
    try:
        function(*args, **kwargs)
    except exception:
        return True
    return False


if __name__ == '__main__':
    sys.exit(main())
