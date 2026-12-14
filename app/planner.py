"""Observation planning: what can I shoot tonight?"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .astro import D2R, R2D, angsep, gnomonic_forward

# --------------------------------------------------------------- astronomy
def julian_date(dt: datetime) -> float:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    y, m = dt.year, dt.month
    d = dt.day + (dt.hour + dt.minute / 60.0 + dt.second / 3600.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + b - 1524.5


def sun_ra_dec(dt: datetime) -> Tuple[float, float]:
    """Low precision solar position (adequate for twilight estimates)."""
    n = julian_date(dt) - 2451545.0
    L = (280.460 + 0.9856474 * n) % 360.0
    g = math.radians((357.528 + 0.9856003 * n) % 360.0)
    lam = math.radians(L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.0000004 * n)
    ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360.0
    dec = math.degrees(math.asin(math.sin(eps) * math.sin(lam)))
    return ra, dec


def moon_ra_dec_phase(dt: datetime) -> Dict:
    """Low precision lunar position and illuminated fraction."""
    n = julian_date(dt) - 2451545.0
    L = math.radians((218.316 + 13.176396 * n) % 360.0)
    M = math.radians((134.963 + 13.064993 * n) % 360.0)
    F = math.radians((93.272 + 13.229350 * n) % 360.0)
    lam = L + math.radians(6.289) * np.sin(M)
    beta = math.radians(5.128) * np.sin(F)
    eps = math.radians(23.439 - 0.0000004 * n)
    ra = math.degrees(math.atan2(math.sin(lam) * math.cos(eps) - math.tan(beta) * math.sin(eps),
                                 math.cos(lam))) % 360.0
    dec = math.degrees(math.asin(math.sin(beta) * math.cos(eps) +
                                 math.cos(beta) * math.sin(eps) * math.sin(lam)))
    # phase angle from Sun-Moon elongation
    sra, sdec = sun_ra_dec(dt)
    elong = angsep(sra, sdec, ra, dec)
    frac = (1.0 - math.cos(math.radians(elong))) / 2.0
    waxing = ((ra - sra) % 360.0) < 180.0
    return {"ra": ra, "dec": dec, "illum": frac, "elongation": elong,
            "phase": _phase_name(frac, waxing), "waxing": waxing}


def _phase_name(frac: float, waxing: bool) -> str:
    if frac < 0.02:
        return "新月"
    if frac > 0.98:
        return "满月"
    if abs(frac - 0.5) < 0.06:
        return "上弦月" if waxing else "下弦月"
    if frac < 0.5:
        return "娥眉月" if waxing else "残月"
    return "盈凸月" if waxing else "亏凸月"


def lst_hours(dt: datetime, lon_deg: float) -> float:
    """Local sidereal time in hours."""
    jd = julian_date(dt)
    T = (jd - 2451545.0) / 36525.0
    gmst = 280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * T * T
    return ((gmst + lon_deg) % 360.0) / 15.0


def altaz(ra_deg: float, dec_deg: float, lat: float, lon: float,
          dt: datetime) -> Tuple[float, float]:
    """Altitude / azimuth in degrees."""
    ha = math.radians((lst_hours(dt, lon) * 15.0 - ra_deg) % 360.0)
    if ha > math.pi:
        ha -= 2 * math.pi
    d = math.radians(dec_deg)
    p = math.radians(lat)
    alt = math.asin(math.sin(d) * math.sin(p) + math.cos(d) * math.cos(p) * math.cos(ha))
    az = math.atan2(-math.sin(ha) * math.cos(d),
                    math.sin(d) * math.cos(p) - math.cos(d) * math.sin(p) * math.cos(ha))
    return math.degrees(alt), (math.degrees(az) + 180.0) % 360.0


def airmass(alt_deg: float) -> float:
    if alt_deg <= 0:
        return 99.0
    z = math.radians(90.0 - alt_deg)
    return 1.0 / (math.cos(z) + 0.50572 * (96.07995 - (90.0 - alt_deg)) ** -1.6364)


def twilight_windows(lat: float, lon: float, day: datetime,
                     sun_alt: float = -18.0) -> List[Dict]:
    """Find evening and morning astronomical twilight for the local night."""
    out = []
    t = day.replace(hour=12, minute=0, second=0, microsecond=0)
    prev_alt = None
    for step in range(0, 24 * 60, 10):
        tt = t + timedelta(minutes=step)
        sra, sdec = sun_ra_dec(tt)
        a, _ = altaz(sra, sdec, lat, lon, tt)
        if prev_alt is not None:
            if prev_alt > sun_alt >= a:
                out.append({"kind": "dusk", "time": tt})
            elif prev_alt <= sun_alt < a:
                out.append({"kind": "dawn", "time": tt})
        prev_alt = a
    return out


def night_window(lat: float, lon: float, day: datetime) -> Tuple[datetime, datetime, str]:
    """Return (start, end, note) of the useful dark window for that night."""
    tw = twilight_windows(lat, lon, day)
    dusk = next((x["time"] for x in tw if x["kind"] == "dusk"), None)
    dawn = next((x["time"] for x in tw if x["kind"] == "dawn"
                 and (dusk is None or x["time"] > dusk)), None)
    if dusk and dawn:
        return dusk, dawn, "天文暗夜"
    if dusk and not dawn:
        # polar-ish or data gap: assume 6h
        return dusk, dusk + timedelta(hours=8), "近似（未找到天亮时刻）"
    t0 = day.replace(hour=20, minute=0, second=0, microsecond=0)
    return t0, t0 + timedelta(hours=9), "未能计算天文暗夜，使用 20:00 起 9 小时"


def moonless_window(lat: float, lon: float, day: datetime) -> Optional[Tuple[datetime, datetime]]:
    """Simplified: time span where the Moon is below the horizon."""
    start, end, _ = night_window(lat, lon, day)
    t = start
    below, runs, cur = [], [], None
    while t <= end:
        m = moon_ra_dec_phase(t)
        a, _ = altaz(m["ra"], m["dec"], lat, lon, t)
        if a < -5:
            if cur is None:
                cur = t
        else:
            if cur is not None:
                runs.append((cur, t))
                cur = None
        t += timedelta(minutes=15)
    if cur is not None:
        runs.append((cur, end))
    if not runs:
        return None
    return max(runs, key=lambda r: (r[1] - r[0]).total_seconds())


# ------------------------------------------------------------- target list
POPULAR = [
    # (catalogue name, minimum useful aperture hint, Chinese note)
    "NGC1976", "NGC0224", "NGC5194", "NGC3031", "NGC3034", "NGC253", "NGC891",
    "NGC4565", "NGC3628", "NGC4038", "NGC5128", "NGC5139", "NGC6205", "NGC7078",
    "NGC104", "NGC869", "NGC884", "NGC1432", "NGC2237", "NGC2264", "NGC7000",
    "NGC6960", "NGC6992", "NGC6888", "NGC7023", "NGC7293", "NGC6853", "NGC6543",
    "NGC6720", "NGC1952", "NGC3587", "NGC7635", "NGC281", "NGC1499", "NGC3372",
    "NGC6334", "NGC6357", "NGC6302", "NGC3132", "NGC2392", "NGC3242", "NGC2683",
    "NGC2903", "IC0434", "IC1396", "IC1805", "IC1848", "IC405", "IC443",
    "IC5146", "IC5070", "IC2118",
]


def plan_tonight(cat, lat: float, lon: float, when: Optional[datetime] = None,
                 min_alt: float = 25.0, max_airmass: float = 2.0,
                 bortle: int = 8, shot_names: Sequence[str] = (),
                 limit: int = 25, fov_deg: Optional[float] = None,
                 forecast: Optional[Dict] = None, extra_names: Sequence[str] = ()) -> Dict:
    when = when or datetime.now().astimezone()
    if forecast and forecast.get("ok"):
        from .weather import _site_timezone
        when = when.astimezone(_site_timezone(forecast))
    day = when
    if when.hour < 12 and when < night_window(lat, lon, when - timedelta(days=1))[1]:
        day = when - timedelta(days=1)
    start, end, note = night_window(lat, lon, day)
    mid = start + (end - start) / 2
    moon = moon_ra_dec_phase(mid)
    dark = moonless_window(lat, lon, day)
    if dark and dark[1] <= when:
        dark = None
    w0, w1 = dark if dark else (start, end)
    w0 = max(w0, start, when)
    w1 = min(w1, end)

    shot = {s.upper() for s in shot_names}
    weather_hours = {h["time"][:13]: h.get("score") for h in (forecast or {}).get("hours", [])}
    def sky_score(sample):
        value = weather_hours.get(sample[0].strftime("%Y-%m-%dT%H"))
        return sample[1] / 90 * 60 + (value * 0.4 if value is not None else 20)
    rows = []
    for name in dict.fromkeys([*POPULAR, *extra_names]):
        o = cat.dso_by_name.get(name)
        if not o:
            continue
        samples = []
        t = w0
        while t <= w1:
            a, az = altaz(o["ra"], o["dec"], lat, lon, t)
            samples.append((t, a, az))
            t += timedelta(minutes=20)
        if not samples:
            continue
        good = [s for s in samples if s[1] >= min_alt and airmass(s[1]) <= max_airmass]
        if not good:
            continue
        best = max(good, key=sky_score)
        am = airmass(best[1])
        if am > max_airmass:
            continue
        # how long is it above min_alt?
        window = (good[0][0], good[-1][0]) if good else (best[0], best[0])
        sep_moon = angsep(moon["ra"], moon["dec"], o["ra"], o["dec"])
        mag = o.get("mag_v") if o.get("mag_v") is not None else o.get("mag_b")
        size = o.get("majax") or 0.0

        score = 0.0
        score += min(best[1], 70.0) / 70.0 * 35.0                # altitude
        score += max(0.0, 1.0 - abs(am - 1.0) / 1.0) * 10.0      # airmass
        if moon["illum"] > 0.15:
            score += min(sep_moon / 90.0, 1.0) ** 0.7 * (25.0 * moon["illum"])
        else:
            score += 20.0
        if mag is not None:
            score += max(0.0, min(1.0, (10.5 - mag) / 6.0)) * 18.0
        else:
            score += 5.0
        if size >= 0.05:
            score += min(size / 1.2, 1.0) * 12.0
        if o.get("messier"):
            score += 6.0
        if o["name"].upper() in shot:
            score -= 55.0                                        # already captured
        # reward objects that are high early in the night (more practical)
        early = [s for s in samples if s[0] <= window[0] + (window[1] - window[0]) * 0.25]
        if early and max(s[1] for s in early) >= min_alt + 8:
            score += 4.0
        reasons = [f"建议时刻高度 {best[1]:.0f}°，大气质量 {am:.2f}", f"与月亮相距 {sep_moon:.0f}°"]
        weather_score = weather_hours.get(best[0].strftime("%Y-%m-%dT%H"))
        if weather_score is not None:
            score += (weather_score - 50) * 0.35
            reasons.append(f"该时段天况评分 {weather_score}/100" + ("，不建议开拍" if weather_score < 30 else ""))
        if fov_deg:
            if size > fov_deg:
                score -= 25
                reasons.append("目标长轴超过设备横向视场，需调整构图")
            elif size and size < fov_deg * 0.08:
                score -= 8
                reasons.append("目标在当前设备视场内较小")
            else:
                reasons.append("尺寸初步适配设备，仍需星图确认构图")
        if bortle > 4 and (str(o.get("type", "")).startswith("G") or (mag is not None and mag > 8)):
            score -= (bortle - 4) * 3
            reasons.append(f"B{bortle} 光害下，暗弱目标拍摄难度较高")
        if o["name"].upper() in shot:
            reasons.append("已拍过，推荐优先级已降低")
        rows.append({
            "name": o["name"], "label": o["label"], "zh": o.get("zh") or "",
            "common": o.get("common") or "", "type_zh": o.get("type_zh"),
            "ra": o["ra"], "dec": o["dec"],
            "max_alt": round(max(s[1] for s in samples), 1), "airmass": round(am, 2),
            "best_time": best[0].strftime("%H:%M"),
            "best_at": best[0].isoformat(), "weather_score": weather_score,
            "reasons": reasons,
            "window": [window[0].strftime("%H:%M"), window[1].strftime("%H:%M")],
            "moon_sep": round(sep_moon, 1), "mag": mag,
            "size_deg": size, "ly": o.get("ly"),
            "score": round(score, 1),
            "already_shot": o["name"].upper() in shot,
        })
    rows.sort(key=lambda r: r["score"], reverse=True)

    return {
        "date": day.strftime("%Y-%m-%d"),
        "location": {"lat": lat, "lon": lon},
        "night": {"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M"),
                  "note": note},
        "dark_window": {"start": w0.strftime("%H:%M"), "end": w1.strftime("%H:%M"),
                        "moonless": dark is not None},
        "moon": {"phase": moon["phase"], "illum": round(moon["illum"] * 100),
                 "ra": round(moon["ra"], 3), "dec": round(moon["dec"], 3)},
        "bortle": bortle,
        "targets": rows[:limit],
        "total_candidates": len(rows),
        "weather_available": any(v is not None for v in weather_hours.values()),
        "weather_note": "已结合逐小时天况；排序为经验建议" if any(v is not None for v in weather_hours.values())
                        else "暂无可用天气评分，仅按天文条件和设备筛选",
    }


def messier_progress(cat, shot_names: Sequence[str]) -> Dict:
    shot = {str(s).upper() for s in shot_names}
    done = []
    for m in range(1, 111):
        o = cat.messier.get(m)
        if not o:
            continue
        hit = (o["name"].upper() in shot or o["label"].upper() in shot
               or f"M{m}" in shot or f"M{m:03d}" in shot)
        done.append({"m": m, "name": o["name"], "label": o["label"],
                     "zh": o.get("zh") or "", "done": bool(hit)})
    return {"total": len(done), "captured": sum(1 for d in done if d["done"]),
            "items": done}
