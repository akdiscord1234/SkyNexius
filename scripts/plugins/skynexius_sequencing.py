"""SkyNexius FCFS **arrival**-sequencing layer for BlueSky.

This layer turns the simulation into an arrival-sequencing experiment:

1. it detects when an inbound aircraft enters the sequencing area (a circle
   around the runway threshold) and computes its estimated landing time (ETA),
2. it maintains the first-come-first-served arrival queue of
   :class:`~scripts.skynnexius.fcfs.ArrivalSequencer` and the landing slots,
3. it *controls the aircraft* so that they can actually make their slot: speed
   metering on the approach, a holding pattern when the required delay exceeds
   what speed control can absorb, and a clearance to land when the slot arrives,
4. it detects the landing at the runway threshold and records the performance
   metrics of the run (arrival delay, p95 delay, holding time, fuel, sequence
   changes, separation violations, processing time).
"""
import sys
from pathlib import Path

# Repo root (the folder that holds the scripts/ package) for the imports below
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bluesky as bs
from bluesky import core, stack
from bluesky.core.plugin import Plugin
from bluesky.network.publisher import state_publisher
from bluesky.tools import geo
from bluesky.tools.aero import ft, kts

from scripts.skynnexius import config as cfg
from scripts.skynnexius.fcfs import (ArrivalSequencer, HOLDING, METERING,
                                     wake_category)
from scripts.skynnexius.rules import RuleBasedSequencer

#: The layer instance, used by the portal and the other layers.
sequencing_layer = None


def build_sequencer(runway: str, now: float = 0.0):
    """Create the sequencing algorithm selected in the configuration."""
    if cfg.SEQUENCING_ALGORITHM.upper() == 'RULES':
        return RuleBasedSequencer(runway=runway, now=now)
    return ArrivalSequencer(runway=runway, now=now)


def init_plugin():
    """BlueSky plugin initialisation."""
    global sequencing_layer
    sequencing_layer = SequencingLayer()

    config = {
        'plugin_name': 'SKYNEXIUS_SEQUENCING',
        'plugin_type': 'sim',
    }
    return config


def _layer(plugin_name, attribute):
    plugin = Plugin.loaded_plugins.get(plugin_name)
    return getattr(plugin.imp, attribute, None) if plugin else None


def radio_layer():
    """Return the radio layer, if loaded."""
    return _layer('SKYNEXIUS_RADIO', 'radio_layer')


def weather_layer():
    """Return the weather layer, if loaded."""
    return _layer('SKYNEXIUS_WEATHER', 'weather_layer')


class SequencingLayer(core.Entity):
    """Arrival sequencing and approach control entity of the simulation node."""

    def __init__(self):
        super().__init__()
        self.algorithm = cfg.SEQUENCING_ALGORITHM.upper()
        self.seq = build_sequencer(self.runway(), now=0.0)
        self.thr_lat, self.thr_lon, self.thr_hdg = self.threshold()
        self.fuel_total = 0.0        # fuel burned inside the sequencing area [kg]
        self.fuel_holding = 0.0      # part of it burned while holding [kg]
        self._previous_simt = 0.0
        #: Aircraft that have been cleared to land: they are no longer part of
        #: the queue and must not be picked up again by the boundary detection.
        self._cleared: set[str] = set()
        #: Aircraft flying a go-around until this simulation time [s].
        self._go_around_until: dict[str, float] = {}
        self.landings = 0

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def runway(self) -> str:
        """Active arrival runway (from the weather layer when available)."""
        weather = weather_layer()
        return weather.wx.runway if weather is not None else cfg.default_runway()

    def threshold(self) -> tuple[float, float, float]:
        """Threshold position and heading of the active arrival runway."""
        return cfg.runway_threshold(bs.navdb, cfg.airport(), self.runway())

    def _distance(self, index: int) -> float:
        """Distance from an aircraft to the runway threshold [nm]."""
        return float(geo.kwikdist(bs.traf.lat[index], bs.traf.lon[index],
                                  self.thr_lat, self.thr_lon))

    def _eta(self, index: int, now: float) -> float:
        """Estimated landing time of an aircraft [s] from distance and speed."""
        ground_speed = max(float(bs.traf.gs[index]) / kts, 60.0)
        return now + self._distance(index) / ground_speed * 3600.0

    def join(self, acid: str, now: float | None = None) -> int:
        """Manually add an aircraft to the arrival queue."""
        now = bs.sim.simt if now is None else now
        index = bs.traf.id2idx(acid)
        if index < 0:
            return 0
        return self.seq.join(acid, self._eta(index, now),
                             wake_category(bs.traf.type[index]), now)

    @staticmethod
    def max_speed(distance_nm: float) -> float:
        """Highest sensible metering speed at a given distance from the threshold."""
        if distance_nm > 10.0:
            return cfg.MAX_APPROACH_SPEED_KT
        if distance_nm > 6.0:
            return 210.0
        return 180.0

    # ------------------------------------------------------------------
    # Sequencing loop
    # ------------------------------------------------------------------
    @core.timed_function(name='skynexius_sequencing.update', dt=1.0)
    def update(self, dt):
        """Sequence the arrivals and control them towards their slots."""
        now = float(bs.sim.simt)
        step = max(0.0, now - self._previous_simt) or float(dt)
        self._previous_simt = now

        self._detect_arrivals(now)
        slots = self.seq.sequence(now)
        self._control(slots, now)
        self._detect_landings(now)
        self._accumulate_fuel(step)

    def _detect_arrivals(self, now: float) -> None:
        """Join aircraft that enter the sequencing area, update their ETAs."""
        for index, acid in enumerate(bs.traf.id):
            if acid in self._cleared:
                continue                     # already cleared to land

            # Only airborne aircraft are sequenced: a taxiing aircraft on the
            # apron is not an arrival.
            height = float(bs.traf.alt[index]) / ft
            ground_speed = float(bs.traf.gs[index]) / kts
            airborne = (height >= cfg.MIN_SEQUENCING_ALT_FT
                        and ground_speed >= cfg.MIN_SEQUENCING_SPEED_KT)

            distance = self._distance(index)
            if self.seq.position(acid):
                if distance > cfg.SEQUENCING_RADIUS_NM:
                    # Left the area without landing (go-around): drop it
                    self.seq.remove(acid)
                else:
                    self.seq.update_eta(acid, self._eta(index, now),
                                        distance_nm=distance, height_ft=height,
                                        speed_kt=ground_speed)
            elif airborne and distance <= cfg.SEQUENCING_RADIUS_NM:
                self.seq.join(acid, self._eta(index, now),
                              wake_category(bs.traf.type[index]), now,
                              distance_nm=distance, height_ft=height,
                              speed_kt=ground_speed)

    def _control(self, slots: list, now: float) -> None:
        """Hold, meter or clear every arrival so that it makes its slot.

        The rule-based algorithm supplies a per-aircraft decision (hold /
        continue / go around, plus the speed to fly); the FCFS algorithm leaves
        the decision to the default logic below.
        """
        radio = radio_layer()
        decisions = getattr(self.seq, 'decisions', {}) or {}

        for slot in slots:
            acid = slot.acid
            index = bs.traf.id2idx(acid)
            if index < 0:
                self.seq.remove(acid)
                continue
            decision = decisions.get(acid, {})
            speed_decision = decision.get('speed')

            # ---------------------------------------------------- holding
            if slot.state == HOLDING:
                if slot.delay <= cfg.HOLD_EXIT_DELAY_S:
                    self.seq.stop_holding(acid, now)
                    bs.stack.stack(f'LNAV {acid} ON')
                    if radio is not None:
                        radio.call('resume', acid=acid, wait=slot.delay / 60.0)
                continue

            if slot.delay >= cfg.HOLD_ENTER_DELAY_S:
                if self.seq.start_holding(acid, now):
                    bs.stack.stack(f'LNAV {acid} OFF',
                                   f'SPD {acid} {cfg.HOLD_SPEED_KT:.0f}')
                    if radio is not None:
                        radio.call('holding', acid=acid, wait=slot.delay / 60.0)
                continue

            # ------------------------------------------ speed metering
            self.seq.set_state(acid, METERING)
            distance = self._distance(index)
            if speed_decision is not None and speed_decision.speed_kt:
                required = float(speed_decision.speed_kt)
            elif distance < 4.0:
                required = cfg.MIN_APPROACH_SPEED_KT        # stabilised final
            else:
                time_to_slot = max(slot.slot_time - now, 1.0)      # [s]
                required = distance / (time_to_slot / 3600.0)      # [kt]
                required = min(max(required, cfg.MIN_APPROACH_SPEED_KT),
                               self.max_speed(distance))
            selected = float(bs.traf.selspd[index]) / kts
            if abs(required - selected) > 5.0:
                bs.stack.stack(f'SPD {acid} {required:.0f}')

            # ------------------------------------- descent path control
            height = float(bs.traf.alt[index]) / ft
            target = min(distance * cfg.APPROACH_GLIDE_FT_PER_NM, height)
            if height - target > 300.0:
                target = max(target, cfg.APPROACH_MIN_HEIGHT_FT)
                bs.stack.stack(f'ALT {acid} {target:.0f}')

        # --------------------------------------------- clearance to land
        if not self.seq.queue:
            return
        candidate = self.seq.queue[0]
        if candidate.state == HOLDING or candidate.slot <= 0.0:
            return
        success, _message, _slot = self.seq.release(candidate.acid, now)
        if success:
            self._cleared.add(candidate.acid)
            bs.stack.stack(f'SPD {candidate.acid} '
                           f'{cfg.MIN_APPROACH_SPEED_KT:.0f}')
            if radio is not None:
                weather = weather_layer()
                radio.call('clearance', acid=candidate.acid,
                           rwy=self.seq.runway,
                           wind=weather.wx.wind_dir if weather else 0.0,
                           speed=weather.wx.wind_speed if weather else 0.0)

        # --------------------------- final approach of the cleared aircraft
        for acid in list(self._cleared):
            index = bs.traf.id2idx(acid)
            if index < 0:
                self._cleared.discard(acid)
                continue
            distance = self._distance(index)
            height = float(bs.traf.alt[index]) / ft
            target = max(cfg.APPROACH_MIN_HEIGHT_FT,
                         distance * cfg.APPROACH_GLIDE_FT_PER_NM)
            if height - target > 150.0:
                bs.stack.stack(f'ALT {acid} {target:.0f}')

        # -------------------------------------- go-arounds decided by rules
        pop = getattr(self.seq, 'pop_go_arounds', None)
        if pop is not None:
            for acid in pop():
                self._execute_go_around(acid)

    def _execute_go_around(self, acid: str) -> None:
        """Fly a go-around: climb, turn away, and re-enter the pattern later."""
        index = bs.traf.id2idx(acid)
        if index < 0:
            return
        height = float(bs.traf.alt[index]) / ft
        heading = (float(bs.traf.hdg[index]) + 45.0) % 360.0
        bs.stack.stack(f'LNAV {acid} OFF', f'HDG {acid} {heading:.0f}',
                       f'ALT {acid} {height + 2000.0:.0f}', f'SPD {acid} 220')
        self._cleared.discard(acid)
        self._go_around_until[acid] = (float(bs.sim.simt)
                                       + cfg.RULE_GO_AROUND_REENTRY_S)
        radio = radio_layer()
        if radio is not None:
            radio.transmit(acid, f'{acid} going around', 'CTAF')

    @core.timed_function(name='skynexius_sequencing.go_arounds', dt=5.0)
    def recover_go_arounds(self):
        """Put aircraft back on the approach once their go-around is flown."""
        now = float(bs.sim.simt)
        for acid, until in list(self._go_around_until.items()):
            if now < until:
                continue
            del self._go_around_until[acid]
            if bs.traf.id2idx(acid) >= 0:
                bs.stack.stack(f'LNAV {acid} ON')

    def _detect_landings(self, now: float) -> None:
        """Record a landing when an aircraft crosses the runway threshold."""
        landed: list[str] = []
        for index, acid in enumerate(bs.traf.id):
            distance = self._distance(index)
            height = float(bs.traf.alt[index]) / ft
            if distance > cfg.LANDING_RADIUS_NM or height > cfg.LANDING_HEIGHT_FT:
                continue
            if self.seq.record_landing(acid, now) is not None:
                landed.append(acid)

        radio = radio_layer()
        for acid in landed:
            self.landings += 1
            self._cleared.discard(acid)
            if radio is not None:
                radio.call('landing', acid=acid, rwy=self.seq.runway)
            bs.stack.stack(f'DEL {acid}')

    def _accumulate_fuel(self, step: float) -> None:
        """Accumulate the fuel burned by airborne arrivals [kg]."""
        fuelflow = getattr(bs.traf.perf, 'fuelflow', None)
        if fuelflow is None or step <= 0.0:
            return
        for arrival in self.seq.queue:
            index = bs.traf.id2idx(arrival.acid)
            if index < 0 or index >= len(fuelflow):
                continue
            burned = max(0.0, float(fuelflow[index]) * step)
            self.fuel_total += burned
            self.seq.add_fuel(arrival.acid, burned)
            if arrival.holding_since is not None:
                self.fuel_holding += burned

    @core.timed_function(name='skynexius_sequencing.hold_turns',
                         dt=cfg.HOLD_TURN_INTERVAL_S)
    def hold_turns(self):
        """Turn the holding aircraft so that they fly a holding pattern."""
        for arrival in self.seq.queue:
            if arrival.holding_since is None:
                continue
            index = bs.traf.id2idx(arrival.acid)
            if index < 0:
                continue
            heading = (float(bs.traf.hdg[index]) + cfg.HOLD_TURN_DEG) % 360.0
            bs.stack.stack(f'HDG {arrival.acid} {heading:.0f}')

    @core.timed_function(name='skynexius_sequencing.reset', hook='reset')
    def reset(self):
        """Reset the sequence and the metrics when the simulation restarts."""
        self.algorithm = cfg.SEQUENCING_ALGORITHM.upper()
        self.seq = build_sequencer(self.runway(), now=0.0)
        self.thr_lat, self.thr_lon, self.thr_hdg = self.threshold()
        self.fuel_total = 0.0
        self.fuel_holding = 0.0
        self._previous_simt = 0.0
        self._cleared.clear()
        self._go_around_until.clear()
        self.landings = 0

    @state_publisher(topic='SKY_SEQ', dt=1000)
    def publish(self):
        """Published arrival sequence and metrics, consumed by the portal."""
        return self.seq.state(float(bs.sim.simt), self.fuel_total,
                              self.fuel_holding)

    # ------------------------------------------------------------------
    # Stack commands
    # ------------------------------------------------------------------
    @stack.command(name='SEQ')
    def report(self):
        """SEQ: show the arrival sequence and the run metrics."""
        state = self.seq.state(float(bs.sim.simt), self.fuel_total,
                               self.fuel_holding)
        metrics = state['metrics']
        lines = [
            f'algorithm {self.algorithm} - runway {state["runway"]}: '
            f'{len(state["queue"])} in the arrival queue, '
            f'{metrics["landed"]} landed',
            f'avg delay {metrics["avg_delay_s"]:.0f} s, '
            f'p95 {metrics["p95_delay_s"]:.0f} s, '
            f'holding {metrics["holding_s"]:.0f} s, '
            f'fuel {metrics["fuel_holding_kg"]:.0f} kg, '
            f'changes {metrics["sequence_changes"]}, '
            f'violations {metrics["violations"]}, '
            f'processing {metrics["processing_ms"]:.2f} ms']
        if 'go_arounds' in metrics:
            lines.append(f'go-arounds {metrics["go_arounds"]}, '
                         f'promotions {metrics["promotions"]}')
        lines += [f'{index}. {slot["acid"]} ({slot["wake"]}) '
                  f'eta {slot["eta"]:.0f}s slot {slot["slot_time"]:.0f}s '
                  f'delay {slot["delay"]:.0f}s {slot["state"]}'
                  for index, slot in enumerate(state['queue'], start=1)]
        return True, '\n'.join(lines)

    @stack.command(name='ALGO')
    def algorithm_cmd(self, name: 'txt' = ''):
        """ALGO: show or select the sequencing algorithm (FCFS or RULES)."""
        name = name.strip().upper()
        if not name:
            return True, (f'sequencing algorithm: {self.algorithm} '
                          f'(available: FCFS, RULES)')
        if name not in ('FCFS', 'RULES'):
            return False, 'ALGO: choose FCFS or RULES'
        cfg.SEQUENCING_ALGORITHM = name
        self.algorithm = name
        self.seq = build_sequencer(self.runway(), float(bs.sim.simt))
        self._cleared.clear()
        self._go_around_until.clear()
        self.fuel_total = 0.0
        self.fuel_holding = 0.0
        self.landings = 0
        return True, f'sequencing algorithm set to {name} (run reset)'

    @stack.command(name='PRIORITY')
    def priority(self, acid: 'acid'):
        """PRIORITY: declare an emergency priority for an arrival (RULES only).

        The aircraft is promoted in the sequence, as a pilot in distress has the
        right of way (14 CFR 91.113(c)).
        """
        name = bs.traf.id[acid]
        declare = getattr(self.seq, 'declare_priority', None)
        if declare is None:
            return False, 'PRIORITY only applies to the RULES algorithm'
        if not declare(name):
            return False, f'{name} is not in the arrival sequence'
        return True, f'{name} declared priority'

    @stack.command(name='JOINQ')
    def joinq(self, acid: 'acid'):
        """JOINQ: add an aircraft to the FCFS arrival queue manually."""
        name = bs.traf.id[acid]
        position = self.join(name)
        if not position:
            return False, f'{name} could not be added to the arrival queue'
        return True, f'{name} joined the arrival queue at position {position}'

    @stack.command(name='RELEASE')
    def release(self, acid: 'acid'):
        """RELEASE: clear the first arrival to land.

        The release is refused when the aircraft is not first in the queue, or
        when its landing slot has not been reached yet.
        """
        name = bs.traf.id[acid]
        success, message, _slot = self.seq.release(name, float(bs.sim.simt))
        return success, message

