"""The end-to-end processing chain for one uploaded photograph."""
from __future__ import annotations

import hashlib
import json
import os
import time
import traceback
from typing import Dict, Optional

import numpy as np
from PIL import Image

from . import db
from .annotate import collect_objects, render_annotated, render_thumbnail
from .catalog import catalog
from .config import OUTPUT_DIR, settings
from .detect import analyse, detect_stars, load_image
from .diagnose import build_report
from .explain import build_explanation, llm_explain, llm_payload
from .solve import SolveResult, refine_wcs, solve, solve_hint
from .evidence import measure as measure_evidence

# frames larger than this are downscaled before star detection
DETECT_MAX_DIM = 2400


def _safe(s):
    return str(s).replace("\\", "/")


def _hint_from_header(header: Dict, exif: Dict, cat) -> tuple:
    """Try to recover the pointing from FITS keywords or the object name."""
    if not header:
        header = {}

    def num(*keys):
        for k in keys:
            v = header.get(k) or exif.get(k)
            if v in (None, ""):
                continue
            try:
                return float(str(v).split()[0])
            except (TypeError, ValueError):
                continue
        return None

    ra = num("RA", "OBJCTRA_DEG", "CRVAL1", "RA_DEG")
    dec = num("DEC", "OBJCTDEC_DEG", "CRVAL2", "DEC_DEG")
    if ra is not None and dec is not None and 0 <= ra <= 360 and -90 <= dec <= 90:
        return ra, dec

    def sexa(key, is_ra):
        v = header.get(key) or exif.get(key)
        if not v:
            return None
        parts = str(v).replace(":", " ").replace("h", " ").replace("m", " ") \
                       .replace("s", " ").replace("d", " ").replace("'", " ") \
                       .replace('"', " ").split()
        try:
            vals = [float(x) for x in parts[:3]]
        except ValueError:
            return None
        if not vals:
            return None
        sign = -1.0 if str(v).strip().startswith("-") else 1.0
        deg = abs(vals[0]) + (vals[1] / 60.0 if len(vals) > 1 else 0) + \
              (vals[2] / 3600.0 if len(vals) > 2 else 0)
        return (deg * 15.0) % 360.0 if is_ra else sign * deg

    ra = sexa("OBJCTRA", True) or sexa("RA_OBJ", True)
    dec = sexa("OBJCTDEC", False) or sexa("DEC_OBJ", False)
    if ra is not None and dec is not None:
        return ra, dec

    obj = (header.get("OBJECT") or exif.get("ObjectName") or "").strip()
    if obj:
        row = cat.resolve_object(obj)
        if row:
            return row["ra"], row["dec"]
    return None, None


def process_image(image_id: int, hint: Optional[Dict] = None,
                  prefer_local: bool = True, want_llm: Optional[bool] = None,
                  log=print, job_id: Optional[int] = None, progress=None) -> Dict:
    """Run detection -> solve -> annotation -> diagnosis -> explanation."""
    t_start = time.time()
    hint = hint or {}
    row = db.image_row(image_id)
    if not row:
        raise ValueError(f"image {image_id} not found")
    path = row["original"]

    catalog.load()
    if progress:
        progress(0)
    log(f"[{image_id}] loading {row['basename']}")
    loaded = load_image(path)
    W, H = loaded.width, loaded.height
    log(f"[{image_id}] {W}x{H} {loaded.source_format} bit={loaded.bit_depth}")

    # Detection runs on a downscaled copy when the frame is huge: it is 20-40x
    # faster, and it keeps the median star separation measurable on very large
    # images. Detections are scaled back to original pixel coordinates.
    det_img = loaded.gray
    dscale = 1.0
    max_dim = max(W, H)
    if max_dim > DETECT_MAX_DIM:
        dscale = DETECT_MAX_DIM / float(max_dim)
        small = Image.fromarray((np.clip(loaded.gray, 0, 1) * 255).astype(np.uint8))
        small = small.resize((max(1, int(W * dscale)), max(1, int(H * dscale))),
                             Image.LANCZOS)
        det_img = np.asarray(small, dtype=np.float32) / 255.0
        log(f"[{image_id}] detection downscaled to {det_img.shape[1]}x{det_img.shape[0]}")

    if progress:
        progress(1)
    dets, bg, noise = detect_stars(det_img, sigma=5.0)
    if dscale != 1.0:
        for d in dets:
            d.x /= dscale
            d.y /= dscale
            d.fwhm /= dscale
    log(f"[{image_id}] detected {len(dets)} stars")

    stats = analyse(dets, bg, noise, loaded.gray, exif=loaded.exif)
    stats["evidence"] = measure_evidence(dets,bg,W,H,dscale)
    stats["exif"] = {**loaded.exif, **{k: v for k, v in loaded.header.items()
                                       if k in ("EXPTIME", "GAIN", "CCD-TEMP", "FILTER",
                                                "INSTRUME", "TELESCOP", "FOCALLEN",
                                                "XPIXSZ", "OBJECT", "DATE-OBS")}}
    stats["fits_header"] = loaded.header

    # ------------------------------------------------------------------ solve
    if progress:
        progress(2)
    ra_h = hint.get("ra")
    dec_h = hint.get("dec")
    fov_h = hint.get("fov")
    result: SolveResult

    preset = (hint.get("target") or "").strip()
    if preset and ra_h == None:
        o = catalog.resolve_object(preset)
        if o:
            ra_h, dec_h = o["ra"], o["dec"]
            log(f"[{image_id}] target hint '{preset}' -> {ra_h:.4f}, {dec_h:.4f}")

    # fall back to the pointing stored in the FITS header of astro cameras
    if ra_h is None or dec_h is None:
        ra_h2, dec_h2 = _hint_from_header(loaded.header, loaded.exif, catalog)
        if ra_h2 is not None:
            ra_h, dec_h = ra_h2, dec_h2
            log(f"[{image_id}] pointing read from file metadata -> {ra_h:.4f}, {dec_h:.4f}")

    result = solve(dets, catalog, W, H, image_path=path,
                   ra_hint=ra_h, dec_hint=dec_h, fov_hint=fov_h,
                   api_key=settings["astrometry_api_key"],
                   api_url=settings["astrometry_api_url"],
                   prefer_local=prefer_local, log=log)
    log(f"[{image_id}] solve ok={result.ok} method={result.method} :: {result.message}")

    payload: Dict = {
        "image_id": image_id, "basename": row["basename"],
        "width": W, "height": H, "format": loaded.source_format,
        "bit_depth": loaded.bit_depth, "is_fits": loaded.is_fits,
        "solve": result.to_dict(),
        "stats": {k: v for k, v in stats.items() if k != "fits_header"},
    }

    # --------------------------------------------------- annotation + report
    if progress:
        progress(3)
    objects = []
    annotated_rel = thumbnail_rel = None
    artifact_id = f"{image_id}_{job_id}" if job_id is not None else str(image_id)
    wcs = result.wcs
    if result.ok and wcs is not None:
        try:
            objects_raw = collect_objects(catalog, wcs)
            objects = objects_raw
            os.makedirs(OUTPUT_DIR, exist_ok=True)
            ann_path = os.path.join(OUTPUT_DIR, f"annotated_{artifact_id}.jpg")
            render_annotated(path, wcs, objects_raw, ann_path)
            annotated_rel = f"annotated_{artifact_id}.jpg"
            log(f"[{image_id}] annotated -> {ann_path} ({len(objects_raw)} objects)")
        except Exception as e:  # noqa: BLE001
            log(f"[{image_id}] annotation failed: {e}")
            traceback.print_exc()

    try:
        thumb_path = os.path.join(OUTPUT_DIR, f"thumb_{artifact_id}.jpg")
        render_thumbnail(path, thumb_path)
        thumbnail_rel = f"thumb_{artifact_id}.jpg"
    except Exception as e:  # noqa: BLE001
        log(f"[{image_id}] thumbnail failed: {e}")

    meta = {
        "pixel_scale": wcs.pixel_scale_arcsec() if wcs else None,
        "fov": wcs.fov_deg() if wcs else None,
        "method": result.method,
    }
    if progress:
        progress(4)
    report = build_report(stats, meta)

    if progress:
        progress(5)
    explanation = None
    if objects and wcs is not None:
        explanation = build_explanation(objects, wcs, report, stats)
        use_llm = settings["llm_enabled"] if want_llm is None else bool(want_llm)
        if use_llm and settings["llm_enabled"]:
            text = llm_explain(llm_payload(objects, wcs, report, stats), settings)
            if text:
                explanation["llm"] = text
                log(f"[{image_id}] LLM explanation generated ({len(text)} chars)")

    elapsed = time.time() - t_start
    payload["objects"] = objects
    payload["report"] = report
    payload["explanation"] = explanation
    payload["annotated"] = annotated_rel
    payload["thumbnail"] = thumbnail_rel
    payload["elapsed_s"] = round(elapsed, 2)

    db.save_result(
        image_id, job_id=job_id, ok=result.ok, method=result.method, message=result.message,
        wcs_json=result.wcs.to_dict() if result.wcs else None,
        rms_arcsec=result.rms_arcsec, n_matched=result.n_matched,
        fov_json=list(wcs.fov_deg()) if wcs else None,
        stats_json={k: v for k, v in stats.items() if k != "fits_header"},
        report_json=report, objects_json=objects, explain_json=explanation,
        annotated=annotated_rel, thumbnail=thumbnail_rel, elapsed_s=round(elapsed, 2),
    )
    log(f"[{image_id}] done in {elapsed:.1f}s")
    return payload


def sha256_of(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()
