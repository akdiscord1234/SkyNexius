"""TrajAir: measuring SkyNexius against a real non-towered terminal dataset.

The TrajAir dataset (Patrizi et al., 2022, *Predicting Like A Pilot*) records
111 days of ADS-B and METAR data over a non-towered airfield. It carries
trajectories, not landing-order decisions, so the *observed* order has to be
derived from the trajectories before anything can be compared.

This module derives that order and computes the five metrics agreed for the
experiment:

* landing-order accuracy  - fraction of sampled times where the predicted order
  equals the observed order;
* Kendall's tau           - rank correlation between predicted and observed;
* warning lead time       - seconds between the first correct order-swap alert
  and the landing that the swap affected;
* order-swap precision and recall - how well the alerts match the order changes
  that actually happened;
* false alerts per hour   - alerts with no corresponding order change.

Evaluations are split by whole day (``split_by_day``) so that observations from
the same flight never appear on both sides of an evaluation.

No BlueSky imports: the module runs on a CSV and is unit-testable.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from . import config as cfg

#: Column aliases accepted when reading a trajectory file. TrajAir and the
#: project's own trace format differ, so the loader is deliberately tolerant.
ALIASES = {
    'time_s': ('time_s', 'time', 'timestamp', 'Time', 'epoch', 'seconds'),
    'callsign': ('callsign', 'Callsign', 'icao24', 'aircraft', 'Aircraft'),
    'lat': ('lat', 'latitude', 'Latitude', 'Lat'),
    'lon': ('lon', 'longitude', 'Longitude', 'Lon', 'lng'),
    'alt_ft': ('alt_ft', 'alt', 'altitude', 'Altitude', 'baroaltitude',
               'geoaltitude'),
    'gs_kt': ('gs_kt', 'groundspeed', 'velocity', 'spd', 'speed'),
    'on_ground': ('on_ground', 'onground', 'OnGround', 'ground'),
}

#: A sample counts as "landed" when it is this close to the threshold ...
LANDING_RADIUS_NM = 1.0
#: ... and this low (or explicitly on the ground).
LANDING_ALT_FT = 200.0


@dataclass(frozen=True)
class Sample:
    """One trajectory sample."""
    time_s: float
    callsign: str
    lat: float
    lon: float
    alt_ft: float
    gs_kt: float
    on_ground: bool


def _pick(row: dict, field: str) -> str | None:
    """Return the first column of ``row`` that matches ``field``."""
    for name in ALIASES[field]:
        if name in row and row[name] not in ('', None):
            return row[name]
    return None


def load_trajectories(path: str | Path) -> list[Sample]:
    """Read a trajectory file into :class:`Sample` records.

    Accepts the TrajAir CSV layout and the project's own ADS-B trace layout.
    Raises ``ValueError`` when a required column is missing.
    """
    samples: list[Sample] = []
    with Path(path).open('r', newline='', encoding='utf-8') as handle:
        lines = (line for line in handle if not line.lstrip().startswith('#'))
        reader = csv.DictReader(lines)
        for row in reader:
            try:
                time_s = float(_pick(row, 'time_s'))
                callsign = str(_pick(row, 'callsign') or '').strip()
                lat = float(_pick(row, 'lat'))
                lon = float(_pick(row, 'lon'))
                alt = float(_pick(row, 'alt_ft') or 0.0)
                gs = float(_pick(row, 'gs_kt') or 0.0)
            except (TypeError, ValueError):
                continue
            ground = str(_pick(row, 'on_ground') or '').lower()
            samples.append(Sample(time_s, callsign, lat, lon, alt, gs,
                                  ground in ('1', 'true', 'yes')))
    if not samples:
        raise ValueError(f'no usable trajectory rows in {path}')
    return samples


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points [nm]."""
    import math
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2.0) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2.0) ** 2)
    return 2.0 * 3440.065 * math.asin(min(1.0, a ** 0.5))


def split_by_day(samples: list[Sample]) -> dict[int, list[Sample]]:
    """Group samples by whole day, so no flight leaks across the split."""
    days: dict[int, list[Sample]] = {}
    for sample in samples:
        days.setdefault(int(sample.time_s // 86400.0), []).append(sample)
    return days


def resolve_threshold(airport: str | None = None,
                      runway: str | None = None) -> tuple[float, float, float]:
    """Threshold of the evaluated runway, from the project airport table."""
    return cfg.runway_threshold(None, airport or cfg.airport(), runway)


def landing_events(samples: list[Sample], threshold: tuple[float, float, float],
                   radius_nm: float = LANDING_RADIUS_NM,
                   landing_alt_ft: float = LANDING_ALT_FT,
                   elevation_ft: float | None = None) -> dict[str, float]:
    """First time each aircraft is at the threshold, low enough to have landed.

    This is the derived ground truth: TrajAir does not label landings, so the
    touchdown is inferred from the trajectory. Returns ``{callsign: time_s}``.
    """
    lat, lon = threshold[0], threshold[1]
    if elevation_ft is None:
        elevation_ft = cfg.airport_info().get('elevation_ft', 0.0)
    landings: dict[str, float] = {}
    for sample in sorted(samples, key=lambda item: item.time_s):
        if not sample.callsign or sample.callsign in landings:
            continue
        if distance_nm(sample.lat, sample.lon, lat, lon) > radius_nm:
            continue
        if sample.on_ground or sample.alt_ft <= elevation_ft + landing_alt_ft:
            landings[sample.callsign] = sample.time_s
    return landings


def observed_order(landings: dict[str, float]) -> list[str]:
    """The order the aircraft actually landed in."""
    return [callsign for callsign, _ in
            sorted(landings.items(), key=lambda item: item[1])]


def predicted_order(samples: list[Sample], time_s: float,
                    threshold: tuple[float, float, float],
                    callsigns: list[str] | None = None,
                    min_gs_kt: float = 20.0) -> list[str]:
    """Order the aircraft would land in, from their state at ``time_s``.

    The SkyNexius predictor: ETA = distance to the threshold / groundspeed. It
    is the same rule the advisor uses, so the evaluation measures the method
    that is actually in the product.
    """
    latest: dict[str, Sample] = {}
    for sample in samples:
        if sample.time_s > time_s:
            break
        if sample.callsign:
            latest[sample.callsign] = sample
    wanted = set(callsigns) if callsigns else None
    etas: list[tuple[float, str]] = []
    for callsign, sample in latest.items():
        if wanted is not None and callsign not in wanted:
            continue
        if sample.on_ground or sample.gs_kt < min_gs_kt:
            continue
        distance = distance_nm(sample.lat, sample.lon, threshold[0], threshold[1])
        etas.append((time_s + distance / sample.gs_kt * 3600.0, callsign))
    etas.sort()
    return [callsign for _, callsign in etas]


def kendall_tau(predicted: list[str], observed: list[str]) -> float:
    """Kendall's tau-a between two orderings of the same aircraft.

    ``1.0`` means the predicted order is exactly the observed order, ``-1.0``
    the exact reverse. Pairs that are not in both lists are ignored.
    """
    common = [callsign for callsign in predicted if callsign in observed]
    if len(common) < 2:
        return 1.0 if len(common) == 1 else 0.0
    rank = {callsign: index for index, callsign in enumerate(observed)}
    ordered = [rank[callsign] for callsign in common]
    concordant = discordant = 0
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            if ordered[i] < ordered[j]:
                concordant += 1
            elif ordered[i] > ordered[j]:
                discordant += 1
    total = concordant + discordant
    return 1.0 if total == 0 else (concordant - discordant) / total


def _pairs(order: list[str]) -> set[tuple[str, str]]:
    """Every ordered pair of callsigns in an ordering."""
    return {(order[i], order[j])
            for i in range(len(order)) for j in range(i + 1, len(order))}


def evaluate_day(samples: list[Sample], threshold: tuple[float, float, float],
                 sample_s: float = 30.0,
                 radius_nm: float = LANDING_RADIUS_NM,
                 landing_alt_ft: float = LANDING_ALT_FT,
                 elevation_ft: float | None = None) -> dict:
    """The five metrics for one day (or one scenario) of trajectories."""
    landings = landing_events(samples, threshold, radius_nm, landing_alt_ft,
                              elevation_ft)
    truth = observed_order(landings)
    if len(truth) < 2:
        return {'aircraft': len(truth), 'samples': 0, 'landings': len(truth),
                'landing_order_accuracy': None, 'kendall_tau': None,
                'warning_lead_time_s': None, 'swap_precision': None,
                'swap_recall': None, 'false_alerts_per_hour': None,
                'hours': 0.0, 'observed_order': truth}

    times = [sample.time_s for sample in samples]
    start, end = min(times), max(times)
    hours = max((end - start) / 3600.0, 1e-6)

    correct = 0
    taus: list[float] = []
    alerts: set[tuple[str, str]] = set()
    first_alert: dict[tuple[str, str], float] = {}
    previous: list[str] | None = None
    first_prediction: list[str] | None = None
    steps = 0
    time_s = start
    while time_s <= end:
        order = predicted_order(samples, time_s, threshold, truth)
        if len(order) >= 2:
            steps += 1
            if order == truth:
                correct += 1
            taus.append(kendall_tau(order, truth))
            if first_prediction is None:
                first_prediction = order
            if previous is not None:
                for pair in _pairs(previous) ^ _pairs(order):
                    alerts.add(pair)
                    first_alert.setdefault(pair, time_s)
            previous = order
        time_s += sample_s

    # The order changes that actually happened: pairs whose order in the first
    # prediction differs from the observed landing order.
    actual: set[tuple[str, str]] = set()
    if first_prediction:
        actual = _pairs(first_prediction) ^ _pairs(truth)
    hits = alerts & actual
    false_alerts = alerts - actual

    lead_times: list[float] = []
    for pair in hits:
        landing = max(landings.get(pair[0], end), landings.get(pair[1], end))
        lead_times.append(max(0.0, landing - first_alert.get(pair, end)))

    return {
        'aircraft': len(truth),
        'samples': steps,
        'landings': len(truth),
        'landing_order_accuracy': round(correct / steps, 3) if steps else None,
        'kendall_tau': round(sum(taus) / len(taus), 3) if taus else None,
        'warning_lead_time_s': (round(sum(lead_times) / len(lead_times), 1)
                                if lead_times else None),
        'swap_precision': round(len(hits) / len(alerts), 3) if alerts else None,
        'swap_recall': round(len(hits) / len(actual), 3) if actual else None,
        'false_alerts_per_hour': round(len(false_alerts) / hours, 2),
        'hours': round(hours, 2),
        'observed_order': truth,
    }


def evaluate_dataset(path: str | Path, airport: str | None = None,
                     runway: str | None = None, by_day: bool = True,
                     **kwargs) -> dict:
    """Evaluate a whole trajectory file, split by day when asked.

    ``by_day`` is the default because the alternative -- splitting individual
    trajectory points at random -- leaks the same flight into both sides of the
    comparison.
    """
    samples = load_trajectories(path)
    threshold = resolve_threshold(airport, runway)
    info = cfg.airport_info(airport or cfg.airport())
    elevation = info.get('elevation_ft', 0.0)
    groups = split_by_day(samples) if by_day else {0: samples}
    days = {day: evaluate_day(group, threshold, elevation_ft=elevation,
                              **kwargs)
            for day, group in groups.items()}
    scored = [result for result in days.values()
              if result.get('landing_order_accuracy') is not None]
    summary: dict = {'file': str(path), 'airport': airport or cfg.airport(),
                     'runway': runway or cfg.default_runway(),
                     'days': len(days), 'evaluated_days': len(scored),
                     'split_by_day': by_day, 'per_day': days}
    for key in ('landing_order_accuracy', 'kendall_tau',
                'warning_lead_time_s', 'swap_precision', 'swap_recall',
                'false_alerts_per_hour'):
        values = [result[key] for result in scored
                  if result.get(key) is not None]
        summary[key] = round(sum(values) / len(values), 3) if values else None
    return summary
