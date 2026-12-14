"""End-to-end self test.

Renders a synthetic star field from the bundled catalogue using a known WCS,
then runs the real detection + solving pipeline and compares the recovered
solution against the ground truth.

Run:  python scripts/selftest.py
"""
from __future__ import annotations

import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.astro import SimpleWCS, angsep, gnomonic_forward  # noqa: E402
from app.catalog import catalog  # noqa: E402
from app.detect import analyse, background_map, detect_stars  # noqa: E402
from app.solve import refine_wcs, solve_local  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "test")


def render_field(wcs: SimpleWCS, mag_limit: float = 10.5, fwhm_px: float = 3.0,
                 noise: float = 0.012, seed: int = 7) -> np.ndarray:
    """Render a synthetic image of the sky described by `wcs`."""
    rng = np.random.default_rng(seed)
    h, w = wcs.height, wcs.width
    img = np.zeros((h, w), dtype=np.float32)

    idx = catalog.cone_stars(wcs.ra0, wcs.dec0, wcs.max_radius_deg() * 1.05,
                             mag_limit=mag_limit, limit=20000)
    ra = np.asarray(catalog.stars["ra"][idx], dtype=float)
    dec = np.asarray(catalog.stars["dec"][idx], dtype=float)
    mag = np.asarray(catalog.stars["mag"][idx], dtype=float)
    x, y = wcs.sky_to_pixel(ra, dec)
    x = np.atleast_1d(x)
    y = np.atleast_1d(y)

    sigma = fwhm_px / 2.3548
    rad = int(math.ceil(4 * sigma))
    yy, xx = np.mgrid[-rad:rad + 1, -rad:rad + 1]
    gauss = np.exp(-(xx ** 2 + yy ** 2) / (2 * sigma ** 2))

    n_rendered = 0
    for xi, yi, m in zip(x, y, mag):
        if not (rad <= xi < w - rad and rad <= yi < h - rad):
            continue
        amp = 10 ** (-0.4 * (m - 6.0))
        ix, iy = int(round(xi)), int(round(yi))
        img[iy - rad:iy + rad + 1, ix - rad:ix + rad + 1] += (amp * gauss).astype(np.float32)
        n_rendered += 1

    img += 0.06                                     # sky background
    img += rng.normal(0, noise, img.shape).astype(np.float32)
    img = np.clip(img, 0, 1)
    print(f"  rendered {n_rendered} stars, range {img.min():.3f}..{img.max():.3f}")
    return img


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("loading catalogues ...")
    t0 = time.time()
    catalog.load()
    print(f"  {len(catalog.dso)} DSOs, {len(catalog.stars['ra'])} stars "
          f"({time.time() - t0:.1f}s)")

    # ---- ground truth: a wide field so the bundled catalogue has enough stars
    truth = {
        "ra": 83.82, "dec": -5.39,            # Orion Nebula region
        "pixel_scale": 20.0,                  # arcsec / px
        "rotation": 13.0,                     # deg, PA of image up
        "width": 1400, "height": 900,
    }
    wcs_true = SimpleWCS(truth["ra"], truth["dec"], truth["pixel_scale"],
                         truth["rotation"], truth["width"], truth["height"])
    fw, fh = wcs_true.fov_deg()
    print(f"\n[1] ground truth WCS: centre {truth['ra']:.3f}, {truth['dec']:.3f}  "
          f"scale {truth['pixel_scale']}\"/px  rot {truth['rotation']}°  "
          f"FOV {fw:.2f}° x {fh:.2f}°")

    print("\n[2] rendering synthetic image")
    img = render_field(wcs_true, mag_limit=10.5, fwhm_px=3.0, noise=0.012)
    np.save(os.path.join(OUT_DIR, "synthetic.npy"), img)

    try:
        from PIL import Image
        Image.fromarray((img * 255).astype(np.uint8)).save(
            os.path.join(OUT_DIR, "synthetic.png"))
        print("  saved synthetic.png")
    except Exception as e:  # noqa: BLE001
        print("  png save skipped:", e)

    print("\n[3] star detection")
    t0 = time.time()
    dets, bg, noise = detect_stars(img, sigma=5.0)
    print(f"  {len(dets)} detections in {time.time() - t0:.2f}s "
          f"(noise sigma {noise:.4f})")
    if dets:
        print(f"  brightest: x={dets[0].x:.1f} y={dets[0].y:.1f} "
              f"fwhm={dets[0].fwhm:.2f}px elong={dets[0].elong:.2f}")

    print("\n[4] image quality analysis")
    stats = analyse(dets, bg, noise, img)
    for k in ("n_stars", "fwhm_median", "elong_median", "round_star_ratio",
              "n_trails", "vignetting", "field_asymmetry"):
        print(f"  {k}: {stats[k]}")

    print("\n[5] local plate solve (hint offset by ~0.35° to make it non-trivial)")
    ra_hint = truth["ra"] + 0.30
    dec_hint = truth["dec"] - 0.18
    diag = math.hypot(fw, fh)

    # sanity: with the ground-truth WCS, how many detections have a catalogue
    # counterpart? This bounds what any solver could achieve.
    from scipy.spatial import cKDTree
    r_true = wcs_true.max_radius_deg() * 1.05
    tidx = catalog.cone_stars(truth["ra"], truth["dec"], r_true, mag_limit=99.0,
                              limit=80000)
    tra = np.asarray(catalog.stars["ra"][tidx], dtype=float)
    tdec = np.asarray(catalog.stars["dec"][tidx], dtype=float)
    tx, ty = wcs_true.sky_to_pixel(tra, tdec)
    txy = np.column_stack([np.atleast_1d(tx), np.atleast_1d(ty)])
    dxy = np.array([[d.x, d.y] for d in dets], dtype=float)
    t = cKDTree(dxy)
    dmin, _ = t.query(txy, distance_upper_bound=3.0)
    print(f"  oracle check: {int(np.isfinite(dmin).sum())} catalogue stars have a "
          f"detection within 3 px (of {len(tidx)} in the field, {len(dets)} detected)")

    for label, fov_arg in (("with FOV hint", (fw, fh)), ("auto radius scan", None)):
        t0 = time.time()
        r = solve_local(dets, catalog, truth["width"], truth["height"],
                        ra_hint, dec_hint, fov_arg)
        dt = time.time() - t0
        print(f"  [{label}] ok={r.ok} matched={r.n_matched} rms={r.rms_arcsec} "
              f"({dt:.2f}s) :: {r.message}")
        if r.ok:
            res = r
            break
    else:
        print("\nSELFTEST FAILED: solver did not converge")
        return 1

    w = res.wcs
    cra, cdec = w.center_sky()
    d_center = angsep(cra, cdec, truth["ra"], truth["dec"]) * 3600.0
    print("\n[6] accuracy vs ground truth")
    print(f"  recovered field centre : {cra:.5f}, {cdec:.5f}")
    print(f"  truth field centre     : {truth['ra']:.5f}, {truth['dec']:.5f}")
    print(f"  centre error           : {d_center:.2f} arcsec")
    print(f"  pixel scale truth      : {truth['pixel_scale']:.3f}\"/px   "
          f"recovered: {w.pixel_scale_arcsec():.3f}\"/px")
    print(f"  rotation truth         : {truth['rotation']:.2f} deg   "
          f"recovered: {w.rotation_deg:.2f} deg")
    print(f"  matched stars / RMS    : {res.n_matched} / {res.rms_arcsec:.2f}\"")

    # independent check: where does the true centre land in the recovered WCS?
    x, y = w.sky_to_pixel(truth["ra"], truth["dec"])
    x = float(np.atleast_1d(x)[0])
    y = float(np.atleast_1d(y)[0])
    px_err = math.hypot(x - truth["width"] / 2.0, y - truth["height"] / 2.0)
    print(f"  true centre maps to pixel ({x:.1f}, {y:.1f}); image centre is "
          f"({truth['width'] / 2:.1f}, {truth['height'] / 2:.1f}) -> {px_err:.2f} px off")

    ok = (d_center < 60.0 and px_err < 5.0
          and abs(w.pixel_scale_arcsec() - truth["pixel_scale"]) < 0.6
          and abs((w.rotation_deg - truth["rotation"] + 180) % 360 - 180) < 3.0)
    print("\nRESULT:", "PASS" if ok else "FAIL")

    with open(os.path.join(OUT_DIR, "selftest.json"), "w", encoding="utf-8") as f:
        json.dump({"truth": truth, "solved": res.to_dict(),
                   "centre_error_arcsec": d_center, "pass": bool(ok)},
                  f, ensure_ascii=False, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
