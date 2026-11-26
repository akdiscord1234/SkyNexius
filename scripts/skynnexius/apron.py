"""Apron management layer.

The :class:`Apron` keeps the state of the airport apron: which stand is
occupied by which aircraft, which aircraft requested pushback, which pushback
is in progress, and which ground service vehicles are servicing which stand.

It is a small state machine with explicit timers. The apron *plugin* drives it
from the simulation clock, turns its events into radio calls, and moves the
aircraft in BlueSky accordingly.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import PUSHBACK_DURATION, SERVICE_VEHICLES, STAND_OFFSETS

FREE = 'FREE'
OCCUPIED = 'OCCUPIED'
PUSHBACK_REQUESTED = 'PUSHBACK_REQUESTED'
PUSHBACK = 'PUSHBACK'


@dataclass
class Stand:
    """One aircraft stand (gate) on the apron."""
    name: str
    north_nm: float
    east_nm: float
    occupant: str = ''
    status: str = FREE

    def as_dict(self) -> dict:
        return {'name': self.name, 'north_nm': self.north_nm,
                'east_nm': self.east_nm, 'occupant': self.occupant,
                'status': self.status}


@dataclass
class Vehicle:
    """A ground service vehicle working a stand."""
    vid: str
    kind: str
    stand: str
    remaining: float
    total: float
    status: str = 'SERVICING'

    def as_dict(self) -> dict:
        return {'vid': self.vid, 'kind': self.kind, 'stand': self.stand,
                'remaining': round(self.remaining, 1),
                'total': round(self.total, 1), 'status': self.status}


class Apron:
    """Stand, pushback and ground-vehicle state for one airport.

    Arguments:
    - stand_offsets: mapping of stand name to (north, east) offsets [nm]
    - pushback_duration: duration of a pushback manoeuvre [s]
    - service_times: mapping of vehicle type to service duration [s]
    """

    def __init__(self, stand_offsets: dict[str, tuple[float, float]] | None = None,
                 pushback_duration: float = PUSHBACK_DURATION,
                 service_times: dict[str, float] | None = None) -> None:
        offsets = stand_offsets or STAND_OFFSETS
        self.stands = {name: Stand(name, north, east)
                       for name, (north, east) in offsets.items()}
        self.pushback_duration = pushback_duration
        self.service_times = dict(service_times or SERVICE_VEHICLES)

        self.occupied_by: dict[str, str] = {}      # aircraft -> stand
        self.queue: list[str] = []                 # aircraft awaiting pushback
        self.pushing: dict[str, float] = {}        # aircraft -> remaining [s]
        self.vehicles: list[Vehicle] = []
        self._vehicle_counter = 0
        self._events: list[dict] = []

    # ------------------------------------------------------------------
    # Stands
    # ------------------------------------------------------------------
    def free_stands(self) -> list[str]:
        """Names of the stands that are currently free."""
        return [name for name, stand in self.stands.items() if stand.status == FREE]

    def assign(self, acid: str, stand: str | None = None) -> str:
        """Assign a stand to an aircraft and return the stand name.

        When no stand is given, the first free stand is used. Raises
        :class:`ValueError` when the requested stand is unknown or occupied.
        """
        if acid in self.occupied_by:
            return self.occupied_by[acid]
        if stand is None:
            available = self.free_stands()
            if not available:
                raise ValueError('No free stands available')
            stand = available[0]
        if stand not in self.stands:
            raise ValueError(f'Unknown stand {stand}')
        if self.stands[stand].status != FREE:
            raise ValueError(f'Stand {stand} is not free')

        self.stands[stand].occupant = acid
        self.stands[stand].status = OCCUPIED
        self.occupied_by[acid] = stand
        self._events.append({'kind': 'stand_assigned', 'acid': acid,
                             'stand': stand})
        return stand

    def vacate(self, acid: str) -> str | None:
        """Free the stand of an aircraft; returns the stand name."""
        stand = self.occupied_by.pop(acid, None)
        if stand is not None:
            self.stands[stand].occupant = ''
            self.stands[stand].status = FREE
            self._events.append({'kind': 'stand_vacated', 'acid': acid,
                                 'stand': stand})
        self.queue = [item for item in self.queue if item != acid]
        self.pushing.pop(acid, None)
        return stand

    # ------------------------------------------------------------------
    # Pushback
    # ------------------------------------------------------------------
    def request_pushback(self, acid: str) -> bool:
        """Add an aircraft to the pushback queue (first come, first served)."""
        if acid not in self.occupied_by:
            raise ValueError(f'{acid} is not on a stand')
        if acid in self.queue or acid in self.pushing:
            return False
        self.queue.append(acid)
        self.stands[self.occupied_by[acid]].status = PUSHBACK_REQUESTED
        self._events.append({'kind': 'pushback_requested', 'acid': acid,
                             'stand': self.occupied_by[acid]})
        return True

    def approve_pushback(self, acid: str) -> bool:
        """Clear the next-in-queue aircraft for pushback."""
        if acid not in self.queue:
            return False
        self.queue.remove(acid)
        self.pushing[acid] = self.pushback_duration
        self.stands[self.occupied_by[acid]].status = PUSHBACK
        self._events.append({'kind': 'pushback_approved', 'acid': acid,
                             'stand': self.occupied_by[acid]})
        return True

    def pushback_queue(self) -> list[str]:
        """Aircraft waiting for pushback clearance, in request order."""
        return list(self.queue)

    # ------------------------------------------------------------------
    # Ground vehicles
    # ------------------------------------------------------------------
    def dispatch(self, kind: str, stand: str) -> Vehicle:
        """Send a service vehicle of the given kind to a stand."""
        if kind not in self.service_times:
            raise ValueError(f'Unknown vehicle type {kind}')
        if stand not in self.stands:
            raise ValueError(f'Unknown stand {stand}')
        self._vehicle_counter += 1
        duration = self.service_times[kind]
        vehicle = Vehicle(vid=f'{kind[:3]}{self._vehicle_counter:02d}',
                          kind=kind, stand=stand, remaining=duration,
                          total=duration)
        self.vehicles.append(vehicle)
        self._events.append({'kind': 'vehicle_dispatched', 'vid': vehicle.vid,
                             'vehicle': kind, 'stand': stand})
        return vehicle

    # ------------------------------------------------------------------
    # Time stepping
    # ------------------------------------------------------------------
    def update(self, dt: float) -> list[dict]:
        """Advance all timers by ``dt`` seconds and return the new events."""
        self._events.clear()

        for acid, remaining in list(self.pushing.items()):
            remaining -= dt
            if remaining <= 0.0:
                stand = self.occupied_by.get(acid)
                del self.pushing[acid]
                if stand is not None:
                    self.stands[stand].occupant = ''
                    self.stands[stand].status = FREE
                self.occupied_by.pop(acid, None)
                self._events.append({'kind': 'pushback_complete', 'acid': acid,
                                     'stand': stand or '-'})
            else:
                self.pushing[acid] = remaining

        for vehicle in list(self.vehicles):
            vehicle.remaining -= dt
            if vehicle.remaining <= 0.0:
                vehicle.status = 'DONE'
                self.vehicles.remove(vehicle)
                self._events.append({'kind': 'vehicle_done', 'vid': vehicle.vid,
                                     'vehicle': vehicle.kind,
                                     'stand': vehicle.stand})

        return list(self._events)

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------
    def state(self) -> dict:
        """State dictionary published to clients."""
        occupied = sum(1 for s in self.stands.values() if s.status != FREE)
        return {
            'stands': [stand.as_dict() for stand in self.stands.values()],
            'vehicles': [vehicle.as_dict() for vehicle in self.vehicles],
            'queue': list(self.queue),
            'pushing': {acid: round(remaining, 1)
                        for acid, remaining in self.pushing.items()},
            'occupied': occupied,
            'free': len(self.stands) - occupied,
        }
