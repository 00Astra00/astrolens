"""Download the sky-chart reference data (constellation figures, names, Milky Way).

Source: d3-celestial by Olaf Frohn, licensed BSD-3-Clause.
  https://github.com/ofrohn/d3-celestial

Outputs into data/catalogs/:
  constellations.json  - stick figures (RA/Dec polylines) + display names
  milkyway.json        - Milky Way outline polygons (compressed)

Run:  python scripts/fetch_sky_data.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "catalogs")
UA = {"User-Agent": "AstroLens-setup/1.0 (personal astronomy helper)"}

MIRRORS = [
    "https://cdn.jsdelivr.net/gh/ofrohn/d3-celestial@master/data/{}",
    "https://raw.githubusercontent.com/ofrohn/d3-celestial/master/data/{}",
    "https://gitee.com/mirrors_d3-celestial/d3-celestial/raw/master/data/{}",
]

FILES = ["constellations.lines.json", "constellations.json", "mw.json"]


def fetch(name: str):
    last = None
    for m in MIRRORS:
        url = m.format(name)
        try:
            print(f"  GET {url[:110]}")
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if len(data) < 200:
                raise ValueError(f"too small: {len(data)}")
            print(f"    ok {len(data)} bytes")
            return json.loads(data.decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"    failed: {type(e).__name__} {str(e)[:90]}")
            time.sleep(0.5)
    raise RuntimeError(f"all mirrors failed for {name}: {last}")


def main() -> int:
    os.makedirs(OUT, exist_ok=True)

    print("[1/3] constellation stick figures")
    lines = fetch("constellations.lines.json")

    print("[2/3] constellation names")
    cons = fetch("constellations.json")

    # ---- compact the stick figures ----------------------------------------
    # d3-celestial uses GeoJSON with [lon, lat] = [RA, Dec] in degrees, where
    # RA is expressed as -180..180 (0 = +RA). We normalise to 0..360 and round
    # to 3 decimals (about 3.6 arcsec) to keep the file small.
    figures = []
    for feat in lines.get("features", []):
        geom = feat.get("geometry") or {}
        paths = []
        if geom.get("type") == "MultiLineString":
            segs = geom.get("coordinates") or []
        else:
            segs = [geom.get("coordinates") or []]
        for seg in segs:
            pts = []
            for p in seg:
                if not p or len(p) < 2:
                    continue
                ra = float(p[0]) % 360.0
                dec = float(p[1])
                pts.append([round(ra, 3), round(dec, 3)])
            if len(pts) >= 2:
                paths.append(pts)
        if paths:
            figures.append({"id": feat.get("id") or "", "paths": paths})

    names = []
    for feat in cons.get("features", []):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        pos = props.get("display") or props.get("name")
        if not pos:
            coords = geom.get("coordinates")
            if coords and len(coords) >= 2:
                pos = coords
        if isinstance(pos, (list, tuple)) and len(pos) >= 2:
            names.append({
                "id": feat.get("id") or "",
                "name": props.get("name") or "",
                "zh": props.get("zh") or "",
                "ra": round(float(pos[0]) % 360.0, 3),
                "dec": round(float(pos[1]), 3),
                "rank": props.get("rank") or 3,
            })

    dest = os.path.join(OUT, "constellations.json")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump({"figures": figures, "names": names,
                   "source": "d3-celestial (BSD-3-Clause)"},
                  f, ensure_ascii=False, separators=(",", ":"))
    print(f"  -> {dest}: {len(figures)} figures, {len(names)} names, "
          f"{os.path.getsize(dest) / 1024:.0f} KB")

    print("[3/3] Milky Way outline")
    try:
        mw = fetch("mw.json")
        polys = []
        for feat in mw.get("features", []):
            geom = feat.get("geometry") or {}
            if geom.get("type") == "Polygon":
                segs = geom.get("coordinates") or []
            elif geom.get("type") == "MultiPolygon":
                segs = [ring for poly in (geom.get("coordinates") or []) for ring in poly]
            else:
                segs = []
            for seg in segs:
                pts = []
                for p in seg:
                    if not p or len(p) < 2:
                        continue
                    pts.append([round(float(p[0]) % 360.0, 2),
                                round(float(p[1]), 2)])
                if len(pts) >= 3:
                    polys.append(pts)
        dest2 = os.path.join(OUT, "milkyway.json")
        with open(dest2, "w", encoding="utf-8") as f:
            json.dump({"polygons": polys,
                       "source": "d3-celestial (BSD-3-Clause)"},
                      f, ensure_ascii=False, separators=(",", ":"))
        print(f"  -> {dest2}: {len(polys)} polygons, "
              f"{os.path.getsize(dest2) / 1024:.0f} KB")
    except Exception as e:  # noqa: BLE001
        print(f"  Milky Way outline unavailable ({e}); the chart will work without it")

    return 0


if __name__ == "__main__":
    sys.exit(main())
