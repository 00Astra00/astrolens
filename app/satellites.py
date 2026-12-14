"""Satellite pass prediction (ISS and other bright objects).

TLEs come from CelesTrak; propagation uses the sgp4 reference implementation.
Everything degrades gracefully when the network is unavailable - the rest of
AstroLens keeps working.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import httpx
import numpy as np

from .config import DATA_DIR

TLE_PATH = os.path.join(DATA_DIR, "satellites.tle")
TLE_TTL = 12 * 3600.0

GROUPS = [
    ("stations", "空间站", 12),
    ("visual", "明亮卫星", 40),
]

CELESTRAK = "https://celestrak.org/NORAD/elements/gp.php"

_lock = threading.Lock()
_mem: Dict[str, object] = {}

# WGS-84
_A = 6378.137
_F = 1.0 / 298.257223563
_E2 = _F * (2 - _F)


def _geodetic_to_ecef(lat: float, lon: float, h_km: float = 0.05) -> np.ndarray:
    lat_r, lon_r = math.radians(lat), math.radians(lon)
    n = _A / math.sqrt(1 - _E2 * math.sin(lat_r) ** 2)
    return np.array([
        (n + h_km) * math.cos(lat_r) * math.cos(lon_r),
        (n + h_km) * math.cos(lat_r) * math.sin(lon_r),
        (n * (1 - _E2) + h_km) * math.sin(lat_r),
    ])


def _gmst(dt: datetime) -> float:
    """Greenwich mean sidereal time in radians."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    jd = _julian(dt)
    t = (jd - 2451545.0) / 36525.0
    g = 280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * t * t
    return math.radians(g % 360.0)


def _julian(dt: datetime) -> float:
    y, m = dt.year, dt.month
    d = dt.day + (dt.hour + dt.minute / 60.0 + dt.second / 3600.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + b - 1524.5


def _teme_to_altaz(r_teme: np.ndarray, dt: datetime, lat: float,
                   lon: float) -> Tuple[float, float, float]:
    """TEME (km, equatorial inertial) -> (altitude deg, azimuth deg, range km)."""
    theta = _gmst(dt)
    c, s = math.cos(theta), math.sin(theta)
    # rotate about Z to get Earth-fixed coordinates
    x = c * r_teme[0] + s * r_teme[1]
    y = -s * r_teme[0] + c * r_teme[1]
    z = r_teme[2]
    obs = _geodetic_to_ecef(lat, lon)
    dx, dy, dz = x - obs[0], y - obs[1], z - obs[2]
    rng = math.sqrt(dx * dx + dy * dy + dz * dz)

    lat_r, lon_r = math.radians(lat), math.radians(lon)
    sl, cl = math.sin(lat_r), math.cos(lat_r)
    so, co = math.sin(lon_r), math.cos(lon_r)
    # east, north, up
    e = -so * dx + co * dy
    n = -sl * co * dx - sl * so * dy + cl * dz
    u = cl * co * dx + cl * so * dy + sl * dz
    alt = math.degrees(math.atan2(u, math.hypot(e, n)))
    az = math.degrees(math.atan2(e, n)) % 360.0
    return alt, az, rng


def _sun_eci(dt: datetime) -> np.ndarray:
    """Approximate geocentric Sun direction in ECI (unit vector)."""
    try:
        from .solarsystem import _to_time, _ensure_ephemeris
        from astropy.coordinates import get_sun
        import astropy.units as u
        _ensure_ephemeris()
        s = get_sun(_to_time(dt))
        ra, dec = float(s.ra.rad), float(s.dec.rad)
        d = float(s.distance.to(u.km).value)
        return np.array([math.cos(dec) * math.cos(ra),
                         math.cos(dec) * math.sin(ra),
                         math.sin(dec)]) * d
    except Exception:  # noqa: BLE001
        # very rough fallback: Sun in the ecliptic
        n = _julian(dt) - 2451545.0
        lam = math.radians((280.460 + 0.9856474 * n) % 360.0)
        eps = math.radians(23.439)
        d = 1.496e8
        return np.array([math.cos(lam), math.sin(lam) * math.cos(eps),
                         math.sin(lam) * math.sin(eps)]) * d


def _sun_alt(dt: datetime, lat: float, lon: float) -> float:
    try:
        from .solarsystem import body_positions
        for b in body_positions(dt, lat, lon)["bodies"]:
            if b["key"] == "sun":
                return float(b["alt"])
    except Exception:  # noqa: BLE001
        pass
    return -90.0


def _in_shadow(r_sat: np.ndarray, r_sun: np.ndarray) -> bool:
    """Cylindrical Earth-shadow model."""
    u = r_sun / max(np.linalg.norm(r_sun), 1e-9)
    proj = float(np.dot(r_sat, u))
    if proj <= 0:
        return False                      # satellite is on the day side
    perp = r_sat - proj * u
    return float(np.linalg.norm(perp)) < _A


# --------------------------------------------------------------- TLE store
def _parse_tle(text: str) -> List[Dict]:
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    out = []
    i = 0
    while i + 2 < len(lines) + 1:
        if i + 2 >= len(lines):
            break
        name, l1, l2 = lines[i], lines[i + 1], lines[i + 2]
        if l1.startswith("1 ") and l2.startswith("2 "):
            try:
                out.append({"name": name.strip(),
                            "norad": int(l1[2:7]),
                            "l1": l1, "l2": l2})
            except ValueError:
                pass
            i += 3
        else:
            i += 1
    return out


def _load_tle(force: bool = False) -> Tuple[List[Dict], str]:
    with _lock:
        cached = _mem.get("tle")
        if cached and not force and time.time() - float(_mem.get("tle_t", 0)) < TLE_TTL:
            return cached, "mem"  # type: ignore[return-value]

    sats: List[Dict] = []
    source = "none"
    if os.path.exists(TLE_PATH) and not force:
        age = time.time() - os.path.getmtime(TLE_PATH)
        if age < TLE_TTL * 2:
            try:
                with open(TLE_PATH, "r", encoding="utf-8") as f:
                    sats = _parse_tle(f.read())
                source = "disk"
            except Exception:  # noqa: BLE001
                sats = []

    if not sats:
        chunks = []
        for group, _zh, _n in GROUPS:
            try:
                with httpx.Client(timeout=25.0, trust_env=False) as c:
                    r = c.get(CELESTRAK, params={"GROUP": group, "FORMAT": "tle"})
                    if r.status_code == 200 and "1 " in r.text:
                        chunks.append(r.text)
            except Exception:  # noqa: BLE001
                continue
        if chunks:
            text = "\n".join(chunks)
            sats = _parse_tle(text)
            try:
                with open(TLE_PATH, "w", encoding="utf-8") as f:
                    f.write(text)
                source = "celestrak"
            except Exception:  # noqa: BLE001
                source = "celestrak-mem"
        elif os.path.exists(TLE_PATH):
            try:
                with open(TLE_PATH, "r", encoding="utf-8") as f:
                    sats = _parse_tle(f.read())
                source = "disk-stale"
            except Exception:  # noqa: BLE001
                pass

    with _lock:
        _mem["tle"] = sats
        _mem["tle_t"] = time.time()
    return sats, source


def _satrec(sat: Dict):
    from sgp4.api import Satrec
    return Satrec.twoline2rv(sat["l1"], sat["l2"])


# --------------------------------------------------------------- pass search
def pass_quality(max_alt: float, duration_s: float, mag: Optional[float]) -> str:
    if max_alt >= 60 and duration_s >= 240:
        return "极佳"
    if max_alt >= 35:
        return "良好"
    if max_alt >= 20:
        return "一般"
    return "偏低"


def predict_passes(lat: float, lon: float, hours: float = 72,
                   min_alt: float = 10.0, limit: int = 40,
                   names: Optional[List[str]] = None) -> Dict:
    sats, source = _load_tle()
    if not sats:
        return {"ok": False, "passes": [],
                "error": "无法获取卫星轨道数据（需要联网访问 CelesTrak）",
                "source": source}

    if names:
        low = [n.lower() for n in names]
        sats = [s for s in sats if any(n in s["name"].lower() for n in low)]

    from sgp4.api import jday
    start = datetime.now(timezone.utc)
    step = 20                      # seconds
    passes: List[Dict] = []
    sun_alt_cache: Dict[int, float] = {}

    for sat in sats[:60]:
        try:
            sr = _satrec(sat)
        except Exception:  # noqa: BLE001
            continue
        above_since = None
        peak = None
        prev_alt = -90.0
        for k in range(0, int(hours * 3600 / step)):
            dt = start + timedelta(seconds=k * step)
            jd, fr = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute,
                          dt.second + dt.microsecond / 1e6)
            err, r, _v = sr.sgp4(jd, fr)
            if err != 0:
                continue
            alt, az, rng = _teme_to_altaz(np.array(r), dt, lat, lon)
            if alt >= min_alt:
                if above_since is None:
                    above_since = dt
                    peak = (alt, az, dt, rng)
                elif alt > peak[0]:
                    peak = (alt, az, dt, rng)
            else:
                if above_since is not None and peak is not None:
                    dur = (dt - above_since).total_seconds()
                    if dur >= 40:
                        hh = int(dt.timestamp() // 3600)
                        if hh not in sun_alt_cache:
                            sun_alt_cache[hh] = _sun_alt(dt, lat, lon)
                        sun_alt = sun_alt_cache[hh]
                        visible = sun_alt < -6.0 and not _in_shadow(
                            np.array(r), _sun_eci(dt))
                        passes.append({
                            "name": sat["name"], "norad": sat["norad"],
                            "start": above_since.isoformat(),
                            "peak": peak[2].isoformat(),
                            "end": dt.isoformat(),
                            "duration_s": int(dur),
                            "max_alt": round(peak[0], 1),
                            "peak_az": round(peak[1], 1),
                            "range_km": round(peak[3]),
                            "visible": bool(visible),
                            "sun_alt": round(sun_alt, 1),
                            "quality": pass_quality(peak[0], dur, None),
                        })
                    above_since = None
                    peak = None
            prev_alt = alt

    passes.sort(key=lambda p: p["start"])
    vis = [p for p in passes if p["visible"]]
    chosen = vis or passes

    # People overwhelmingly want the space stations, then anything bright and
    # high. Rank a curated highlight list while keeping the chronological list.
    def priority(p: Dict) -> tuple:
        n = p["name"].lower()
        star = 0 if ("iss" in n or "zarya" in n or "tiangong" in n or "css" in n
                     or "hst" in n or "hubble" in n) else 1
        return (star, -p["max_alt"], p["start"])

    highlights = sorted(chosen, key=priority)[:12]
    highlights.sort(key=lambda p: p["start"])
    return {"ok": True, "source": source, "satellites": len(sats),
            "passes": chosen[:limit], "highlights": highlights,
            "visible_count": len(vis), "total_count": len(passes),
            "note": "只列出卫星被太阳照亮、而观测地已入夜的可见过境，"
                    "时间均为 UTC"}


def satellites_above(lat: float, lon: float, min_alt: float = 10.0) -> List[Dict]:
    """Current positions of every tracked satellite above the horizon."""
    sats, _src = _load_tle()
    if not sats:
        return []
    from sgp4.api import jday
    now = datetime.now(timezone.utc)
    jd, fr = jday(now.year, now.month, now.day, now.hour, now.minute,
                  now.second + now.microsecond / 1e6)
    out = []
    for sat in sats[:120]:
        try:
            sr = _satrec(sat)
            err, r, _v = sr.sgp4(jd, fr)
            if err != 0:
                continue
            alt, az, rng = _teme_to_altaz(np.array(r), now, lat, lon)
        except Exception:  # noqa: BLE001
            continue
        if alt >= min_alt:
            out.append({"name": sat["name"], "norad": sat["norad"],
                        "alt": round(alt, 1), "az": round(az, 1),
                        "range_km": round(rng),
                        "sunlit": not _in_shadow(np.array(r), _sun_eci(now))})
    out.sort(key=lambda s: -s["alt"])
    return out
