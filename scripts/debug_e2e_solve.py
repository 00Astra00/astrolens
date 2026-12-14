"""Why does the synthetic test image fail to solve in the pipeline path?

Reproduces what /api/upload -> process_image() does for data/test/synthetic.png
with target=M42 and no FOV hint, but with astrometry.net disabled so the local
solver is the only thing under test.
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import catalog as catalog_mod  # noqa: E402
from app import detect as detect_mod  # noqa: E402
from app import pipeline, solve  # noqa: E402

IMG = os.path.join(ROOT, "data", "test", "synthetic.png")


def main() -> int:
    cat = catalog_mod.catalog
    cat.load()
    print("catalogues: dso=%d stars=%d deep=%d has_deep=%s"
          % (len(cat.dso), len(cat.stars.get("ra", [])),
             len(cat.deep.get("ra", [])), cat.has_deep))

    loaded = detect_mod.load_image(IMG)
    W, H = loaded.width, loaded.height
    print("image: %dx%d  exif=%s" % (W, H, loaded.exif))

    dets, bg, noise = detect_mod.detect_stars(loaded.gray, sigma=5.0)
    print("detected: %d stars" % len(dets))

    ra, dec = 83.818667, -5.389667          # M42, what the target hint resolves to
    print("\n--- solve() with M42 hint, no FOV hint, local only ---")
    t0 = time.time()
    r = solve.solve(dets, cat, W, H, image_path=IMG,
                    ra_hint=ra, dec_hint=dec, fov_hint=None,
                    api_key="", prefer_local=True, log=print)
    print("ok=%s method=%s  (%.1fs)" % (r.ok, r.method, time.time() - t0))
    print("message:", r.message)

    print("\n--- same, but with the true FOV hint ---")
    r2 = solve.solve(dets, cat, W, H, image_path=IMG,
                     ra_hint=ra, dec_hint=dec, fov_hint=(W * 20 / 3600, H * 20 / 3600),
                     api_key="", prefer_local=True, log=print)
    print("ok=%s method=%s" % (r2.ok, r2.method))
    print("message:", r2.message)

    print("\n--- what solve() actually tries with fov_hint=None ---")
    print("  (solve_local halves a scalar hint, so pass rad*2/0.97 to test the")
    print("   exact radius the no-hint trial list uses)")
    for rad in solve.RADIUS_TRIALS:
        t = time.time()
        rr = solve.solve_local(dets, cat, W, H, ra, dec, rad * 2 / 0.97)
        print("  raw r=%-5.1f ok=%-5s matched=%-4s (%.1fs) %s"
              % (rad, rr.ok, (rr.detail or {}).get("matched"), time.time() - t,
                 rr.message[:150]))

    print("\n--- catalogue contents near M42 ---")
    for rad in (2.13, 2.6, 4.4, 7.5, 13.0, 22.0, 32.0):
        idx, source = cat.cone_any(ra, dec, rad, mag_limit=99.0, min_count=25)
        n = 0 if idx is None else len(idx)
        extra = ""
        if idx is not None and n:
            mag_c = np.asarray(cat.deep["mag"] if source == "deep" else cat.stars["mag"],
                               dtype=float)[idx]
            order = np.argsort(mag_c)
            sel = mag_c[order][:260]
            extra = " sel=%d mag range %.2f..%.2f" % (len(sel), sel.min(), sel.max())
        print("  r=%-5.1f source=%-7s n=%-6d%s" % (rad, source, n, extra))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
