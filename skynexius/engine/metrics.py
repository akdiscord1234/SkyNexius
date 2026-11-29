"""Scoring of a completed run against observed landings.

Ground truth lives here and nowhere else. It is derived from the same
trajectory file the engine replayed, but only *after* the run: the engine never
receives it and the metrics module is not imported by the pipeline.

Definitions (all agreed for the experiment):

* landing-order accuracy - fraction of evaluated updates whose predicted order
  equals the observed landing order;
* Kendall's tau - mean rank correlation between predicted and observed order;
* breakdown precision / recall - an alert is a pair of aircraft; the pairs that
  *actually* changed relative to the first prediction form the truth set;
* warning lead time - seconds between the first alert on a pair and the later
  landing of that pair;
* false alerts per hour - alerts with no corresponding order change;
* order flips per minute - adjacent swaps per minute of simulated time.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config as cfg
from . import geo
from .order import changed_pairs, kendall_distance
from .types import Snapshot


@dataclass(frozen=True)
class TruthView:
    """Observed landing times, derived from a dataset after the run."""

    landings: dict[str, float] = field(default_factory=dict)
    source: str = ''

    @property
    def order(self) -> list[str]:
        return [name for name, _ in
                sorted(self.landings.items(), key=lambda item: item[1])]


def landing_events(samples, geometry, settings: cfg.EngineSettings) -> dict[str, float]:
    """First time each aircraft is at the threshold, low enough to have landed.

    ``samples`` are :class:`skynexius.sources.trajair.Sample` records (or any
    object with the same fields). TrajAir does not label landings, so the
    touchdown is inferred exactly as the dataset itself allows: near the
    threshold and either on the ground or below the height limit.
    """
    landings: dict[str, float] = {}
    radius_nm = settings.truth_radius_nm
    height_ft = settings.truth_height_ft
    for sample in sorted(samples, key=lambda item: item.time_s):
        name = sample.callsign
        if not name or name in landings:
            continue
        distance = geo.distance_nm(sample.lat, sample.lon,
                                   geometry.threshold_lat_deg,
                                   geometry.threshold_lon_deg)
        if distance > radius_nm:
            continue
        if sample.on_ground or sample.alt_ft <= (geometry.elevation_ft
                                                + height_ft):
            landings[name] = sample.time_s
    return landings


def kendall_tau(predicted: list[str], observed: list[str]) -> float:
    """Kendall's tau-a between two orderings of the same aircraft."""
    common = [name for name in predicted if name in observed]
    if len(common) < 2:
        return 1.0 if len(common) == 1 else 0.0
    rank = {name: index for index, name in enumerate(observed)}
    ordered = [rank[name] for name in common]
    concordant = discordant = 0
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            if ordered[i] < ordered[j]:
                concordant += 1
            elif ordered[i] > ordered[j]:
                discordant += 1
    total = concordant + discordant
    return 1.0 if total == 0 else (concordant - discordant) / total


@dataclass
class RunRecord:
    """What a finished run hands to the metrics (and to SQLite)."""

    frames: list[Snapshot] = field(default_factory=list)
    truth: TruthView | None = None
    settings: cfg.EngineSettings = field(default_factory=cfg.EngineSettings)
    seed: int = 0
    source_kind: str = ''
    source_name: str = ''
    dataset_path: str = ''
    dataset_hash: str = ''
    model: str = 'physics'
    notes: dict = field(default_factory=dict)


#: Breakdown kinds that assert something about a pair of aircraft.
PAIR_ALERT_KINDS = ('spacing', 'order')


def evaluate_run(run: RunRecord) -> dict:
    """Compute the agreement metrics of a finished run.

    Returns ``status='no_truth'`` when the run has no observed landings and
    ``status='no_order'`` when no update produced an order with at least two
    known aircraft. Neither case carries numbers: the UI must show
    "No data yet - run Model Testing" rather than a zero.
    """
    truth = run.truth
    if truth is None or len(truth.landings) < 2:
        return {'status': 'no_truth', 'landings': 0,
                'frames_total': len(run.frames),
                'source': run.source_kind, 'seed': run.seed}

    truth_order = truth.order
    names = set(truth_order)
    evaluated = exact_hits = common_hits = 0
    taus: list[float] = []
    flips = 0
    previous: list[str] | None = None
    first_order: list[str] | None = None
    for frame in run.frames:
        # Defensive de-duplication: an order must never repeat a callsign.
        predicted = list(dict.fromkeys(entry.callsign for entry in frame.order
                                       if entry.callsign in names))
        if len(predicted) < 2:
            continue
        evaluated += 1
        observed = [name for name in truth_order if name in predicted]
        taus.append(kendall_tau(predicted, observed))
        if predicted == observed:
            common_hits += 1
        if predicted == truth_order:
            exact_hits += 1
        if first_order is None:
            first_order = predicted
        if previous is not None:
            flips += kendall_distance(previous, predicted)
        previous = predicted
    if evaluated == 0:
        return {'status': 'no_order', 'landings': len(truth.landings),
                'frames_total': len(run.frames), 'source': run.source_kind,
                'seed': run.seed}

    actual_pairs = changed_pairs(first_order or [], truth_order)
    alert_pairs: set[tuple[str, str]] = set()
    first_alert_s: dict[tuple[str, str], float] = {}
    non_pair_alerts = 0
    for frame in run.frames:
        for breakdown in frame.breakdowns:
            if breakdown.kind in PAIR_ALERT_KINDS and len(breakdown.aircraft) >= 2:
                pair = tuple(sorted(breakdown.aircraft[:2]))
                alert_pairs.add(pair)
                first_alert_s.setdefault(pair, frame.t_s)
            else:
                non_pair_alerts += 1
    hits = alert_pairs & actual_pairs
    lead_times = []
    for pair in hits:
        landing_s = max(truth.landings.get(pair[0], 0.0),
                        truth.landings.get(pair[1], 0.0))
        lead_times.append(max(0.0, landing_s - first_alert_s.get(pair, 0.0)))
    times = [frame.t_s for frame in run.frames]
    duration_s = max(1.0, max(times) - min(times)) if times else 1.0
    hours = duration_s / 3600.0
    alerts = len(alert_pairs)
    return {
        'status': 'ok',
        'aircraft': len(truth_order),
        'observed_order': truth_order,
        'frames': evaluated,
        'frames_total': len(run.frames),
        'hours': round(hours, 3),
        'landing_order_accuracy': round(exact_hits / evaluated, 3),
        'landing_order_accuracy_common': round(common_hits / evaluated, 3),
        'kendall_tau': round(sum(taus) / len(taus), 3) if taus else None,
        'breakdown_precision': round(len(hits) / alerts, 3) if alerts else None,
        'breakdown_recall': (round(len(hits) / len(actual_pairs), 3)
                             if actual_pairs else None),
        'warning_lead_time_s': (round(sum(lead_times) / len(lead_times), 1)
                                if lead_times else None),
        'false_alerts_per_hour': round(len(alert_pairs - actual_pairs) / hours, 2),
        'non_pair_alerts_per_hour': round(non_pair_alerts / hours, 2),
        'order_flips_per_minute': round(flips / (duration_s / 60.0), 2),
        'alerts': alerts,
        'source': run.source_kind,
        'source_name': run.source_name,
        'dataset_hash': run.dataset_hash,
        'seed': run.seed,
    }
