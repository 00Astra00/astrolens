"""Place-name lookup so the observing site can be chosen instead of typed.

Uses Open-Meteo's geocoding API — the same provider and licence as the weather
layer (CC BY 4.0), no API key, and it returns Chinese names when asked for them.
Nothing is cached to disk: a search is a user action, not a background poll.

The site coordinates themselves stay a *setting*; this module only answers
"where is this place?".

Verified against the live API (2026-09): ``name=广州`` returns
``23.1167, 113.25, Asia/Shanghai``; ``name=Lijiang`` returns four candidates
with 丽江市 first; a nonsense query returns zero results rather than an error.
There is **no reverse lookup** — see the note on :func:`search`.
"""
from __future__ import annotations

from typing import Dict, List

import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
SOURCE = "Open-Meteo Geocoding (CC BY 4.0)"

#: shown when the user has no idea what to type
POPULAR = [
    "北京", "上海", "广州", "深圳", "成都", "杭州", "南京", "武汉",
    "西安", "重庆", "昆明", "拉萨", "乌鲁木齐", "哈尔滨", "三亚", "丽江",
]


def search(name: str, count: int = 8, lang: str = "zh") -> Dict:
    """Forward-geocode ``name``; returns the candidate list.

    The API is forward-only: passing coordinates as ``name`` (a trick that would
    give a reverse lookup) returns nothing, which was measured rather than
    assumed. So a place opened by browser geolocation keeps its coordinates and
    the user names it, instead of the app inventing a name for them.
    """
    name = (name or "").strip()
    if len(name) < 1:
        return {"ok": True, "items": [], "source": SOURCE, "popular": POPULAR}
    params = {"name": name, "count": max(1, min(20, count)),
              "language": lang, "format": "json"}
    try:
        with httpx.Client(timeout=25.0, trust_env=False) as c:
            r = c.get(GEOCODE_URL, params=params)
            r.raise_for_status()
            js = r.json()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "items": [], "source": SOURCE,
                "error": f"地名服务不可用：{type(e).__name__}: {str(e)[:120]}"}

    items: List[Dict] = []
    for it in (js.get("results") or []):
        try:
            lat, lon = float(it["latitude"]), float(it["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        label = "、".join(x for x in (it.get("name"),
                                      it.get("admin1"),
                                      it.get("country")) if x)
        items.append({
            "name": it.get("name") or "",
            "admin1": it.get("admin1") or "",
            "country": it.get("country") or "",
            "label": label,
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "elevation": it.get("elevation"),
            "timezone": it.get("timezone") or "",
            "feature": it.get("feature_code") or "",
            "population": it.get("population"),
        })
    return {"ok": True, "items": items, "source": SOURCE, "popular": POPULAR}
