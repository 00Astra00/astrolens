"""Build a deep star index for narrow-field plate solving.

The bundled HYG catalogue holds ~117k stars brighter than mag 11.5, which
leaves a 0.5-degree field with only 1-6 stars - far too few for triangle-based
pattern matching. This script harvests a much deeper index from ESA's Gaia
archive (reachable from this machine, whereas several other mirrors are not).

It queries Gaia DR3 in declination bands and keeps stars brighter than a
configurable limit, so typical amateur photographs of any field size have
dozens of usable reference stars.

Output: data/catalogs/stars_deep.npz  (ra, dec, mag)

Run:  python scripts/fetch_gaia_index.py                # full sky, mag <= 13
      python scripts/fetch_gaia_index.py --quick        # brighter subset
      python scripts/fetch_gaia_index.py --probe        # reachability only
"""
from __future__ import annotations

import argparse
import json
import math
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "data", "catalogs", "raw")
OUT = os.path.join(ROOT, "data", "catalogs")
UA = {"User-Agent": "AstroLens-setup/1.0 (personal astronomy helper)"}

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap/sync"
HEIDELBERG_TAP = "https://dc.zah.uni-heidelberg.de/tap/sync"


def log(*a):
    print(*a, flush=True)


def tap_query(base, adql, timeout=600):
    params = {"request": "doQuery", "lang": "ADQL", "format": "csv",
              "maxrec": "2000000", "query": adql}
    url = base + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def probe():
    for label, base in (("ESA Gaia archive", GAIA_TAP),
                        ("Heidelberg Gaia", HEIDELBERG_TAP)):
        try:
            txt = tap_query(base, "SELECT TOP 1 ra, dec, phot_g_mean_mag FROM "
                                  "gaiadr3.gaia_source", timeout=40)
            ok = "ra" in txt.lower()
            log(f"  {'OK  ' if ok else 'FAIL'} {label}: {txt.strip().splitlines()[:2]}")
        except Exception as e:  # noqa: BLE001
            log(f"  FAIL {label}: {str(e)[:120]}")
    return 0


def fetch_band(base, dec_lo, dec_hi, mag_limit, timeout=900):
    """Fetch one declination band from Gaia DR3."""
    adql = (f"SELECT ra, dec, phot_g_mean_mag FROM gaiadr3.gaia_source "
            f"WHERE dec >= {dec_lo} AND dec < {dec_hi} "
            f"AND phot_g_mean_mag <= {mag_limit} "
            f"AND phot_g_mean_mag IS NOT NULL")
    return tap_query(base, adql, timeout=timeout)


def parse_csv(txt):
    rows = []
    for i, line in enumerate(txt.splitlines()):
        line = line.strip().strip('"')
        if not line:
            continue
        parts = line.split(",")
        if len(parts) < 3:
            continue
        if i == 0 and not parts[0].replace(".", "").replace("-", "").isdigit():
            continue
        try:
            rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
        except ValueError:
            continue
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--quick", action="store_true",
                    help="only the brightest stars (smaller, faster download)")
    ap.add_argument("--band", type=float, default=5.0,
                    help="declination band height in degrees")
    ap.add_argument("--mag", type=float, default=0.0,
                    help="override the magnitude limit")
    args = ap.parse_args()

    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    log("probing TAP services")
    if args.probe:
        return probe()

    mag_limit = args.mag or (11.5 if args.quick else 13.0)
    log(f"target: Gaia DR3, G <= {mag_limit}, declination bands of {args.band} deg")

    cache_path = os.path.join(CACHE, "gaia_bands.json")
    bands = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                bands = json.load(f)
            log(f"  resuming: {len(bands)} bands cached, "
                f"{sum(len(v) for v in bands.values())} stars")
        except Exception:  # noqa: BLE001
            bands = {}

    step = args.band
    decs = list(np.arange(-90.0, 90.0, step))
    t0 = time.time()
    for k, d0 in enumerate(decs):
        d1 = min(90.0, d0 + step)
        key = f"{d0:.0f}_{d1:.0f}"
        if key in bands:
            continue
        for base_name, base in (("ESA", GAIA_TAP), ("HD", HEIDELBERG_TAP)):
            try:
                log(f"  band dec [{d0:.0f},{d1:.0f}) via {base_name} ...")
                txt = fetch_band(base, d0, d1, mag_limit)
                rows = parse_csv(txt)
                if rows:
                    bands[key] = rows
                    log(f"    -> {len(rows)} stars "
                        f"(total {sum(len(v) for v in bands.values())}, "
                        f"{time.time() - t0:.0f}s)")
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(bands, f)
                    break
                log("    -> empty response, trying next endpoint")
            except Exception as e:  # noqa: BLE001
                log(f"    failed: {str(e)[:100]}")
                time.sleep(2)
        else:
            log(f"    !! band dec [{d0:.0f},{d1:.0f}) failed on all endpoints")

    all_rows = []
    for v in bands.values():
        all_rows.extend(v)
    if not all_rows:
        log("no stars collected")
        return 1

    arr = np.asarray(all_rows, dtype=float)
    ra = arr[:, 0] % 360.0
    dec = arr[:, 1]
    mag = arr[:, 2]
    ok = np.isfinite(ra) & np.isfinite(dec) & np.isfinite(mag) & \
        (dec >= -90) & (dec <= 90)
    ra, dec, mag = ra[ok], dec[ok], mag[ok]
    order = np.argsort(mag)
    dest = os.path.join(OUT, "stars_deep.npz")
    np.savez_compressed(dest, ra=ra[order].astype(np.float32),
                        dec=dec[order].astype(np.float32),
                        mag=mag[order].astype(np.float32))
    hist = {f"{m}-{m + 1}": int(((mag >= m) & (mag < m + 1)).sum())
            for m in range(4, int(mag_limit) + 1)}
    log(f"\nstars_deep.npz: {len(order)} stars -> {dest}")
    log("magnitude histogram:", hist)
    return 0


if __name__ == "__main__":
    sys.exit(main())
