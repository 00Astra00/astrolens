"""Image loading, star detection and image-quality measurements."""
from __future__ import annotations

import io
import math
import os
import warnings
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

import numpy as np

warnings.filterwarnings("ignore")

try:
    from scipy import ndimage
    HAVE_SCIPY = True
except Exception:  # noqa: BLE001
    HAVE_SCIPY = False


# ------------------------------------------------------------------ loading
@dataclass
class LoadedImage:
    gray: np.ndarray            # float32 luminance, 0..1 nominally
    width: int
    height: int
    is_fits: bool = False
    source_format: str = "?"
    bit_depth: int = 8
    header: Dict = field(default_factory=dict)
    exif: Dict = field(default_factory=dict)
    color: Optional[np.ndarray] = None   # HxWx3 uint8 preview, if available


def _normalize(arr: np.ndarray) -> Tuple[np.ndarray, int]:
    """Scale an arbitrary array into 0..1 using robust percentiles."""
    a = np.asarray(arr, dtype=np.float32)
    finite = np.isfinite(a)
    if not finite.all():
        a = np.where(finite, a, np.nanmedian(a[finite]) if finite.any() else 0.0)
    lo, hi = np.percentile(a, [0.05, 99.98])
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        lo, hi = float(np.min(a)), float(np.max(a)) or 1.0
    out = (a - lo) / max(hi - lo, 1e-9)
    return np.clip(out, 0.0, 1.0).astype(np.float32), 0


def load_image(path: str) -> LoadedImage:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".fits", ".fit", ".fts"):
        return _load_fits(path)
    return _load_raster(path)


def _load_fits(path: str) -> LoadedImage:
    from astropy.io import fits
    with fits.open(path, memmap=False) as hdul:
        hdu = None
        for h in hdul:
            if getattr(h, "data", None) is not None and np.ndim(h.data) >= 2:
                hdu = h
                break
        if hdu is None:
            raise ValueError("FITS 文件中没有图像数据")
        data = np.asarray(hdu.data, dtype=np.float32)
        header = {k: str(v) for k, v in dict(hdu.header).items()
                  if k not in ("COMMENT", "HISTORY", "")}
    while data.ndim > 2:
        data = data[0] if data.shape[0] <= 4 else data.mean(axis=0)
    gray, _ = _normalize(data)
    bit = 16 if data.dtype.itemsize >= 2 or np.nanmax(data) > 300 else 8
    return LoadedImage(gray=gray, width=gray.shape[1], height=gray.shape[0],
                       is_fits=True, source_format="FITS", bit_depth=bit, header=header)


def _load_raster(path: str) -> LoadedImage:
    from PIL import Image, ExifTags
    im = Image.open(path)
    im.load()
    fmt = im.format or "?"
    exif: Dict[str, str] = {}
    try:
        raw = im.getexif()
        for k, v in raw.items():
            name = ExifTags.TAGS.get(k, str(k))
            if isinstance(v, bytes):
                continue
            exif[name] = str(v)
        ifd = raw.get_ifd(0x8769)
        for k, v in (ifd or {}).items():
            exif[ExifTags.TAGS.get(k, str(k))] = str(v)
    except Exception:  # noqa: BLE001
        pass

    color = None
    if im.mode in ("RGB", "RGBA", "P", "CMYK", "LA"):
        rgb = im.convert("RGB")
        color = np.asarray(rgb, dtype=np.uint8)
        arr = np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0
    elif im.mode in ("I;16", "I;16B", "I;16L", "I"):
        arr = np.asarray(im, dtype=np.float32)
    else:
        g = im.convert("L")
        arr = np.asarray(g, dtype=np.float32) / 255.0

    gray, _ = _normalize(arr)
    return LoadedImage(gray=gray, width=gray.shape[1], height=gray.shape[0],
                       is_fits=False, source_format=fmt, bit_depth=16 if arr.max() > 255 else 8,
                       exif=exif, color=color)


# --------------------------------------------------------------- background
def background_map(gray: np.ndarray, cells: int = 24) -> np.ndarray:
    """Coarse sigma-clipped median background, upsampled to full size."""
    h, w = gray.shape
    ch = max(16, h // cells)
    cw = max(16, w // cells)
    ny = max(1, h // ch)
    nx = max(1, w // cw)
    coarse = np.zeros((ny, nx), dtype=np.float32)
    for j in range(ny):
        for i in range(nx):
            block = gray[j * ch:(j + 1) * ch, i * cw:(i + 1) * cw]
            if block.size == 0:
                continue
            med = np.median(block)
            mad = np.median(np.abs(block - med)) * 1.4826
            if mad > 0:
                keep = np.abs(block - med) < 3 * mad
                if keep.sum() > 16:
                    med = np.median(block[keep])
            coarse[j, i] = med
    if HAVE_SCIPY:
        bg = ndimage.zoom(coarse, (h / ny, w / nx), order=1, mode="nearest")
        if bg.shape != gray.shape:
            bg = np.resize(bg, gray.shape)
    else:
        bg = np.resize(coarse, gray.shape)
    return bg.astype(np.float32)


def noise_sigma(residual: np.ndarray) -> float:
    med = np.median(residual)
    return float(np.median(np.abs(residual - med)) * 1.4826)


# ------------------------------------------------------------ star detection
@dataclass
class Detection:
    x: float
    y: float
    flux: float
    peak: float
    area: int
    fwhm: float
    elong: float
    pa: float
    mag: float
    saturated: bool = False


def detect_stars(gray: np.ndarray, bg: Optional[np.ndarray] = None,
                 sigma: float = 5.0, max_stars: int = 4000,
                 min_area: int = 4, max_area: int = 4000,
                 border: int = 4) -> Tuple[List[Detection], np.ndarray, float]:
    """Threshold + connected-component star extraction."""
    if not HAVE_SCIPY:
        raise RuntimeError("scipy is required for star detection")
    if bg is None:
        bg = background_map(gray)
    resid = gray - bg
    noise = noise_sigma(resid)
    if noise <= 0:
        noise = float(np.std(resid)) or 1e-6
    thr = sigma * noise
    mask = resid > thr
    mask[:border, :] = False
    mask[-border:, :] = False
    mask[:, :border] = False
    mask[:, -border:] = False

    lab, n = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    if n == 0:
        return [], bg, noise

    idx = np.arange(1, n + 1)
    areas = ndimage.sum(mask, lab, idx).astype(np.int64)
    keep = (areas >= min_area) & (areas <= max_area)
    idx = idx[keep]
    areas = areas[keep]
    if len(idx) == 0:
        return [], bg, noise

    peak = np.asarray(ndimage.maximum(resid, lab, idx), dtype=np.float64)
    flux = np.asarray(ndimage.sum(resid, lab, idx), dtype=np.float64)

    # keep the brightest `max_stars`
    if len(idx) > max_stars:
        order = np.argsort(flux)[::-1][:max_stars]
        idx, areas, peak, flux = idx[order], areas[order], peak[order], flux[order]

    yy, xx = np.mgrid[0:gray.shape[0], 0:gray.shape[1]]
    coms = ndimage.center_of_mass(np.clip(resid, 0, None), lab, idx)

    # second moments per object (vectorised enough for a few thousand objects)
    objs = ndimage.find_objects(lab)
    dets: List[Detection] = []
    wmax = float(np.max(gray))
    for k, lab_id in enumerate(idx):
        cy, cx = coms[k]
        sl = objs[lab_id - 1]
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        sub = np.clip(resid[y0:y1, x0:x1], 0, None).astype(np.float64)
        sub = sub * (lab[y0:y1, x0:x1] == lab_id)
        tot = sub.sum()
        if tot <= 0:
            continue
        gy, gx = np.mgrid[y0:y1, x0:x1]
        mx = float((sub * gx).sum() / tot)
        my = float((sub * gy).sum() / tot)
        dx = gx - mx
        dy = gy - my
        sxx = float((sub * dx * dx).sum() / tot)
        syy = float((sub * dy * dy).sum() / tot)
        sxy = float((sub * dx * dy).sum() / tot)
        cov = np.array([[sxx, sxy], [sxy, syy]])
        try:
            vals, vecs = np.linalg.eigh(cov)
        except np.linalg.LinAlgError:
            vals, vecs = np.array([1.0, 1.0]), np.eye(2)
        vals = np.clip(vals, 1e-6, None)
        l2, l1 = vals[0], vals[1]           # l1 = major axis variance
        fwhm = float(2.3548 * math.sqrt((l1 + l2) / 2.0))
        elong = float(math.sqrt(l1 / l2)) if l2 > 0 else 1.0
        vx, vy = vecs[:, 1]
        pa = float((math.degrees(math.atan2(vx, -vy))) % 180.0)
        pk = float(peak[k])
        dets.append(Detection(x=mx, y=my, flux=float(tot), peak=pk,
                              area=int(areas[k]), fwhm=fwhm, elong=elong, pa=pa,
                              mag=float(-2.5 * math.log10(max(tot, 1e-9))),
                              saturated=bool(wmax > 0 and pk / max(wmax, 1e-9) > 0.985)))

    dets.sort(key=lambda d: d.flux, reverse=True)
    return dets, bg, noise


# ------------------------------------------------------------------- stats
def radial_profile(bg: np.ndarray, bins: int = 16) -> List[float]:
    h, w = bg.shape
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.hypot(xx - cx, yy - cy)
    rmax = r.max() or 1.0
    edges = np.linspace(0, rmax, bins + 1)
    out = []
    for i in range(bins):
        m = (r >= edges[i]) & (r < edges[i + 1])
        out.append(float(np.median(bg[m])) if m.any() else 0.0)
    return out


def plane_gradient(bg: np.ndarray) -> Dict[str, float]:
    h, w = bg.shape
    ys, xs = np.mgrid[0:h, 0:w]
    step = max(1, min(h, w) // 128)
    Y = ys[::step, ::step].ravel().astype(float)
    X = xs[::step, ::step].ravel().astype(float)
    Z = bg[::step, ::step].ravel().astype(float)
    A = np.column_stack([X, Y, np.ones_like(X)])
    try:
        coef, *_ = np.linalg.lstsq(A, Z, rcond=None)
        pred = A @ coef
        resid = Z - pred
        return {
            "grad_x": float(coef[0]), "grad_y": float(coef[1]),
            "amplitude": float(np.percentile(pred, 97) - np.percentile(pred, 3)),
            "residual_std": float(np.std(resid)),
            "range": float(np.percentile(Z, 97) - np.percentile(Z, 3)),
        }
    except Exception:  # noqa: BLE001
        return {"grad_x": 0.0, "grad_y": 0.0, "amplitude": 0.0,
                "residual_std": 0.0, "range": 0.0}


def find_trails(dets: List[Detection], min_len_px: float = 40.0,
                min_elong: float = 4.0) -> List[dict]:
    trails = []
    for d in dets:
        length = d.fwhm * d.elong
        if d.elong >= min_elong and length >= min_len_px:
            trails.append({"x": d.x, "y": d.y, "length": length,
                           "pa": d.pa, "elong": d.elong})
    return trails


def analyse(dets: List[Detection], bg: np.ndarray, noise: float,
            gray: np.ndarray, exif: Optional[Dict[str, str]] = None) -> Dict:
    fwhms = np.array([d.fwhm for d in dets]) if dets else np.array([])
    elongs = np.array([d.elong for d in dets]) if dets else np.array([])
    prof = radial_profile(bg)
    grad = plane_gradient(bg)
    trails = find_trails(dets)
    h, w = gray.shape
    corner = float(np.mean([prof[0], prof[-1]])) if prof else 0.0
    center = float(prof[len(prof) // 2]) if prof else 0.0
    vign = 0.0
    if center > 1e-6:
        vign = max(0.0, (center - corner) / center)

    # edge sharpness vs centre (coma / field curvature indicator)
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    if dets:
        rr = np.hypot(np.array([d.x for d in dets]) - cx,
                      np.array([d.y for d in dets]) - cy)
        rmax = math.hypot(cx, cy) or 1.0
        inner = np.array([d.fwhm for d, r in zip(dets, rr) if r < 0.35 * rmax])
        outer = np.array([d.fwhm for d, r in zip(dets, rr) if r > 0.75 * rmax])
    else:
        inner = outer = np.array([])

    stats = {
        "n_stars": len(dets),
        "noise": float(noise),
        "fwhm_median": float(np.median(fwhms)) if fwhms.size else None,
        "fwhm_p10": float(np.percentile(fwhms, 10)) if fwhms.size else None,
        "fwhm_p90": float(np.percentile(fwhms, 90)) if fwhms.size else None,
        "elong_median": float(np.median(elongs)) if elongs.size else None,
        "elong_p90": float(np.percentile(elongs, 90)) if elongs.size else None,
        "round_star_ratio": float((elongs < 1.15).mean()) if elongs.size else None,
        "saturated": int(sum(1 for d in dets if d.saturated)),
        "hot_pixels": int(sum(1 for d in dets if d.area <= 2 and d.peak > 0.5)),
        "n_trails": len(trails),
        "trail_pa": float(np.median([t["pa"] for t in trails])) if trails else None,
        "trail_len_p90": float(np.percentile([t["length"] for t in trails], 90)) if trails else None,
        "vignetting": float(vign),
        "radial_profile": prof,
        "gradient": grad,
        "fwhm_inner": float(np.median(inner)) if inner.size else None,
        "fwhm_outer": float(np.median(outer)) if outer.size else None,
        "field_asymmetry": (float(np.median(outer) / np.median(inner))
                            if inner.size and outer.size and np.median(inner) > 0 else None),
        "exif": exif or {},
    }
    return stats
