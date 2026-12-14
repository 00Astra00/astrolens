"""Focused solver diagnostic on the real samples that fail."""
from __future__ import annotations

import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.catalog import catalog  # noqa: E402
from app.detect import detect_stars, load_image  # noqa: E402
from app.solve import (solve, solve_local, validate_solution)  # noqa: E402

SAMPLES = os.path.join(ROOT, "data", "samples")
CASES = [
    ("01_rosette_noirlab.jpg", "NGC 2237"),
    ("03_m45_noirlab.jpg", "M45"),
    ("07_orion_hubble.jpg", "M42"),
    ("11_m13_hubble.jpg", "M13"),
    ("05_m57_hubble.jpg", "M57"),
    ("04_m57_noirlab.jpg", "M57"),
]


def main():
    from PIL import Image
    catalog.load()
    for fn, hint in CASES:
        path = os.path.join(SAMPLES, fn)
        if not os.path.exists(path):
            continue
        print("=" * 72)
        print(fn, "hint =", hint)
        loaded = load_image(path)
        W, H = loaded.width, loaded.height
        g = loaded.gray
        ds = 1.0
        if max(W, H) > 2400:
            ds = 2400.0 / max(W, H)
            im = Image.fromarray((g * 255).astype(np.uint8)).resize(
                (max(1, int(W * ds)), max(1, int(H * ds))), Image.LANCZOS)
            g = np.asarray(im, dtype=np.float32) / 255.0
        dets, _, _ = detect_stars(g, sigma=5.0, max_stars=2000)
        for d in dets:
            d.x /= ds
            d.y /= ds
            d.fwhm /= ds
        o = catalog.resolve_object(hint)
        print(f"  {W}x{H}  dets={len(dets)}  hint ra/dec={o['ra']:.3f},{o['dec']:.3f}")

        r = solve_local(dets, catalog, W, H, o["ra"], o["dec"])
        print(f"  solve_local: ok={r.ok} matched={r.n_matched} "
              f"rms={r.rms_arcsec} :: {r.message[:120]}")
        print(f"  detail: {r.detail}")
        if r.ok:
            w = r.wcs
            cra, cdec = w.center_sky()
            fw, fh = w.fov_deg()
            print(f"  center {cra:.4f},{cdec:.4f}  fov {fw:.3f}x{fh:.3f}  "
                  f"scale {w.pixel_scale_arcsec():.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
