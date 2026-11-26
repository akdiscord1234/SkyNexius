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
    """One advisory message to one aircraft."""
    acid: str
    kind: str
    rank: int
    gap_s: float | None
    message: str
    t: float = 0.0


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

        traffic: list[tuple[str, float]] = []
        for contact in belief.active(now, decay_s):
            if contact.acid == acid or contact.distance_nm is None:
                continue
            if contact.leg not in ('FINAL', 'BASE'):
                continue
            traffic.append((contact.acid, now + contact.distance_nm / speed
                            * 3600.0))

        ahead = [(other, eta) for other, eta in traffic if eta < own_eta]
        rank = len(ahead) + 1
        gap = (own_eta - max(eta for _, eta in ahead)) if ahead else None

        self.issued += 1
        if gap is not None and gap < self.min_gap_s + self.warn_margin_s:
            self.conflict_warnings += 1
            nearest = min(ahead, key=lambda item: own_eta - item[1])
            return Advisory(acid, CONFLICT, rank, gap,
                            f'{acid}: predicted {gap:.0f} s behind {nearest[0]}, '
                            f'number {rank} to land', now)

        self.order_advisories += 1
        return Advisory(acid, ORDER, rank, gap,
                        f'{acid}: number {rank} to land', now)

    def describe(self) -> dict:
        return {'issued': self.issued,
                'order': self.order_advisories,
                'conflicts_warned': self.conflict_warnings}
