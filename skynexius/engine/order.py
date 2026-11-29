"""Landing order with pairwise confidence, from ETA distributions.

A rank is only meaningful with a confidence attached: two aircraft predicted 8
seconds apart with 20-second uncertainties do not have a landing order, they
have a coin toss. So the order is computed by Monte-Carlo:

1. draw each ETA from Normal(mean, sigma) - ``mc_draws`` draws per aircraft;
2. sort every draw to get a rank distribution;
3. report the mean-ETA order, the probability that each aircraft lands exactly
   at its predicted rank, and P(A lands before B) for every pair.

The generator is re-seeded from the run seed on every update, so the same
inputs always produce the same numbers: a saved run is reproducible. Correlated
errors (a shared wind forecast error) are *not* modelled yet; the ETA sigmas
from the predictor already include a path term, and the missing correlation
makes the confidence optimistic - documented in ``docs/ASSUMPTIONS.md``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import config as cfg
from .types import DEPARTURE, PairConfidence, OrderEntry, Track


@dataclass(frozen=True)
class OrderResult:
    """Order, pairwise probabilities and stability of one update."""

    entries: tuple[OrderEntry, ...] = ()
    pairs: tuple[PairConfidence, ...] = ()
    #: Probability that the whole predicted order is exactly right.
    exact_probability: float = 0.0
    #: Ordered pairs whose relative order changed since the previous update.
    flips: int = 0

    def probability(self, a: str, b: str) -> float | None:
        """P(A lands before B), or ``None`` when the pair is not tracked."""
        for pair in self.pairs:
            if pair.a == a and pair.b == b:
                return pair.p_a_before_b
            if pair.a == b and pair.b == a:
                return 1.0 - pair.p_a_before_b
        return None


class OrderModel:
    """Turns per-track ETA distributions into a ranked order."""

    def __init__(self, seed: int = 0,
                 settings: cfg.EngineSettings | None = None) -> None:
        self.seed = int(seed)
        self.settings = settings or cfg.EngineSettings()
        self._previous_order: list[str] = []

    def reset(self) -> None:
        self._previous_order = []

    def rank(self, tracks: list[Track]) -> OrderResult:
        """Rank the tracks that have a predicted threshold time."""
        usable = [track for track in tracks
                  if track.eta_s is not None and track.eta_sigma_s is not None
                  and track.leg != DEPARTURE]
        if not usable:
            self._previous_order = []
            return OrderResult()
        # Defensive: one entry per callsign, whatever an upstream source did.
        # The engine guarantees unique callsigns in the order; a duplicate here
        # would also create a meaningless P(A before A) pair.
        seen: set[str] = set()
        unique: list[Track] = []
        for track in usable:
            key = track.callsign.upper()
            if key in seen:
                continue
            seen.add(key)
            unique.append(track)
        usable = unique
        usable.sort(key=lambda track: track.eta_s)
        usable = usable[:self.settings.max_order_aircraft]
        means = np.array([track.eta_s for track in usable], dtype=float)
        sigmas = np.array([max(track.eta_sigma_s, 1e-3) for track in usable],
                          dtype=float)
        draws = self.settings.mc_draws
        rng = np.random.default_rng(self.seed)
        samples = rng.normal(means[:, None], sigmas[:, None],
                             size=(len(usable), draws))
        slot_order = np.argsort(samples, axis=0)
        ranks = np.empty_like(slot_order)
        for slot in range(len(usable)):
            ranks[slot_order[slot], np.arange(draws)] = slot

        predicted = list(np.argsort(means))
        rank_of = {index: position for position, index in enumerate(predicted)}
        entries = tuple(
            OrderEntry(
                rank=rank_of[index] + 1,
                track_id=usable[index].track_id,
                callsign=usable[index].callsign,
                eta_s=float(means[index]),
                eta_sigma_s=float(sigmas[index]),
                confidence=float(np.mean(ranks[index] == rank_of[index])),
            )
            for index in predicted)

        pairs = []
        for i in range(len(usable)):
            for j in range(i + 1, len(usable)):
                p = float(np.mean(samples[i] < samples[j]))
                pairs.append(PairConfidence(usable[i].callsign,
                                            usable[j].callsign, p))

        exact = float(np.mean(np.all(
            ranks == np.array([rank_of[index] for index in range(len(usable))])[:, None],
            axis=0)))
        current = [entry.callsign for entry in entries]
        flips = self._flips(current)
        self._previous_order = current
        return OrderResult(entries=entries, pairs=tuple(pairs),
                           exact_probability=exact, flips=flips)

    def _flips(self, current: list[str]) -> int:
        """Pairs whose relative order changed since the previous update."""
        common = set(current) & set(self._previous_order)
        if len(common) < 2:
            return 0
        before = [name for name in self._previous_order if name in common]
        now = [name for name in current if name in common]
        return kendall_distance(before, now)


def changed_pairs(before: list[str], after: list[str]) -> set[tuple[str, str]]:
    """Unordered pairs of aircraft whose relative order differs.

    One adjacent swap is one pair, which is what "order change" means. The pair
    is unordered so that an alert (which names two aircraft) can be matched
    against it directly; comparing *directed* pair sets would count every swap
    twice and halve recall.
    """
    common = [name for name in after if name in before]
    rank_before = {name: index for index, name in enumerate(before)}
    changed: set[tuple[str, str]] = set()
    for i in range(len(common)):
        for j in range(i + 1, len(common)):
            if rank_before[common[i]] > rank_before[common[j]]:
                changed.add(tuple(sorted((common[i], common[j]))))
    return changed


def kendall_distance(before: list[str], after: list[str]) -> int:
    """Number of pairs whose relative order changed (Kendall tau distance)."""
    return len(changed_pairs(before, after))
