"""Offline verification of the AstroLens algorithm stack (no HTTP)."""
from __future__ import annotations

import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.annotate import collect_objects, render_annotated  # noqa: E402
from app.astro import SimpleWCS, angsep, fmt_dec, fmt_ra  # noqa: E402
from app.catalog import catalog  # noqa: E402
from app.detect import analyse, detect_stars, load_image  # noqa: E402
from app.diagnose import build_report  # noqa: E402
from app.explain import build_explanation  # noqa: E402
from app.planner import (messier_progress, moon_ra_dec_phase, night_window,  # noqa: E402
                         plan_tonight)
from app.solve import refine_wcs, solve, solve_local, validate_solution  # noqa: E402

TEST = os.path.join(ROOT, "data", "test")
IMG = os.path.join(TEST, "synthetic.png")
fails = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


def main():
    print("=" * 68)
    print("AstroLens offline verification")
    print("=" * 68)

    t0 = time.time()
    catalog.load()
    print(f"\n[catalog] {len(catalog.dso)} deep-sky objects / "
          f"{len(catalog.stars['ra'])} stars ({time.time() - t0:.1f}s)")
    check("M42 label is M42", catalog.messier[42]["label"] == "M42",
          catalog.messier[42]["label"])
    check("M42 has a Chinese name", catalog.messier[42]["zh"] == "猎户座大星云",
          catalog.messier[42]["zh"])
    check("M31 resolves", catalog.messier[31]["label"] == "M31")

    img_path = os.path.join(TEST, "synthetic.png")
    check("test image exists", os.path.exists(img_path), img_path)
    loaded = load_image(img_path)
    print(f"\n[image] {loaded.width}x{loaded.height} {loaded.source_format}")
    check("image loaded", loaded.width == 1400 and loaded.height == 900)

    dets, bg, noise = detect_stars(loaded.gray, sigma=5.0)
    print(f"[detect] {len(dets)} stars, noise sigma={noise:.4f}")
    check("enough stars detected", len(dets) > 40, len(dets))

    stats = analyse(dets, bg, noise, loaded.gray, exif=loaded.exif)
    check("FWHM plausible", 1.0 < (stats["fwhm_median"] or 0) < 6.0, stats["fwhm_median"])

    truth_ra, truth_dec = 83.82, -5.39
    t0 = time.time()
    res = solve_local(dets, catalog, loaded.width, loaded.height,
                      truth_ra + 0.25, truth_dec - 0.15, (7.78, 5.00))
    print(f"\n[solve] ok={res.ok} matched={res.n_matched} rms={res.rms_arcsec} "
          f"({time.time() - t0:.1f}s) :: {res.message}")
    check("local solve succeeded", res.ok)
    if res.ok:
        w = res.wcs
        cra, cdec = w.center_sky()
        err = abs(cra - truth_ra) * 3600 * np.cos(np.radians(truth_dec))
        check("centre RA error < 60 arcsec", err < 60, f"{err:.1f}\"")
        check("plate scale error < 0.5 arcsec/px",
              abs(w.pixel_scale_arcsec() - 20.0) < 0.5, f"{w.pixel_scale_arcsec():.3f}")
        check("matched stars > 20", res.n_matched > 20, res.n_matched)

        objs = collect_objects(catalog, w)
        dsos = [o for o in objs if o["kind"] == "dso"]
        stars = [o for o in objs if o["kind"] == "star"]
        print(f"\n[annotate] {len(dsos)} DSOs, {len(stars)} bright stars")
        print("  top 6:", [o["label"] for o in dsos[:6]])
        check("M42 detected", any(o["label"] == "M42" for o in dsos))
        check("M42 ranked first", dsos and dsos[0]["label"] == "M42",
              dsos[0]["label"] if dsos else "none")

        out = os.path.join(TEST, "verify_annotated.jpg")
        t0 = time.time()
        info = render_annotated(img_path, w, objs, out)
        print(f"\n[render] {info['width']}x{info['height']} -> {out} ({time.time() - t0:.1f}s)")
        check("annotated image written", os.path.exists(out) and os.path.getsize(out) > 20000)
        from PIL import Image
        a = np.asarray(Image.open(out).convert("RGB"), dtype=np.int16)
        check("annotated size correct", a.shape[1] == 1400 and a.shape[0] == 900, a.shape)
        warm = ((a[:, :, 0] > 200) & (a[:, :, 1] > 150) & (a[:, :, 2] < 190)).sum()
        white = ((a[:, :, 0] > 220) & (a[:, :, 1] > 220) & (a[:, :, 2] > 220)).sum()
        print(f"  annotation pixels: warm={warm} white={white}")
        check("annotations visible", warm + white > 3000, warm + white)

        rep = build_report(stats, {"pixel_scale": w.pixel_scale_arcsec(),
                                   "method": res.method})
        print(f"\n[diagnose] score {rep['score']} ({rep['grade']}), "
              f"{len(rep['findings'])} findings")
        check("report structure complete",
              bool(rep.get("findings")) and "metrics" in rep and "score" in rep)

        ex = build_explanation(objs, w, rep, stats)
        print("[explain]", ex["headline"][:170])
        check("headline mentions M42", "M42" in ex["headline"], ex["headline"][:80])
        check("object cards present", len(ex["objects"]) > 5, len(ex["objects"]))
        check("cards carry Chinese blurbs",
              any(c.get("blurb") for c in ex["objects"] if c["kind"] == "dso"))

    print("\n[planner]")
    plan = plan_tonight(catalog, 39.9042, 116.4074, bortle=8, shot_names=["M42"])
    print(f"  moon {plan['moon']['phase']} {plan['moon']['illum']}%  "
          f"dark {plan['night']['start']}-{plan['night']['end']}  "
          f"candidates {plan['total_candidates']}")
    for t in plan["targets"][:6]:
        print(f"    {t['label']:9s} {(t['type_zh'] or ''):8s} alt={t['max_alt']:5.1f} "
              f"best={t['best_time']} sep={t['moon_sep']:5.1f} score={t['score']}")
    check("planner returns candidates", plan["total_candidates"] > 5,
          plan["total_candidates"])
    check("already-shot target demoted",
          all(t["label"] != "M42" for t in plan["targets"][:3]) if plan["targets"] else False)
    scores = [t["score"] for t in plan["targets"]]
    check("scores are discriminative",
          (max(scores) - min(scores)) > 8 if scores else False,
          f"{max(scores) - min(scores):.1f}")

    for names, label in ((["M42", "M31"], "M-format"),
                         (["NGC1976", "NGC0224"], "NGC-format"),
                         (["M042"], "zero-padded")):
        m = messier_progress(catalog, names)
        print(f"  messier progress ({label}): {m['captured']}/{m['total']}")
        check(f"messier recognises {label}", m["captured"] >= len(names), m["captured"])

    # ------------------------------------------------------------------
    # solver robustness: two bugs that made a perfectly solvable frame fail
    # ------------------------------------------------------------------
    print("\n[solver robustness]")
    ok_bad, why_bad = validate_solution(
        1469.7, 85, 0.06, 2.1, n_dets=103, tested_px=None, width=1400, height=900)
    print(f"  degenerate fit (85 'matches' at a 1470\" residual) -> {ok_bad} {why_bad}")
    check("degenerate fit rejected", not ok_bad, why_bad[:70])

    ok_far, why_far = validate_solution(
        900.0, 200, 0.30, 2000.0, n_dets=103, tested_px=4.0, width=1400, height=900)
    check("implausible plate scale rejected", not ok_far, why_far[:70])

    ok_dup, _ = validate_solution(
        9.4, 113, 0.06, 20.0, n_dets=103, tested_px=4.0, width=1400, height=900)
    check("genuine fit still accepted", ok_dup)

    # the regression that mattered: no FOV hint must not lose to a bigger,
    # spurious match found at a wider search radius
    res_nohint = solve(dets, catalog, loaded.width, loaded.height,
                       image_path=IMG, ra_hint=83.818667, dec_hint=-5.389667,
                       fov_hint=None, api_key="", prefer_local=True, log=lambda *a: None)
    print(f"  no-FOV-hint solve: ok={res_nohint.ok} matched={res_nohint.n_matched} "
          f"rms={res_nohint.rms_arcsec} seed={res_nohint.detail.get('seed_radius_deg')}")
    print(f"    {res_nohint.message}")
    check("solves without a FOV hint", res_nohint.ok, res_nohint.message[:90])
    if res_nohint.ok and res_nohint.wcs is not None:
        cra, cdec = res_nohint.wcs.center_sky()
        err = angsep(83.82, -5.39, cra, cdec) * 60.0     # arcmin
        print(f"    centre error vs truth: {err * 60:.1f} arcsec")
        check("no-hint centre is accurate", err < 0.5, f"{err * 60:.1f}\"")
        check("no-hint scale is accurate",
              abs(res_nohint.wcs.pixel_scale_arcsec() - 20.0) < 0.5,
              f"{res_nohint.wcs.pixel_scale_arcsec():.3f}\"/px")

    print("\n" + "=" * 68)
    if fails:
        print("FAILED: %d -> %s" % (len(fails), ", ".join(fails)))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
