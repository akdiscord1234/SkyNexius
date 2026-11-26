"""SkyNexius advisories: predicted landing order and order-conflict warnings.

This is the invention's output, and it is deliberately built on the *belief* a
pilot already has (radio, ADS-B, eyes) rather than on surveillance the field does
not have. Two advisories are produced per aircraft:

* **ORDER** - "you are number N to land", from the predicted threshold crossing
  times of the contacts this pilot knows about,
* **CONFLICT** - "your predicted landing is within X s of the aircraft ahead",
  the early warning that the landing order is breaking down.

A pilot that receives the conflict warning extends the downwind instead of
turning base into a gap that will close. That is the behaviour Condition B adds.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Advisory kinds.
ORDER = 'ORDER'
CONFLICT = 'CONFLICT'


@dataclass
class Advisory:
    """One advisory message to one aircraft.

    ``reason`` carries the *why* the pilot needs: the type and leg of the
    traffic ahead, how much faster it is, and the predicted gap. That is what
    turns "you are number two" into an early warning the pilot can act on.
    """
    acid: str
    kind: str
    rank: int
    gap_s: float | None
    message: str
    t: float = 0.0
    leader: str | None = None
    closing_kt: float | None = None
    reason: str = ''

    def as_dict(self) -> dict:
        return {'acid': self.acid, 'kind': self.kind, 'rank': self.rank,
                'gap_s': None if self.gap_s is None else round(self.gap_s, 1),
                'message': self.message, 't': round(self.t, 1),
                'leader': self.leader,
                'closing_kt': (None if self.closing_kt is None
                               else round(self.closing_kt, 1)),
                'reason': self.reason}


class Advisor:
    """Predicted order and conflict warnings from a pilot's belief.

    Arguments:
    - min_gap_s: required spacing at the threshold [s]
    - warn_margin_s: the warning fires this much before the spacing is actually
      violated, giving the pilot time to act [s]
    """

    def __init__(self, min_gap_s: float = 60.0,
                 warn_margin_s: float = 15.0) -> None:
        self.min_gap_s = min_gap_s
        self.warn_margin_s = warn_margin_s
        self.issued = 0
        self.order_advisories = 0
        self.conflict_warnings = 0

    def advise(self, now: float, acid: str, own_distance_nm: float,
               speed_kt: float, belief, decay_s: float) -> Advisory:
        """Build the advisory for one aircraft from its current belief."""
        speed = max(speed_kt, 40.0)
        own_eta = now + own_distance_nm / speed * 3600.0

        # Contacts that matter, with their own speed when the belief has one
        ahead: list[tuple[float, object]] = []
        for contact in belief.active(now, decay_s):
            if contact.acid == acid or contact.distance_nm is None:
                continue
            if contact.leg not in ('FINAL', 'BASE'):
                continue
            contact_speed = max(getattr(contact, 'speed_kt', None) or speed, 40.0)
            eta = now + contact.distance_nm / contact_speed * 3600.0
            if eta < own_eta:
                ahead.append((eta, contact))
        ahead.sort(key=lambda item: item[0])

        rank = len(ahead) + 1
        leader = ahead[0][1] if ahead else None
        gap = (own_eta - ahead[0][0]) if ahead else None

        closing = None
        reason = ''
        if leader is not None:
            contact_speed = getattr(leader, 'speed_kt', None)
            if contact_speed is not None:
                closing = speed - contact_speed
            kind = getattr(leader, 'aircraft_type', '') or 'traffic'
            leg = (getattr(leader, 'leg', '') or '').lower()
            parts = [f'{kind} {leg}'.strip()]
            if closing is not None:
                parts.append(f'{closing:.0f} kt faster')
            if gap is not None:
                parts.append(f'predicted gap {gap:.0f} s')
            reason = ', '.join(parts)

        self.issued += 1
        if gap is not None and gap < self.min_gap_s + self.warn_margin_s:
            self.conflict_warnings += 1
            return Advisory(
                acid, CONFLICT, rank, gap,
                f'{acid}: predicted {gap:.0f} s behind {leader.acid}, '
                f'number {rank} to land', now, leader.acid, closing, reason)

        self.order_advisories += 1
        message = f'{acid}: number {rank} to land'
        if leader is not None:
            message = f'{acid}: predicted number {rank} behind {leader.acid}'
        return Advisory(acid, ORDER, rank, gap, message, now,
                        leader.acid if leader is not None else None,
                        closing, reason)

    def describe(self) -> dict:
        return {'issued': self.issued,
                'order': self.order_advisories,
                'conflicts_warned': self.conflict_warnings}
