"""Run a hard sample through the astrometry.net path, end to end."""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.catalog import catalog  # noqa: E402
from app.detect import detect_stars, load_image  # noqa: E402
from app.solve import solve, solve_astrometry_net  # noqa: E402
from app.annotate import collect_objects, render_annotated  # noqa: E402
from app.astro import fmt_dec, fmt_ra  # noqa: E402

SAMPLES = os.path.join(ROOT, "data", "samples")
OUTDIR = os.path.join(ROOT, "data", "samples", "results")

# Cases that local catalogue matching cannot solve, so they exercise the
# astrometry.net path. NOTE: the esa/hubble asset id does not always match the
# subject we assumed from its filename, so `expected` is filled in only where
# the identity was verified from the image's own EXIF description.
CASES = [
    ("05_m57_hubble.jpg", "M57", 283.396, 33.029),
    ("10_crab_hubble.jpg", "M1", 83.633, 22.015),
]


def main():
    import numpy as np
    from PIL import Image

    cfg = json.load(open(os.path.join(ROOT, "data", "config.json"), encoding="utf-8"))
    key = cfg.get("astrometry_api_key")
    print("api key:", (key[:4] + "…" + key[-4:]) if key else "MISSING")
    if not key:
        return 1

    catalog.load()
    os.makedirs(OUTDIR, exist_ok=True)

    for fn, name, tra, tdec in CASES:
        path = os.path.join(SAMPLES, fn)
        if not os.path.exists(path):
            print("missing", fn)
            continue
        print("=" * 74)
        print(f"{fn}  ({os.path.getsize(path) / 1e6:.1f} MB)  expected {name}")

        loaded = load_image(path)
        print(f"  image {loaded.width}x{loaded.height}")

        # detection only needs to feed the refinement step afterwards
        g = loaded.gray
        ds = 1.0
        if max(loaded.width, loaded.height) > 2400:
            ds = 2400.0 / max(loaded.width, loaded.height)
            im = Image.fromarray((g * 255).astype(np.uint8)).resize(
                (max(1, int(loaded.width * ds)), max(1, int(loaded.height * ds))),
                Image.LANCZOS)
            g = np.asarray(im, dtype=np.float32) / 255.0
        dets, _, _ = detect_stars(g, sigma=5.0, max_stars=2000)
        for d in dets:
            d.x /= ds
            d.y /= ds
            d.fwhm /= ds
        print(f"  detected {len(dets)} stars")

        t0 = time.time()
        res = solve_astrometry_net(path, key, width=loaded.width,
                                   height=loaded.height,
                                   dets=dets, cat=catalog,
                                   log=lambda *a: print("   ", *a))
        dt = time.time() - t0
        print(f"  -> ok={res.ok} ({dt:.0f}s)")
        print(f"  -> {res.message}")
        if not res.ok:
            continue

        w = res.wcs
        cra, cdec = w.center_sky()
        fw, fh = w.fov_deg()
        err = abs(cra - tra) * 3600 * abs(np.cos(np.radians(tdec)))
        print(f"  centre  {fmt_ra(cra)} {fmt_dec(cdec)}")
        print(f"  expected centre {tra:.3f}, {tdec:.3f} -> error {err:.1f}\"")
        print(f"  fov {fw:.4f} x {fh:.4f} deg   scale {w.pixel_scale_arcsec():.3f} \"/px")

        objs = collect_objects(catalog, w)
        dsos = [o for o in objs if o["kind"] == "dso"]
        print(f"  objects: {len(dsos)} DSO")
        for o in dsos[:5]:
            print(f"     {o['label']:10s} {o.get('type_zh') or '':8s} {o.get('name_zh') or ''}")

        out = os.path.join(OUTDIR, os.path.splitext(fn)[0] + "_anet_annotated.jpg")
        render_annotated(path, w, objs, out, max_side=1600)
        print(f"  annotated -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
