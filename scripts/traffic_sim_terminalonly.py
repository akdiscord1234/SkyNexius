#!/usr/bin/env python
"""
Traffic simulation demo for BlueSky.

This script demonstrates how to use the BlueSky Python API to:
1. Initialise a single‑node simulation.
2. Create two departing aircraft on the ground at an airport (Amsterdam Schiphol – EHAM).
3. Create two arriving aircraft at cruising altitude outside the terminal area.
4. Run a simple control loop that steps the simulation and prints basic state information for each aircraft.

Requirements
------------
* Python 3.6+ with ``bluesky`` installed in the active environment.
* The script is designed to be run from the command line:

    python traffic_sim_terminalonly.py

The demo uses a dummy screen class so that BlueSky’s console output is printed to stdout instead of the GUI.
"""

import time
import bluesky as bs
from bluesky.simulation import ScreenIO

# ---------------------------------------------------------------------------
# Dummy screen to capture BlueSky echo messages in the terminal
# ---------------------------------------------------------------------------
class ScreenDummy(ScreenIO):
    """Minimal implementation of ScreenIO that prints echo messages.

    The real BlueSky GUI uses a QGraphicsView; here we only need the ``echo``
    method so that commands sent to the simulator are visible when running
    headless.
    """

    def echo(self, text: str = '', flags=0) -> None:
        print("[BlueSky]", text)

# ---------------------------------------------------------------------------
# Initialise BlueSky in head‑less simulation mode ("sim").  The script will
# control the simulator programmatically; no GUI is launched. ``detached=True``
# keeps the process running in the background so we can step it manually.
bs.init(mode='sim', detached=False)

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def create_departure(acid: str, airport: str, runway: str) -> None:
    """Create a departing aircraft on the ground.

    Parameters
    ----------
    acid : str
        Aircraft identifier (e.g., ``A1``).
    airport : str
        ICAO code of the departure airport (e.g., ``EHAM``).
    runway : str
        Runway designation used for take‑off (e.g., ``15R``).  The
        command simply places the aircraft on the ground; we then issue an
        altitude climb to simulate a take‑off.
    """
    # Create the aircraft at ground level, zero speed.
    bs.stack.stack(f'CRE {acid} A320 0.00 0.00 0.00 0.00')
    # Set origin airport and runway
    bs.stack.stack(f'ORIG {acid} {airport}')
    bs.stack.stack(f'DEST {acid} {airport}')  # ensure it knows its destination
    # Add a simple route: climb to FL120 then head east.
    bs.stack.stack(f'ADDWPT {acid} EHAM FL120; ADDWPT {acid} EAST FL120')
    # Start VNAV for vertical control
    bs.stack.stack(f'VNAV {acid} ON')
    # Issue a climb command to start take‑off
    bs.stack.stack(f'VS {acid} 1500')  # climb at 1500 ft/min


def create_arrival(acid: str, lat: float, lon: float, alt: float) -> None:
    """Create an arriving aircraft already in flight.

    Parameters
    ----------
    acid : str
        Aircraft identifier (e.g., ``B1``).
    lat, lon : float
        Initial latitude/longitude (degrees).
    alt : float
        Altitude in meters.
    """
    bs.stack.stack(f'CRE {acid} A320 {lat:.4f} {lon:.4f} 0.00 {alt:.1f}')
    # Add a simple approach fix and final leg to the airport
    bs.stack.stack(
        f'DEST {acid} EHAM',
        # Simple approach: a waypoint slightly north of the airport
        f'ADDWPT {acid} 52.4100,4.5000 FL120',
        f'ADDWPT {acid} 52.4000,4.5000 FL100'
    )
    # Start VNAV for vertical control
    bs.stack.stack(f'VNAV {acid} ON')

# ---------------------------------------------------------------------------
# Main simulation logic
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    # Create two departures on the ground at EHAM
    create_departure('A1', 'EHAM', '15R')
    create_departure('A2', 'EHAM', '16L')

    # Create two arrivals somewhere 50 nautical miles north of EHAM
    # Roughly: lat ~52.4, lon ~4.5 (just a placeholder)
    create_arrival('B1', 52.4000, 4.5000, 12000)  # 12,000 ft (~3600 m)
    create_arrival('B2', 52.4500, 4.5500, 12000)

    # Set simulation parameters: fast‑forward for quick demo
    bs.stack.stack('DT 1;FF')

    # Run the simulation for a fixed number of steps (e.g., 200 seconds)
    n_steps = 200
    step_interval = 0.5  # seconds simulated per step

    print("Starting simulation...\n")
    for i in range(n_steps):
        bs.sim.step()  # advance one time step
        # Log the state of each aircraft every 10 steps (≈5 seconds)
        if i % 10 == 0:
            t = i * step_interval
            print(f"\n=== Simulation time {t:.1f}s ===")
            for acid in bs.traf.id:
                idx = bs.traf.id.index(acid)
                lat = bs.traf.lat[idx]
                lon = bs.traf.lon[idx]
                alt = bs.traf.alt[idx]
                tas = bs.traf.tas[idx]
                print(f"{acid}: lat={lat:.4f}, lon={lon:.4f}, alt={alt:.0f}m, TAS={tas:.1f}m/s")

    print("\nSimulation finished.")

# ---------------------------------------------------------------------------
# End of script
# ---------------------------------------------------------------------------

