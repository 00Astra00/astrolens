"""Check which planetary ephemeris route works in this environment."""
from __future__ import annotations

import sys
import time

print("--- astropy builtin ephemeris ---")
try:
    from astropy.coordinates import AltAz, EarthLocation, get_body
    from astropy.time import Time
    import astropy.units as u

    loc = EarthLocation(lat=39.9042 * u.deg, lon=116.4074 * u.deg, height=50 * u.m)
    t = Time("2026-09-11 14:00:00")
    frame = AltAz(obstime=t, location=loc)
    for body in ("sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune"):
        try:
            c = get_body(body, t, loc)
            aa = c.transform_to(frame)
            print(f"  {body:8s} alt={aa.alt.deg:7.2f}  az={aa.az.deg:7.2f}  "
                  f"ra={c.ra.deg:8.3f} dec={c.dec.deg:7.3f}  dist={c.distance.to(u.au).value:.4f} AU")
        except Exception as e:  # noqa: BLE001
            print(f"  {body:8s} FAILED {type(e).__name__}: {str(e)[:100]}")
except Exception as e:  # noqa: BLE001
    print("  astropy unavailable:", type(e).__name__, str(e)[:160])

print("\n--- skyfield ---")
try:
    from skyfield.api import load
    ts = load.timescale()
    t0 = time.time()
    eph = load("de421.bsp")
    print(f"  loaded de421.bsp in {time.time() - t0:.1f}s")
    earth = eph["earth"]
    for name in ("sun", "moon", "mars", "jupiter barycenter"):
        try:
            astrometric = earth.at(ts.utc(2026, 9, 11, 14)).observe(eph[name])
            ra, dec, dist = astrometric.radec()
            print(f"  {name:22s} ra={ra.hours:.4f}h dec={dec.degrees:7.3f} d={dist.au:.4f} AU")
        except Exception as e:  # noqa: BLE001
            print(f"  {name:22s} FAILED {str(e)[:80]}")
except Exception as e:  # noqa: BLE001
    print("  skyfield unavailable:", type(e).__name__, str(e)[:160])

print("\n--- sgp4 (satellites) ---")
try:
    from sgp4.api import Satrec
    print("  sgp4 available")
except Exception as e:  # noqa: BLE001
    print("  sgp4 unavailable:", type(e).__name__, str(e)[:120])
