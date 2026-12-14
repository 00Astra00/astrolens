"""Celestial event calendar: meteor showers, moon phases, planet events."""
from __future__ import annotations

import math
import threading
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from .astro import angsep

# Major annual meteor showers. Radiant and ZHR from the IMO working list.
# peak = (month, day) of the typical maximum.
METEOR_SHOWERS = [
    dict(code="QUA", zh="象限仪座流星雨", en="Quadrantids", month=1, day=3,
         ra=230.0, dec=49.0, zhr=110, velocity=41, parent="小行星 2003 EH1",
         active="1月1日–1月5日"),
    dict(code="LYR", zh="天琴座流星雨", en="Lyrids", month=4, day=22,
         ra=271.0, dec=34.0, zhr=18, velocity=49, parent="撒切尔彗星",
         active="4月16日–4月25日"),
    dict(code="ETA", zh="宝瓶座 η 流星雨", en="Eta Aquariids", month=5, day=6,
         ra=338.0, dec=-1.0, zhr=50, velocity=66, parent="哈雷彗星",
         active="4月19日–5月28日"),
    dict(code="SDA", zh="宝瓶座 δ 流星雨", en="Delta Aquariids", month=7, day=30,
         ra=340.0, dec=-16.0, zhr=25, velocity=41, parent="96P/Machholz",
         active="7月12日–8月23日"),
    dict(code="CAP", zh="摩羯座 α 流星雨", en="Alpha Capricornids", month=7, day=30,
         ra=307.0, dec=-10.0, zhr=5, velocity=25, parent="169P/NEAT",
         active="7月3日–8月15日"),
    dict(code="PER", zh="英仙座流星雨", en="Perseids", month=8, day=12,
         ra=48.0, dec=58.0, zhr=100, velocity=59, parent="斯威夫特-塔特尔彗星",
         active="7月17日–8月24日"),
    dict(code="DRA", zh="天龙座流星雨", en="Draconids", month=10, day=8,
         ra=262.0, dec=54.0, zhr=10, velocity=20, parent="21P/Giacobini-Zinner",
         active="10月6日–10月10日"),
    dict(code="ORI", zh="猎户座流星雨", en="Orionids", month=10, day=21,
         ra=95.0, dec=16.0, zhr=20, velocity=66, parent="哈雷彗星",
         active="10月2日–11月7日"),
    dict(code="STA", zh="南金牛座流星雨", en="Southern Taurids", month=11, day=5,
         ra=52.0, dec=22.0, zhr=5, velocity=27, parent="恩克彗星",
         active="9月10日–11月20日"),
    dict(code="NTA", zh="北金牛座流星雨", en="Northern Taurids", month=11, day=12,
         ra=58.0, dec=22.0, zhr=5, velocity=29, parent="恩克彗星",
         active="10月13日–12月2日"),
    dict(code="LEO", zh="狮子座流星雨", en="Leonids", month=11, day=17,
         ra=152.0, dec=22.0, zhr=15, velocity=71, parent="坦普尔-塔特尔彗星",
         active="11月6日–11月30日"),
    dict(code="GEM", zh="双子座流星雨", en="Geminids", month=12, day=14,
         ra=112.0, dec=33.0, zhr=150, velocity=35, parent="小行星 3200 Phaethon",
         active="12月4日–12月20日"),
    dict(code="URS", zh="小熊座流星雨", en="Ursids", month=12, day=22,
         ra=217.0, dec=76.0, zhr=10, velocity=33, parent="8P/塔特尔彗星",
         active="12月17日–12月26日"),
]

_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: float, producer):
    now = _time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = producer()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def _moon_illum_at(when: datetime, lat: float, lon: float) -> Optional[float]:
    try:
        from .solarsystem import body_positions
        d = body_positions(when, lat, lon)
        for b in d["bodies"]:
            if b["key"] == "moon":
                return float(b.get("illum") or 0.0)
    except Exception:  # noqa: BLE001
        pass
    return None


def next_meteor_showers(when: Optional[datetime] = None, count: int = 5,
                        lat: float = 39.9, lon: float = 116.4) -> List[Dict]:
    when = when or datetime.now(timezone.utc)
    out = []
    for s in METEOR_SHOWERS:
        for year in (when.year, when.year + 1, when.year - 1):
            try:
                peak = datetime(year, s["month"], s["day"], 12, 0,
                                tzinfo=timezone.utc)
            except ValueError:
                continue
            days = (peak - when).total_seconds() / 86400.0
            if days >= -1.5:
                illum = _moon_illum_at(peak, lat, lon)
                # peak altitude at local midnight-ish (approximate)
                out.append({
                    **{k: v for k, v in s.items() if k not in ("month", "day")},
                    "date": peak.date().isoformat(),
                    "days_away": round(days, 1),
                    "moon_illum": round(illum * 100) if illum is not None else None,
                    "moon_note": _moon_note(illum),
                })
                break
    out.sort(key=lambda x: x["days_away"])
    return out[:count]


def _moon_note(illum: Optional[float]) -> str:
    if illum is None:
        return "月光影响未知"
    if illum < 0.15:
        return "月光影响很小，条件极佳"
    if illum < 0.4:
        return "月光影响较小"
    if illum < 0.7:
        return "月光有一定影响"
    return "接近满月，月光干扰明显"


def moon_phases_next(when: Optional[datetime] = None, days: int = 90) -> List[Dict]:
    when = when or datetime.now(timezone.utc)
    key = f"moonphase:{when.date()}:{days}"

    def build():
        from .solarsystem import moon_phases
        try:
            return moon_phases(when, days)
        except Exception:  # noqa: BLE001
            return []

    return _cached(key, 3600, build)


def planet_events(when: Optional[datetime] = None, days: int = 420) -> List[Dict]:
    """Next opposition (outer planets) / greatest elongation (inner planets)."""
    when = when or datetime.now(timezone.utc)
    key = f"planetevent:{when.date()}"

    def build():
        from .solarsystem import _to_time, _ensure_ephemeris, PLANET_SPEC
        import astropy.units as u
        from astropy.coordinates import get_body, get_sun
        _ensure_ephemeris()

        out = []
        step = 3
        inner = {"mercury", "venus"}
        for pkey, (zh, color, *_rest) in PLANET_SPEC.items():
            samples = []
            for i in range(0, days, step):
                t = _to_time(when + timedelta(days=i))
                try:
                    p = get_body(pkey, t)
                    s = get_sun(t)
                    el = angsep(float(p.ra.deg), float(p.dec.deg),
                                float(s.ra.deg), float(s.dec.deg))
                except Exception:  # noqa: BLE001
                    continue
                samples.append((i, el, float(p.ra.deg), float(p.dec.deg),
                                float(p.distance.to(u.au).value)))
            if len(samples) < 8:
                continue
            # find the next local maximum of elongation
            best = None
            for k in range(1, len(samples) - 1):
                if samples[k][1] > samples[k - 1][1] and samples[k][1] >= samples[k + 1][1]:
                    if pkey in inner and samples[k][1] > 60:
                        pass
                    if best is None:
                        best = samples[k]
            if not best:
                continue
            kind = "东大距" if pkey in inner else ("冲日" if best[1] > 150 else "观测良机")
            if pkey in inner:
                s0 = samples[best[0] - 1][1] if best[0] > 0 else best[1]
                kind = "东大距" if (best[1] > s0 or best[1] > 20) else "西大距"
            out.append({
                "planet": pkey, "name": zh, "color": color, "kind": kind,
                "date": (when + timedelta(days=best[0])).date().isoformat(),
                "days_away": best[0],
                "elongation": round(best[1], 1),
                "dist_au": round(best[4], 4),
            })
        out.sort(key=lambda x: x["days_away"])
        return out

    return _cached(key, 21600, build)


def upcoming(when: Optional[datetime] = None, lat: float = 39.9,
             lon: float = 116.4, limit: int = 14) -> Dict:
    """A merged, date-sorted list of what is coming up."""
    when = when or datetime.now(timezone.utc)
    items: List[Dict] = []

    for s in next_meteor_showers(when, 6, lat, lon):
        items.append({
            "kind": "meteor", "date": s["date"], "days_away": s["days_away"],
            "title": s["zh"], "title_en": s["en"],
            "detail": f"ZHR 约 {s['zhr']}，辐射点在 {s['ra']:.0f}°/+{s['dec']:.0f}°，"
                      f"母体 {s['parent']}。{s['moon_note']}",
            "metric": f"ZHR {s['zhr']}",
            "moon": s.get("moon_illum"),
        })

    for p in moon_phases_next(when, 90)[:8]:
        try:
            dt = datetime.fromisoformat(p["time"])
        except Exception:  # noqa: BLE001
            continue
        items.append({
            "kind": "moon", "date": dt.date().isoformat(),
            "days_away": round((dt - when).total_seconds() / 86400.0, 1),
            "title": p["phase"], "title_en": "Moon phase",
            "detail": f"月日距 {p['elongation']:.0f}°",
            "metric": p["phase"],
        })

    for p in planet_events(when)[:8]:
        items.append({
            "kind": "planet", "date": p["date"], "days_away": p["days_away"],
            "title": f"{p['name']}{p['kind']}", "title_en": p["planet"].title(),
            "detail": f"日距角 {p['elongation']:.0f}°，地心距 {p['dist_au']} AU",
            "metric": p["kind"], "color": p["color"],
        })

    items = [i for i in items if i["days_away"] >= -1]
    items.sort(key=lambda x: x["days_away"])
    return {"items": items[:limit], "generated": when.isoformat()}
