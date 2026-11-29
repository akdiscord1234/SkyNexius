"""Advisory text, generated from fixed templates and nothing else.

Two rules, both testable:

1. **Templates only.** Every advisory is one of the strings in
   :data:`TEMPLATES` with numbers and callsigns substituted. No model, no
   language generator, no free-form text.
2. **Information only.** 47 CFR 87.213(c) and the project's own rule forbid
   instructions. :data:`FORBIDDEN` lists the phrases an advisory may never
   contain, and :func:`guard` checks any text against them.
   ``tests/test_advisories.py`` generates thousands of advisories and asserts
   none of them contains any forbidden phrase.

The wording is deliberately flat: "predicted number 2 behind N456", not
"follow the Bonanza". The pilot in command decides everything.
"""

from __future__ import annotations

import re

from . import config as cfg
from .types import INFO, Advisory, Breakdown, OrderEntry

#: Substrings that must never appear in advisory or alert text. This is the
#: list required by the project specification, verbatim.
FORBIDDEN = ('cleared', 'follow', 'extend', 'number one', 'you must', 'hold',
             'turn')

TEMPLATES = {
    'order': '{acid}: predicted number {rank} to land',
    'order_behind': '{acid}: predicted number {rank} behind {leader}',
    'spacing': ('{acid}: traffic advisory, {leader} ahead, predicted gap '
                '{gap:.0f} seconds'),
    'order_change': ('{acid}: traffic advisory, order with {other} may '
                     'change, probability {probability:.2f}'),
    'runway': ('{acid}: traffic advisory, runway occupied, predicted arrival '
               'in {gap:.0f} seconds'),
    'report': ('{acid}: traffic advisory, radio reported {hint}, track shows '
               '{leg}'),
    'ghost': 'Traffic advisory: {leg} traffic reported, position uncertain',
}

#: Advisory kind produced by each breakdown kind.
BREAKDOWN_ADVISORY = {
    'spacing': 'spacing',
    'order': 'order_change',
    'runway': 'runway',
    'report': 'report',
}

#: Severity of a plain order advisory.
ORDER_SEVERITY = INFO


def guard(text: str) -> list[str]:
    """Return every forbidden phrase contained in ``text`` (case-insensitive)."""
    lowered = (text or '').lower()
    return [phrase for phrase in FORBIDDEN if phrase in lowered]


def safe_token(value) -> str:
    """Make a callsign or leg name safe to insert into an advisory.

    Callsigns come from the outside world (a receiver, a dataset, a simulated
    pilot). Keeping only A-Z, 0-9 and '-' stops punctuation injection, and
    stripping the forbidden phrases means a callsign such as ``N1TURN`` can
    never make an advisory contain the word ``turn``.
    """
    token = re.sub(r'[^A-Z0-9\-]', '', str(value).upper())
    for phrase in FORBIDDEN:
        token = re.sub(re.escape(phrase), '', token, flags=re.IGNORECASE)
        token = re.sub(re.escape(phrase.replace(' ', '')), '', token,
                       flags=re.IGNORECASE)
    return token or 'ACFT'


def build(kind: str, t_s: float, **fields) -> Advisory:
    """Build one advisory from its template; unknown kinds raise."""
    if kind not in TEMPLATES:
        raise KeyError(f'unknown advisory template {kind!r}')
    safe = dict(fields)
    for name in ('acid', 'leader', 'other', 'hint', 'leg'):
        if name in safe:
            safe[name] = safe_token(safe[name])
    text = TEMPLATES[kind].format(**safe)
    hits = guard(text)
    if hits:
        raise ValueError(f'template {kind!r} produced forbidden text {hits}: '
                         f'{text!r}')
    other = safe.get('leader', safe.get('other', ''))
    return Advisory(
        advisory_id=f'{kind}|{safe.get("acid", "")}|{other}',
        kind=kind, aircraft=str(safe.get('acid', '')),
        text=text, severity=str(safe.get('severity', INFO)), t_s=t_s,
        template=TEMPLATES[kind])


def advisories_for(entries: tuple[OrderEntry, ...],
                   breakdowns: tuple[Breakdown, ...], t_s: float,
                   settings: cfg.EngineSettings) -> tuple[Advisory, ...]:
    """Order advisories for the first aircraft plus one per breakdown."""
    result: list[Advisory] = []
    for entry in entries[:settings.advisory_limit]:
        if entry.rank == 1:
            result.append(build('order', t_s, acid=entry.callsign,
                                rank=entry.rank, severity=ORDER_SEVERITY))
        else:
            ahead = entries[entry.rank - 2].callsign
            result.append(build('order_behind', t_s, acid=entry.callsign,
                                rank=entry.rank, leader=ahead,
                                severity=ORDER_SEVERITY))
    for breakdown in breakdowns:
        kind = BREAKDOWN_ADVISORY.get(breakdown.kind)
        if kind is None:
            continue
        fields: dict = {'acid': breakdown.aircraft[0],
                        'severity': breakdown.severity}
        if breakdown.kind == 'spacing':
            fields.update(leader=breakdown.aircraft[1],
                          gap=breakdown.gap_s or 0.0)
        elif breakdown.kind == 'order':
            fields.update(other=breakdown.aircraft[1],
                          probability=breakdown.probability or 0.0)
        elif breakdown.kind == 'runway':
            fields.update(gap=breakdown.gap_s or 0.0)
        elif breakdown.kind == 'report':
            fields.update(hint=breakdown.hint or 'a leg',
                          leg=breakdown.observed_leg or 'another')
        result.append(build(kind, t_s, **fields))
    return tuple(result)
