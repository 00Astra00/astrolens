"""Observing weather from Open-Meteo (no API key required)."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .config import DATA_DIR

API = "https://api.open-meteo.com/v1/forecast"
CACHE_PATH = os.path.join(DATA_DIR, "weather_cache.json")
CACHE_TTL = 1800.0  # 30 minutes

_lock = threading.Lock()


def _cache_get(key: str):
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        hit = d.get(key)
        if hit and time.time() - hit.get("_t", 0) < CACHE_TTL:
            return hit.get("data")
    except Exception:  # noqa: BLE001
        pass
    return None


def _cache_put(key: str, data):
    try:
        d = {}
        if os.path.exists(CACHE_PATH):
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
        d[key] = {"_t": time.time(), "data": data}
        if len(d) > 40:
            for k in sorted(d, key=lambda k: d[k].get("_t", 0))[:20]:
                d.pop(k, None)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


def observing_score(cloud: Optional[float], humidity: Optional[float],
                    temp: Optional[float], dew: Optional[float],
                    wind: Optional[float], precip: Optional[float],
                    visibility: Optional[float] = None) -> Dict:
    """Turn raw meteorology into an amateur-friendly 0-100 score.

    Weighting follows what actually ruins a session, in order: cloud, then
    transparency (humidity / dew point), then wind, then rain risk.
    """
    notes: List[str] = []
    score = 100.0

    if cloud is None:
        return {"score": None, "label": "未知", "notes": ["缺少云量数据"]}

    cloud = max(0.0, min(100.0, cloud))
    cloud_pen = (cloud / 100.0) ** 1.35 * 70.0
    score -= cloud_pen
    if cloud < 15:
        notes.append("几乎无云")
    elif cloud < 40:
        notes.append("少云")
    elif cloud < 70:
        notes.append("多云，需要挑时机")
    else:
        notes.append("云量很大")

    if humidity is not None:
        if humidity > 90:
            score -= 18
            notes.append("湿度极高，镜面容易结露")
        elif humidity > 80:
            score -= 9
            notes.append("湿度偏高，注意防露")

    if temp is not None and dew is not None:
        spread = temp - dew
        if spread < 1.5:
            score -= 14
            notes.append(f"气温与露点仅差 {spread:.1f}℃，极可能起雾")
        elif spread < 3.0:
            score -= 7
            notes.append(f"露点差 {spread:.1f}℃，有起雾风险")

    if wind is not None:
        if wind > 10:
            score -= 20
            notes.append(f"风速 {wind:.0f} m/s，不适合长焦拍摄")
        elif wind > 6:
            score -= 10
            notes.append(f"风速 {wind:.0f} m/s，需注意抖动")
        elif wind > 3:
            score -= 3

    if precip is not None and precip > 30:
        score -= min(25.0, precip * 0.25)
        notes.append(f"降水概率 {precip:.0f}%")

    if visibility is not None and visibility < 10000:
        score -= 6
        notes.append("能见度偏低，大气透明度差")

    score = max(0.0, min(100.0, score))
    if score >= 85:
        label = "极佳"
    elif score >= 70:
        label = "不错"
    elif score >= 50:
        label = "一般"
    elif score >= 30:
        label = "较差"
    else:
        label = "不适合"
    return {"score": round(score), "label": label, "notes": notes}


def forecast(lat: float, lon: float, hours: int = 48,
             now: Optional[datetime] = None) -> Dict:
    # Version the cache so old scores using km/h as m/s are never reused.
    key = f"v2:{lat:.3f},{lon:.3f}"
    cached = _cache_get(key)
    if cached:
        return _forecast_view({**cached, "cached": True}, hours, now)

    params = {
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "hourly": ",".join([
            "cloud_cover", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high",
            "relative_humidity_2m", "temperature_2m", "dew_point_2m",
            "wind_speed_10m", "precipitation_probability", "visibility",
            "apparent_temperature",
        ]),
        "forecast_days": "4", "timezone": "auto", "wind_speed_unit": "kmh",
    }
    try:
        with httpx.Client(timeout=25.0, trust_env=False) as c:
            r = c.get(API, params=params)
            r.raise_for_status()
            js = r.json()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"无法获取天气数据：{type(e).__name__}",
                "hours": [], "note": "检查网络连接；本地星图与解算不受影响"}

    h = js.get("hourly") or {}
    times = h.get("time") or []
    rows = []
    for i, t in enumerate(times):
        def g(k):
            v = (h.get(k) or [None] * len(times))[i]
            return float(v) if v is not None else None

        cloud = g("cloud_cover")
        wind = g("wind_speed_10m")
        s = observing_score(cloud, g("relative_humidity_2m"), g("temperature_2m"),
                            g("dew_point_2m"), wind / 3.6 if wind is not None else None,
                            g("precipitation_probability"), g("visibility"))
        rows.append({
            "time": t,
            "cloud": cloud,
            "cloud_low": g("cloud_cover_low"),
            "cloud_mid": g("cloud_cover_mid"),
            "cloud_high": g("cloud_cover_high"),
            "humidity": g("relative_humidity_2m"),
            "temp": g("temperature_2m"),
            "dew": g("dew_point_2m"),
            "wind": wind,
            "precip": g("precipitation_probability"),
            "visibility": g("visibility"),
            **s,
        })

    out = {"ok": True, "timezone": js.get("timezone"),
           "utc_offset_seconds": js.get("utc_offset_seconds", 0), "wind_unit": "km/h",
           "lat": js.get("latitude"), "lon": js.get("longitude"),
           "hours": rows, "cached": False,
           "source": "Open-Meteo (CC BY 4.0)"}
    _cache_put(key, {k: v for k, v in out.items() if k != "cached"})
    return _forecast_view(out, hours, now)


def _site_timezone(fc: Dict):
    try:
        return ZoneInfo(fc.get("timezone") or "UTC")
    except ZoneInfoNotFoundError:
        # Windows may have no IANA database; use the provider's local offset.
        return timezone(timedelta(seconds=fc.get("utc_offset_seconds", 0)))


def _forecast_view(fc: Dict, hours: int, now: Optional[datetime]) -> Dict:
    now = (now or datetime.now(timezone.utc)).astimezone(_site_timezone(fc))
    night = _night_summary(fc, now=now)
    rows = [r for r in fc["hours"] if datetime.fromisoformat(r["time"]).replace(
        tzinfo=now.tzinfo) + timedelta(hours=1) > now]
    return {**fc, "hours": rows[:hours], "night": night}


def night_summary(lat: float, lon: float, date: Optional[str] = None) -> Dict:
    """Score the current or upcoming astronomical night at the observing site."""
    fc = forecast(lat, lon, 72)
    if not fc.get("ok"):
        return {"ok": False, "error": fc.get("error"), "hours": []}
    return _night_summary(fc, date=date) if date else fc["night"]


def _night_summary(fc: Dict, date: Optional[str] = None,
                   now: Optional[datetime] = None) -> Dict:
    from .planner import night_window

    tz = _site_timezone(fc)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    day = datetime.fromisoformat(date).replace(tzinfo=tz) if date else now
    if not date and now.hour < 12:
        previous = now - timedelta(days=1)
        if now < night_window(fc["lat"], fc["lon"], previous)[1]:
            day = previous
    start, end, note = night_window(fc["lat"], fc["lon"], day)
    picked = []
    for row in fc["hours"]:
        t = datetime.fromisoformat(row["time"]).replace(tzinfo=tz)
        if t < end and t + timedelta(hours=1) > max(start, now):
            picked.append(row)

    scored = [r for r in picked if r.get("score") is not None]
    if scored:
        best = max(scored, key=lambda r: r["score"])
        avg = sum(r["score"] for r in scored) / len(scored)
    else:
        best, avg = None, None
    return {"ok": True, "date": day.strftime("%Y-%m-%d"), "hours": picked,
            "start": start.isoformat(), "end": end.isoformat(), "note": note,
            "best_hour": best["time"] if best else None,
            "best_score": best["score"] if best else None,
            "avg_score": round(avg) if avg is not None else None,
            "summary": (best or {}).get("notes", [])}
