"""Solar-system positions for the star chart and the event calendar.

Uses astropy's built-in ephemeris, so there is nothing to download and no
network access is needed at run time. Accuracy is about an arcminute for the
planets, which is far better than a finder chart needs.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .astro import angsep

# name -> (Chinese, colour, approximate visual magnitude constants)
# V = base + 5*log10(r*d) + a*i + b*i^2 + c*i^3   (Meeus, i in degrees)
PLANET_SPEC = {
    "mercury": ("水星", "#c9c2b6", -0.42, 0.0380, -0.000273, 0.000002),
    "venus":   ("金星", "#fff0c2", -4.40, 0.0009,  0.000239, -0.00000065),
    "mars":    ("火星", "#ff9b6a", -1.52, 0.016,   0.0,       0.0),
    "jupiter": ("木星", "#ffd9a0", -9.40, 0.005,   0.0,       0.0),
    "saturn":  ("土星", "#f0dda6", -8.88, 0.044,   0.0,       0.0),
    "uranus":  ("天王星", "#a8e6ef", -7.19, 0.0,   0.0,       0.0),
    "neptune": ("海王星", "#8fb4ff", -6.87, 0.0,   0.0,       0.0),
}

_EPHEM_READY = False


def _ensure_ephemeris():
    global _EPHEM_READY
    if _EPHEM_READY:
        return
    from astropy.coordinates import solar_system_ephemeris
    from astropy.utils import iers
    # Finder charts must also work offline with the bundled Earth-orientation
    # predictions. Keep Astropy's accuracy warnings when dates exceed the table.
    iers.conf.auto_download = False
    iers.conf.auto_max_age = None
    try:
        solar_system_ephemeris.set("builtin")
    except Exception:  # noqa: BLE001
        pass
    _EPHEM_READY = True


def _to_time(when) -> "object":
    from astropy.time import Time
    if isinstance(when, Time):
        return when
    if isinstance(when, datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return Time(when)
    if isinstance(when, (int, float)):
        return Time(when, format="unix")
    return Time(str(when))


def _location(lat: float, lon: float, height_m: float = 50.0):
    from astropy.coordinates import EarthLocation
    import astropy.units as u
    return EarthLocation(lat=float(lat) * u.deg, lon=float(lon) * u.deg,
                         height=float(height_m) * u.m)


def body_positions(when, lat: float, lon: float) -> Dict:
    """RA/Dec, alt/az, distance, magnitude and phase for the Sun, Moon and planets."""
    _ensure_ephemeris()
    import astropy.units as u
    from astropy.coordinates import AltAz, get_body, get_body_barycentric

    t = _to_time(when)
    loc = _location(lat, lon)
    frame = AltAz(obstime=t, location=loc)

    sun_b = get_body_barycentric("sun", t)
    earth_b = get_body_barycentric("earth", t)
    r_sun_earth = float(np.linalg.norm((sun_b - earth_b).xyz.to(u.au).value))

    out: List[Dict] = []

    # ---- Sun ---------------------------------------------------------------
    sun = get_body("sun", t, loc)
    sun_aa = sun.transform_to(frame)
    out.append({
        "key": "sun", "name": "太阳", "name_en": "Sun", "color": "#ffd27a",
        "ra": round(float(sun.ra.deg), 4), "dec": round(float(sun.dec.deg), 4),
        "alt": round(float(sun_aa.alt.deg), 3), "az": round(float(sun_aa.az.deg), 3),
        "dist_au": round(float(sun.distance.to(u.au).value), 6),
        "mag": -26.74, "phase": None, "is_solar": True,
    })

    # ---- Moon --------------------------------------------------------------
    moon = get_body("moon", t, loc)
    moon_aa = moon.transform_to(frame)
    moon_ra, moon_dec = float(moon.ra.deg), float(moon.dec.deg)
    elong = angsep(float(sun.ra.deg), float(sun.dec.deg), moon_ra, moon_dec)
    illum = (1.0 - math.cos(math.radians(elong))) / 2.0
    waxing = ((moon_ra - float(sun.ra.deg)) % 360.0) < 180.0
    out.append({
        "key": "moon", "name": "月球", "name_en": "Moon", "color": "#e8eef8",
        "ra": round(moon_ra, 4), "dec": round(moon_dec, 4),
        "alt": round(float(moon_aa.alt.deg), 3), "az": round(float(moon_aa.az.deg), 3),
        "dist_au": round(float(moon.distance.to(u.au).value), 8),
        "mag": round(-12.7 + 0.026 * abs(elong) + 4e-9 * elong ** 4, 2),
        "illum": round(illum, 4), "phase": phase_name(illum, waxing),
        "elongation": round(elong, 2), "waxing": waxing, "is_moon": True,
    })

    # ---- planets -----------------------------------------------------------
    for key, (zh, color, base, ca, cb, cc) in PLANET_SPEC.items():
        try:
            b = get_body(key, t, loc)
            aa = b.transform_to(frame)
            d_au = float(b.distance.to(u.au).value)
            pb = get_body_barycentric(key, t)
            r_hel = float(np.linalg.norm((pb - sun_b).xyz.to(u.au).value))
            # phase angle from the Sun-planet-Earth triangle
            cos_i = (r_hel ** 2 + d_au ** 2 - r_sun_earth ** 2) / max(2 * r_hel * d_au, 1e-9)
            phase_ang = math.degrees(math.acos(max(-1.0, min(1.0, cos_i))))
            mag = (base + 5.0 * math.log10(max(r_hel * d_au, 1e-9))
                   + ca * phase_ang + cb * phase_ang ** 2 + cc * phase_ang ** 3)
            out.append({
                "key": key, "name": zh, "name_en": key.title(), "color": color,
                "ra": round(float(b.ra.deg), 4), "dec": round(float(b.dec.deg), 4),
                "alt": round(float(aa.alt.deg), 3), "az": round(float(aa.az.deg), 3),
                "dist_au": round(d_au, 5), "helio_au": round(r_hel, 5),
                "mag": round(mag, 2), "phase_angle": round(phase_ang, 1),
                "elongation": round(angsep(float(sun.ra.deg), float(sun.dec.deg),
                                           float(b.ra.deg), float(b.dec.deg)), 1),
                "is_planet": True,
            })
        except Exception:  # noqa: BLE001
            continue

    return {"when": t.utc.isot, "bodies": out}


def phase_name(frac: float, waxing: bool) -> str:
    if frac < 0.02:
        return "新月"
    if frac > 0.98:
        return "满月"
    if abs(frac - 0.5) < 0.06:
        return "上弦月" if waxing else "下弦月"
    if frac < 0.5:
        return "娥眉月" if waxing else "残月"
    return "盈凸月" if waxing else "亏凸月"


def altaz_curve(ra: float, dec: float, lat: float, lon: float,
                start: datetime, hours: float = 24.0,
                step_min: int = 10) -> List[Tuple[str, float]]:
    """Sample altitude over time - used for rise/set/transit."""
    _ensure_ephemeris()
    import astropy.units as u
    from astropy.coordinates import AltAz, SkyCoord
    from astropy.time import Time

    loc = _location(lat, lon)
    n = max(2, int(hours * 60 / step_min) + 1)
    times = [start + timedelta(minutes=i * step_min) for i in range(n)]
    t = Time(times)
    frame = AltAz(obstime=t, location=loc)
    c = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs").transform_to(frame)
    alts = np.atleast_1d(c.alt.deg).astype(float)
    return [(times[i].strftime("%H:%M"), round(float(alts[i]), 2))
            for i in range(min(n, len(alts)))]


def body_events(ra: float, dec: float, lat: float, lon: float,
                start: datetime, hours: float = 24.0, step_min: int = 5,
                horizon: float = 0.0) -> Dict:
    """Rise, transit and set times by scanning altitude."""
    curve = altaz_curve(ra, dec, lat, lon, start, hours, step_min)
    alts = [a for _, a in curve]
    times = [t for t, _ in curve]
    if not alts:
        return {}
    imax = int(np.argmax(alts))
    rise = set_ = None
    for i in range(1, len(alts)):
        if alts[i - 1] < horizon <= alts[i] and rise is None:
            rise = times[i]
        if alts[i - 1] >= horizon > alts[i]:
            set_ = times[i]
    return {
        "rise": rise, "set": set_, "transit": times[imax],
        "max_alt": round(float(max(alts)), 2),
        "min_alt": round(float(min(alts)), 2),
        "curve": curve,
    }


def moon_phases(start: datetime, days: int = 60) -> List[Dict]:
    """Upcoming principal moon phases."""
    _ensure_ephemeris()
    import astropy.units as u
    from astropy.coordinates import get_body, get_sun
    from astropy.time import Time

    out: List[Dict] = []
    prev_bucket = None
    prev_t = None
    for i in range(0, days * 8 + 1):
        t = Time(start + timedelta(hours=i * 3))
        moon = get_body("moon", t)
        sun = get_sun(t)
        elong = float(moon.separation(sun).deg)
        # 0 = new, 180 = full; bucket into the four principal phases
        if elong < 12:
            bucket = "新月"
        elif elong > 168:
            bucket = "满月"
        elif abs(elong - 90) < 8:
            waxing = ((float(moon.ra.deg) - float(sun.ra.deg)) % 360.0) < 180.0
            bucket = "上弦月" if waxing else "下弦月"
        else:
            continue
        if bucket != prev_bucket:
            out.append({"phase": bucket, "time": (start + timedelta(hours=i * 3)).isoformat(),
                        "elongation": round(elong, 1)})
            prev_bucket = bucket
            if len(out) >= 10:
                break
    return out
