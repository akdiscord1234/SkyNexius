"""First-come-first-served **arrival** sequencing.

:class:`ArrivalSequencer` orders inbound aircraft strictly in the order in which
they enter the sequencing area and assigns each of them a landing slot on one
runway:

* the queue order is the order of arrival at the sequencing boundary (that is
  what "first come, first served" means here - no re-ordering is applied),
* every aircraft carries the estimated time at which it will reach the runway
  (ETA), and its slot is never earlier than that ETA,
* the slot is also never earlier than the wake-separation requirement with the
  aircraft landing in front of it - including an aircraft that was already
  released, whose wake category stays part of the sequence,
* the runway is blocked for :data:`RUNWAY_OCCUPANCY` seconds per landing.

Model assumptions (deliberately explicit - they must be validated separately for
the experiment instead of being hidden in the code):

* landing separation is distance based (:data:`ARRIVAL_SEPARATION_NM`) and is
  converted to time with the approach speed of the *follower*,
* a landing is recorded when the aircraft crosses the runway threshold.

The class is free of BlueSky imports so that it can be tested on its own.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

#: Time the runway is occupied by one landing [s].
RUNWAY_OCCUPANCY = 45.0

#: Default approach speed used to convert separation distances to time [kt].
APPROACH_SPEED_KT = 150.0

#: A clearance may be issued this many seconds before the slot [s]. The
#: aircraft then needs this time to fly the last part of the approach.
RELEASE_TOLERANCE = 12.0

#: Landing separation between leader and follower, in nautical miles.
ARRIVAL_SEPARATION_NM = {
    ('H', 'H'): 4.0,
    ('H', 'M'): 5.0,
    ('H', 'L'): 6.0,
    ('M', 'H'): 3.0,
    ('M', 'M'): 3.0,
    ('M', 'L'): 5.0,
    ('L', 'H'): 3.0,
    ('L', 'M'): 3.0,
    ('L', 'L'): 3.0,
}

#: Map aircraft types to a wake turbulence category.
WAKE_BY_TYPE = {
    'A320': 'M', 'A319': 'M', 'B737': 'M', 'B738': 'M', 'E190': 'M',
    'B744': 'H', 'B77W': 'H', 'A388': 'H',
    'C172': 'L', 'BE20': 'L',
}

QUEUED = 'QUEUED'
HOLDING = 'HOLDING'
METERING = 'METERING'
CLEARED = 'CLEARED'


def wake_category(actype: str) -> str:
    """Wake turbulence category of an aircraft type (default medium)."""
    return WAKE_BY_TYPE.get(actype.upper(), 'M')


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of a list of values (0.0 for an empty list)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(round(fraction * len(ordered) + 0.5))))
    return float(ordered[rank - 1])


@dataclass
class Arrival:
    """An inbound aircraft inside the sequencing area."""
    acid: str
    wake: str
    eta: float                      # estimated landing time, re-planned [s]
    joined: float                   # time it entered the sequencing area [s]
    #: ETA at the moment of joining: the landing time the aircraft would have
    #: made without any sequencing. Reference for the arrival delay metric.
    unimpeded_eta: float = 0.0
    slot: float = 0.0
    state: str = QUEUED
    holding_since: float | None = None
    holding_time: float = 0.0
    fuel_kg: float = 0.0
    #: Live aircraft state, refreshed by the simulation every cycle. Used by the
    #: rule-based sequencer to evaluate its IF-THEN rules.
    distance_nm: float = 0.0
    height_ft: float = 0.0
    speed_kt: float = 0.0

    def delay(self, slot: float | None = None) -> float:
        """Expected delay against the unimpeded ETA [s]."""
        return max(0.0, (self.slot if slot is None else slot) - self.eta)

    def as_dict(self) -> dict:
        return {'acid': self.acid, 'wake': self.wake,
                'eta': round(self.eta, 1), 'joined': round(self.joined, 1),
                'slot': round(self.slot, 1), 'delay': round(self.delay(), 1),
                'state': self.state, 'holding': round(self.holding_time, 1)}


@dataclass
class Slot:
    """A landing slot in the FCFS sequence."""
    acid: str
    wake: str
    eta: float
    joined: float
    slot_time: float
    delay: float
    state: str = QUEUED

    def as_dict(self) -> dict:
        return {'acid': self.acid, 'wake': self.wake,
                'eta': round(self.eta, 1), 'joined': round(self.joined, 1),
                'slot_time': round(self.slot_time, 1),
                'delay': round(self.delay, 1), 'state': self.state}


class ArrivalSequencer:
    """FCFS arrival queue for a single runway.

    Arguments:
    - runway: runway designator the queue belongs to
    - now: current simulation time [s]
    - approach_speed: approach speed used for the time based separation [kt]
    - occupancy: runway occupancy per landing [s]
    - separation_nm: leader/follower separation table [nm]
    """

    def __init__(self, runway: str = '27R', now: float = 0.0,
                 approach_speed: float = APPROACH_SPEED_KT,
                 occupancy: float = RUNWAY_OCCUPANCY,
                 separation_nm: dict | None = None) -> None:
        self.runway = runway
        self.approach_speed = approach_speed
        self.occupancy = occupancy
        self.separation_nm = dict(separation_nm or ARRIVAL_SEPARATION_NM)

        self.queue: list[Arrival] = []
        self.runway_free_at = now
        #: Wake category of the last *released* aircraft. Kept so that the
        #: separation requirement survives the release of that aircraft.
        self.last_wake = ''
        self.last_release_at: float | None = None

        self.landings: list[dict] = []
        self._released: dict[str, dict] = {}
        self._previous_order: list[str] = []

        self.sequence_changes = 0
        self.violations = 0
        self.uncleared = 0
        #: Go-arounds and order promotions, comparable across algorithms.
        self.go_arounds = 0
        self.promotions = 0
        self._last_landing_time: float | None = None
        self._last_landing_wake = ''
        self.processing_ms = 0.0

    # ------------------------------------------------------------------
    # Queue management
    # ------------------------------------------------------------------
    def join(self, acid: str, eta: float, wake: str = 'M',
             now: float = 0.0, distance_nm: float = 0.0,
             height_ft: float = 0.0, speed_kt: float = 0.0) -> int:
        """Add an arrival to the queue (FCFS) and return its position."""
        for arrival in self.queue:
            if arrival.acid == acid:
                arrival.eta = eta          # re-plan, but keep the FCFS position
                return self.position(acid)
        self.queue.append(Arrival(acid=acid, wake=wake.upper(), eta=eta,
                                  joined=now, unimpeded_eta=eta,
                                  distance_nm=distance_nm,
                                  height_ft=height_ft, speed_kt=speed_kt))
        return len(self.queue)

    def update_eta(self, acid: str, eta: float,
                   distance_nm: float | None = None,
                   height_ft: float | None = None,
                   speed_kt: float | None = None) -> bool:
        """Update the estimated landing time (and live state) of an arrival."""
        for arrival in self.queue:
            if arrival.acid == acid:
                arrival.eta = eta
                if distance_nm is not None:
                    arrival.distance_nm = distance_nm
                if height_ft is not None:
                    arrival.height_ft = height_ft
                if speed_kt is not None:
                    arrival.speed_kt = speed_kt
                return True
        return False

    def position(self, acid: str) -> int:
        """1-based position of an aircraft in the queue (0 when not queued)."""
        for index, arrival in enumerate(self.queue):
            if arrival.acid == acid:
                return index + 1
        return 0

    def remove(self, acid: str) -> bool:
        """Remove an arrival from the queue without recording a landing."""
        for index, arrival in enumerate(self.queue):
            if arrival.acid == acid:
                del self.queue[index]
                return True
        return False

    def first(self) -> Arrival | None:
        """The arrival that is first in line, or ``None``."""
        return self.queue[0] if self.queue else None

    def set_state(self, acid: str, state: str) -> None:
        """Update the operational state of a queued arrival."""
        for arrival in self.queue:
            if arrival.acid == acid:
                arrival.state = state
                return

    def start_holding(self, acid: str, now: float) -> bool:
        """Mark an arrival as holding from simulation time ``now``."""
        for arrival in self.queue:
            if arrival.acid == acid and arrival.holding_since is None:
                arrival.holding_since = now
                arrival.state = HOLDING
                return True
        return False

    def stop_holding(self, acid: str, now: float) -> float:
        """Stop the hold of an arrival; returns the duration [s]."""
        for arrival in self.queue:
            if arrival.acid == acid and arrival.holding_since is not None:
                duration = max(0.0, now - arrival.holding_since)
                arrival.holding_time += duration
                arrival.holding_since = None
                arrival.state = METERING
                return duration
        return 0.0

    def add_fuel(self, acid: str, kilograms: float) -> None:
        """Add the fuel burned by a queued arrival [kg]."""
        for arrival in self.queue:
            if arrival.acid == acid:
                arrival.fuel_kg += kilograms
                return

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------
    def separation(self, leader_wake: str, follower_wake: str) -> float:
        """Time based landing separation between a leader and a follower [s]."""
        distance = self.separation_nm.get((leader_wake, follower_wake), 3.0)
        return distance / self.approach_speed * 3600.0

    def sequence(self, now: float = 0.0) -> list[Slot]:
        """Compute the FCFS landing slot of every queued arrival.

        ``slot_time = max(eta, separation with the previous landing)``: a slot is
        never earlier than the aircraft can arrive, and never closer to its
        predecessor than the wake separation allows.
        """
        started = time.perf_counter()
        slots: list[Slot] = []

        ready = max(now, self.runway_free_at)
        previous_wake = self.last_wake
        previous_time = self.last_release_at

        for arrival in self.queue:
            slot_time = max(arrival.eta, ready)
            if previous_wake and previous_time is not None:
                slot_time = max(slot_time,
                                previous_time +
                                self.separation(previous_wake, arrival.wake))

            arrival.slot = slot_time
            slots.append(Slot(arrival.acid, arrival.wake, arrival.eta,
                              arrival.joined, slot_time,
                              arrival.delay(slot_time), arrival.state))
            previous_wake, previous_time = arrival.wake, slot_time

        # A "sequence change" is a change of the landing order: that is the
        # metric that matters when comparing FCFS with re-sequencing algorithms.
        # Aircraft joining or leaving the queue do not count as a change.
        order = [arrival.acid for arrival in self.queue]
        previous = self._previous_order
        if previous:
            common_previous = [acid for acid in previous if acid in order]
            common_current = [acid for acid in order if acid in previous]
            if common_previous and common_current != common_previous:
                self.sequence_changes += 1
        self._previous_order = order

        self.processing_ms = round((time.perf_counter() - started) * 1000.0, 4)
        return slots

    # ------------------------------------------------------------------
    # Release and landing
    # ------------------------------------------------------------------
    def release(self, acid: str, now: float = 0.0,
                tolerance: float = RELEASE_TOLERANCE
                ) -> tuple[bool, str, Slot | None]:
        """Clear the first aircraft in the queue for landing.

        The release is refused when the aircraft is not first in line, and when
        its slot has not been reached yet (a premature clearance would break the
        separation guarantee).
        """
        if not self.queue or self.queue[0].acid != acid:
            return False, f'{acid} is not first in the FCFS arrival queue', None

        slot = self.sequence(now)[0]
        if now + tolerance < slot.slot_time:
            return (False,
                    f'{acid} cannot be released yet: slot {slot.slot_time:.0f}s, '
                    f'now {now:.0f}s', None)

        arrival = self.queue.pop(0)
        arrival.state = CLEARED
        # Keep the wake category of the released aircraft: the next arrival must
        # still respect the separation with it.
        self.last_wake = arrival.wake
        self.last_release_at = now
        self.runway_free_at = now + self.occupancy
        self._released[arrival.acid] = {
            'acid': arrival.acid, 'wake': arrival.wake, 'eta': arrival.eta,
            'unimpeded': arrival.unimpeded_eta, 'slot': slot.slot_time,
            'released_at': now, 'holding': arrival.holding_time,
            'fuel': arrival.fuel_kg, 'uncleared': False}
        return True, f'{acid} cleared to land (slot {slot.slot_time:.0f}s)', slot

    def record_landing(self, acid: str, landing_time: float) -> dict | None:
        """Record a landing, its delay against the unimpeded ETA and violations."""
        record = self._released.pop(acid, None)
        uncleared = record is None
        arrival = None
        if record is None:
            arrival = next((item for item in self.queue if item.acid == acid),
                           None)
            if arrival is None:
                return None
            self.queue.remove(arrival)
            record = {'acid': acid, 'wake': arrival.wake, 'eta': arrival.eta,
                      'unimpeded': arrival.unimpeded_eta, 'slot': arrival.slot,
                      'released_at': landing_time,
                      'holding': arrival.holding_time, 'fuel': arrival.fuel_kg}

        required = 0.0
        if self._last_landing_time is not None:
            required = self.separation(self._last_landing_wake, record['wake'])
            actual = landing_time - self._last_landing_time
            if actual + 2.0 < required:
                self.violations += 1
        if uncleared:
            self.uncleared += 1

        unimpeded = record.get('unimpeded', record['eta'])
        # A hold that ends with the landing (or with a clearance) must still be
        # credited, otherwise the recorded holding time and the holding fuel
        # describe two different periods.
        if arrival is not None and arrival.holding_since is not None:
            arrival.holding_time += max(0.0, landing_time - arrival.holding_since)
            arrival.holding_since = None
        landing = {
            'acid': acid, 'wake': record['wake'],
            'unimpeded': round(unimpeded, 1), 'slot': round(record['slot'], 1),
            'landing_time': round(landing_time, 1),
            'delay': round(max(0.0, landing_time - unimpeded), 1),
            'assigned': round(max(0.0, record['slot'] - unimpeded), 1),
            'early': round(max(0.0, record['slot'] - landing_time), 1),
            'holding': round(record['holding'], 1),
            'fuel': round(record['fuel'], 1),
            'uncleared': uncleared,
            'separation_required': round(required, 1)}
        self.landings.append(landing)
        self._last_landing_time = landing_time
        self._last_landing_wake = record['wake']
        return landing

    def record_go_around(self, acid: str) -> None:
        """Count a go-around and take the aircraft out of the sequence.

        Used by the tower model when an aircraft reaches the runway without a
        clearance: it is sent around instead of landing, so a controller model
        never produces an uncleared landing.
        """
        self.go_arounds += 1
        self._released.pop(acid, None)
        for index, arrival in enumerate(self.queue):
            if arrival.acid == acid:
                del self.queue[index]
                break

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    def metrics(self, fuel_total: float = 0.0,
                fuel_holding: float = 0.0) -> dict:
        """Performance metrics of this arrival run."""
        delays = [landing['delay'] for landing in self.landings]
        holding = sum(landing['holding'] for landing in self.landings)
        return {
            'landed': len(self.landings),
            'queued': len(self.queue),
            'avg_delay_s': round(sum(delays) / len(delays), 1) if delays else 0.0,
            'p95_delay_s': round(percentile(delays, 0.95), 1),
            'max_delay_s': round(max(delays), 1) if delays else 0.0,
            'assigned_s': round(sum(landing.get('assigned', 0.0)
                                    for landing in self.landings) /
                                len(self.landings), 1) if self.landings else 0.0,
            'holding_s': round(holding, 1),
            'fuel_total_kg': round(fuel_total, 1),
            'fuel_holding_kg': round(fuel_holding, 1),
            'sequence_changes': self.sequence_changes,
            'violations': self.violations,
            'uncleared': self.uncleared,
            'go_arounds': self.go_arounds,
            'promotions': self.promotions,
            'early_s': round(sum(landing['early'] for landing in self.landings), 1),
            'processing_ms': round(self.processing_ms, 4),
        }

    def state(self, now: float = 0.0, fuel_total: float = 0.0,
              fuel_holding: float = 0.0) -> dict:
        """State dictionary published to clients."""
        return self._state_from_slots(self.sequence(now), fuel_total,
                                      fuel_holding)

    def _state_from_slots(self, slots: list[Slot], fuel_total: float = 0.0,
                          fuel_holding: float = 0.0) -> dict:
        """Build the published state from an already computed sequence."""
        return {
            'runway': self.runway,
            'queue': [slot.as_dict() for slot in slots],
            'landed': self.landings[-10:],
            'metrics': self.metrics(fuel_total, fuel_holding),
            'next_free': round(self.runway_free_at, 1),
            'last_wake': self.last_wake or '-',
            'total_delay': round(sum(slot.delay for slot in slots), 1),
        }

    def clear(self) -> None:
        """Reset the sequencer for a new simulation."""
        self.queue.clear()
        self.landings.clear()
        self._released.clear()
        self._previous_order = []
        self.sequence_changes = 0
        self.violations = 0
        self.uncleared = 0
        self.go_arounds = 0
        self.promotions = 0
        self.last_wake = ''
        self.last_release_at = None
        self._last_landing_time = None
        self._last_landing_wake = ''
        self.processing_ms = 0.0


#: Name used by earlier versions of this project.
FCFSSequencer = ArrivalSequencer


