"""Run the full AstroLens pipeline over the downloaded real-world samples.

Produces a readable report and saves every annotated image plus a contact sheet
so the results can be inspected visually.

Run:  python scripts/test_samples.py
      python scripts/test_samples.py --no-hint     (test the no-hint path too)
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SAMPLES = os.path.join(ROOT, "data", "samples")
OUTDIR = os.path.join(ROOT, "data", "samples", "results")
CACHE = os.path.join(OUTDIR, "_cache.json")

# catalogue name used as the pointing hint for each sample
HINTS = {
    "01_rosette_noirlab": "NGC 2237",
    "02_m31_noirlab": "M31",
    "03_m45_noirlab": "M45",
    "04_m57_noirlab": "M57",
    "05_m57_hubble": "M57",
    "06_m51_hubble": "M51",
    "07_orion_hubble": "M42",
    "08_omega_centauri": "NGC 5139",
    "09_helix_hubble": "NGC 7293",
    "10_crab_hubble": "M1",
    "11_m13_hubble": "M13",
    "12_antares_hubble": "",
}


def main():
    import numpy as np
    from PIL import Image

    from app.annotate import collect_objects, render_annotated
    from app.astro import SimpleWCS, fmt_dec, fmt_ra
    from app.catalog import catalog
    from app.detect import analyse, detect_stars, load_image
    from app.diagnose import build_report
    from app.explain import build_explanation
    from app.solve import solve

    only_hint = "--no-hint" not in sys.argv
    os.makedirs(OUTDIR, exist_ok=True)
    catalog.load()
    print(f"catalog: {len(catalog.dso)} DSO / {len(catalog.stars['ra'])} stars\n")

    results = []
    files = sorted(f for f in os.listdir(SAMPLES)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    for fn in files:
        key = os.path.splitext(fn)[0]
        path = os.path.join(SAMPLES, fn)
        hint_name = HINTS.get(key, "")
        entry = {"file": fn, "hint": hint_name}
        print("=" * 74)
        print(f"{fn}   hint={hint_name or '(none)'}   {os.path.getsize(path)/1e6:.1f} MB")

        t0 = time.time()
        loaded = load_image(path)
        t_img = time.time() - t0
        entry.update(width=loaded.width, height=loaded.height,
                     fmt=loaded.source_format, load_s=t_img)
        print(f"  image {loaded.width}x{loaded.height} {loaded.source_format} "
              f"({t_img:.1f}s)")

        t0 = time.time()
        dets, bg, noise = detect_stars(loaded.gray, sigma=5.0, max_stars=3000)
        t_det = time.time() - t0
        stats = analyse(dets, bg, noise, loaded.gray, exif=loaded.exif)
        entry.update(n_stars=len(dets), detect_s=t_det,
                     fwhm=stats.get("fwhm_median"),
                     elong=stats.get("elong_median"))
        print(f"  detect {len(dets)} stars in {t_det:.1f}s  "
              f"FWHM={stats.get('fwhm_median')}")

        hint = {}
        if hint_name:
            o = catalog.resolve_object(hint_name)
            if o:
                hint = {"ra": o["ra"], "dec": o["dec"]}
        entry["hint_resolved"] = bool(hint)

        # scale very large images down before detection: it is both faster and
        # it keeps the median star separation measurable for wide fields
        det_img = loaded.gray
        dscale = 1.0
        max_dim = max(loaded.width, loaded.height)
        if max_dim > 2400:
            dscale = 2400.0 / max_dim
            from PIL import Image as _I
            import numpy as _np
            small = _I.fromarray((loaded.gray * 255).astype(_np.uint8)).resize(
                (max(1, int(loaded.width * dscale)), max(1, int(loaded.height * dscale))),
                _I.LANCZOS)
            det_img = _np.asarray(small, dtype=_np.float32) / 255.0
            print(f"  downscaled for detection: {det_img.shape[1]}x{det_img.shape[0]}")

        t0 = time.time()
        dets, bg, noise = detect_stars(det_img, sigma=5.0, max_stars=3000)
        t_det = time.time() - t0
        if dscale != 1.0:
            for d in dets:
                d.x /= dscale
                d.y /= dscale
                d.fwhm /= dscale
        stats = analyse(dets, bg, noise, loaded.gray, exif=loaded.exif)
        entry.update(n_stars=len(dets), detect_s=t_det,
                     fwhm=stats.get("fwhm_median"),
                     elong=stats.get("elong_median"), dscale=round(dscale, 3))
        print(f"  detect {len(dets)} stars in {t_det:.1f}s  "
              f"FWHM={stats.get('fwhm_median')}")

        t0 = time.time()
        res = solve(dets, catalog, loaded.width, loaded.height, image_path=path,
                    ra_hint=hint.get("ra"), dec_hint=hint.get("dec"),
                    api_key="", prefer_local=True, log=lambda *a: None)
        t_solve = time.time() - t0
        entry.update(ok=res.ok, method=res.method, message=res.message,
                     matched=res.n_matched, rms=res.rms_arcsec, solve_s=t_solve)
        print(f"  solve ok={res.ok} method={res.method} matched={res.n_matched} "
              f"({t_solve:.1f}s)")
        print(f"    {res.message[:150]}")

        if res.ok and res.wcs is not None:
            w = res.wcs
            cra, cdec = w.center_sky()
            fw, fh = w.fov_deg()
            entry.update(center=[cra, cdec], fov=[fw, fh],
                         scale=w.pixel_scale_arcsec(),
                         center_str=f"{fmt_ra(cra)} {fmt_dec(cdec)}")
            print(f"    centre {fmt_ra(cra)} {fmt_dec(cdec)}  "
                  f"FOV {fw:.3f}°x{fh:.3f}°  scale {w.pixel_scale_arcsec():.2f}\"/px")

            objs = collect_objects(catalog, w)
            dsos = [o for o in objs if o["kind"] == "dso"]
            entry["n_dso"] = len(dsos)
            entry["n_bright_star"] = len(objs) - len(dsos)
            entry["top_objects"] = [
                {"label": o["label"], "zh": o.get("name_zh") or "",
                 "type": o.get("type_zh") or "",
                 "mag": o.get("mag"), "ly": o.get("ly")}
                for o in dsos[:8]]
            print(f"    objects: {len(dsos)} DSO + {len(objs) - len(dsos)} bright stars")
            for o in dsos[:6]:
                print(f"      {o['label']:10s} {(o.get('type_zh') or ''):8s} "
                      f"{o.get('name_zh') or ''}")

            out = os.path.join(OUTDIR, key + "_annotated.jpg")
            t0 = time.time()
            render_annotated(path, w, objs, out, max_side=1800)
            entry.update(annotated=os.path.relpath(out, ROOT),
                         annotate_s=time.time() - t0)
            print(f"    annotated -> {os.path.basename(out)}")

            rep = build_report(stats, {"pixel_scale": w.pixel_scale_arcsec(),
                                       "method": res.method})
            entry["report_score"] = rep["score"]
            entry["report_grade"] = rep["grade"]
            entry["report_titles"] = [f["title"] for f in rep["findings"]]
            print(f"    diagnosis: {rep['score']}/100 ({rep['grade']}) "
                  f"-> {[f['title'] for f in rep['findings']][:4]}")

            ex = build_explanation(objs, w, rep, stats)
            entry["headline"] = ex["headline"]
            print(f"    headline: {ex['headline'][:150]}")
        else:
            entry["n_dso"] = 0

        entry["total_s"] = round(time.time() - t0, 1)
        results.append(entry)
        print()

    with open(os.path.join(OUTDIR, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # ---------------------------------------------------------- contact sheet
    try:
        thumbs = []
        for e in results:
            p = os.path.join(OUTDIR, os.path.splitext(e["file"])[0] + "_annotated.jpg")
            if not os.path.exists(p):
                p = os.path.join(SAMPLES, e["file"])
            im = Image.open(p).convert("RGB")
            im.thumbnail((460, 460), Image.LANCZOS)
            thumbs.append((e, im))
        if thumbs:
            cols = 3
            rows = (len(thumbs) + cols - 1) // cols
            cw = max(t.size[0] for _, t in thumbs) + 12
            ch = max(t.size[1] for _, t in thumbs) + 46
            sheet = Image.new("RGB", (cw * cols, ch * rows), (10, 14, 22))
            from PIL import ImageDraw, ImageFont
            try:
                font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 17)
            except Exception:  # noqa: BLE001
                font = ImageFont.load_default()
            d = ImageDraw.Draw(sheet)
            for i, (e, t) in enumerate(thumbs):
                cx = (i % cols) * cw + 6
                cy = (i // cols) * ch + 6
                sheet.paste(t, (cx, cy))
                tag = "OK " if e.get("ok") else "XX "
                label = f"{tag}{e['file'][:26]}"
                d.text((cx, cy + t.size[1] + 4), label, font=font,
                       fill=(140, 220, 170) if e.get("ok") else (255, 140, 140))
                sub = (f"{e.get('n_dso', 0)} DSO · {e.get('n_stars', 0)} stars"
                       if e.get("ok") else (e.get("message") or "")[:30])
                d.text((cx, cy + t.size[1] + 24), sub, font=font, fill=(150, 170, 200))
            sheet.save(os.path.join(OUTDIR, "contact_sheet.jpg"), quality=88)
            print("contact sheet ->", os.path.join(OUTDIR, "contact_sheet.jpg"))
    except Exception as e:  # noqa: BLE001
        print("contact sheet failed:", e)

    # ---------------------------------------------------------------- summary
    okn = sum(1 for r in results if r.get("ok"))
    print("\n" + "=" * 74)
    print(f"SUMMARY  {okn}/{len(results)} solved")
    print("=" * 74)
    print(f"{'file':30s} {'res':4s} {'stars':>6s} {'match':>6s} {'DSO':>4s} "
          f"{'score':>5s} {'t':>6s}")
    for r in results:
        print(f"{r['file'][:29]:30s} {'OK' if r.get('ok') else 'FAIL':4s} "
              f"{r.get('n_stars', 0):6d} {r.get('matched') or 0:6d} "
              f"{r.get('n_dso', 0):4d} {r.get('report_score') or 0:5d} "
              f"{r.get('total_s', 0):5.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
