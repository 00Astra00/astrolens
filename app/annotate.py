"""Render an annotated overlay on top of the uploaded photograph."""
from __future__ import annotations

import math
import os
from typing import Dict, List, Sequence, Tuple

import numpy as np

from .astro import D2R, SimpleWCS, fmt_size
from .catalog import Catalog

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",       # 微软雅黑
    r"C:\Windows\Fonts\msyhl.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

TYPE_COLOR = {
    "G": (120, 190, 255), "GPair": (120, 190, 255), "GTrpl": (120, 190, 255),
    "GGroup": (120, 190, 255),
    "GCl": (255, 214, 120), "OCl": (255, 236, 140), "Cl+N": (255, 220, 150),
    "PN": (140, 255, 220), "HII": (255, 140, 180), "SNR": (255, 120, 120),
    "Neb": (255, 160, 200), "RfN": (150, 190, 255), "EmN": (255, 140, 180),
    "DrkN": (190, 170, 255),
}


def _font(size: int):
    from PIL import ImageFont
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:  # noqa: BLE001
                continue
    return ImageFont.load_default()


def _stretch_array(arr: np.ndarray) -> np.ndarray:
    """Gentle asinh stretch so faint detail becomes visible."""
    a = np.asarray(arr, dtype=np.float32)
    if a.max() > 1.5:
        a = a / 255.0
    lo = float(np.percentile(a, 1.0))
    hi = float(np.percentile(a, 99.9))
    if hi <= lo:
        lo, hi = float(a.min()), float(a.max()) or 1.0
    a = np.clip((a - lo) / (hi - lo), 0, 1)
    a = np.arcsinh(a * 12.0) / math.asinh(12.0)
    return (np.clip(a, 0, 1) * 255).astype(np.uint8)


# ------------------------------------------------------------------ collect
def collect_objects(cat: Catalog, wcs: SimpleWCS, mag_limit: float = 99.0,
                    star_mag_limit: float = 8.0, star_bright_limit: float = 5.4) -> List[Dict]:
    """Deep-sky objects and notable stars that fall on the frame."""
    cra, cdec = wcs.center_sky()
    radius = wcs.corner_radius_deg() * 1.02
    out: List[Dict] = []

    for o in cat.cone_dso(cra, cdec, radius):
        if not bool(np.atleast_1d(wcs.inside(np.array([o["ra"]]),
                                             np.array([o["dec"]]), margin_px=8.0))[0]):
            continue
        mag = o.get("mag_v") if o.get("mag_v") is not None else o.get("mag_b")
        if mag is not None and mag > mag_limit:
            continue
        x, y = wcs.sky_to_pixel(o["ra"], o["dec"])
        out.append({
            "kind": "dso", "name": o["name"], "label": o["label"],
            "name_zh": o.get("zh") or "", "common": o.get("common") or "",
            "type": o.get("type") or "", "type_zh": o.get("type_zh") or "天体",
            "ra": o["ra"], "dec": o["dec"],
            "x": float(np.atleast_1d(x)[0]), "y": float(np.atleast_1d(y)[0]),
            "mag": mag, "ly": o.get("ly"),
            "majax_deg": o.get("majax") or 0.0, "minax_deg": o.get("minax") or 0.0,
            "pa_deg": o.get("pa") or 0.0,
            "messier": o.get("messier") or "",
            "const": o.get("const") or "",
            "prominence": o.get("prominence") or 0.0,
        })

    sidx = cat.cone_stars(cra, cdec, radius, mag_limit=star_mag_limit, limit=6000)
    for i in sidx:
        ra = float(cat.stars["ra"][i])
        dec = float(cat.stars["dec"][i])
        if not bool(np.atleast_1d(wcs.inside(np.array([ra]), np.array([dec]),
                                             margin_px=8.0))[0]):
            continue
        parts = cat.star_label_parts(int(i))
        named = bool(parts["proper"])
        if not (named or float(cat.stars["mag"][i]) <= star_bright_limit):
            continue
        x, y = wcs.sky_to_pixel(ra, dec)
        out.append({
            "kind": "star",
            "name": parts["proper"] or parts["bayer"] or parts["hip"],
            "label": parts["bayer"] or parts["proper"] or parts["hip"],
            "name_zh": parts["zh"], "bayer": parts["bayer"], "flam": parts["flam"],
            "hip": parts["hip"], "spect": parts["spect"],
            "type": "star", "type_zh": "恒星", "ra": ra, "dec": dec,
            "x": float(np.atleast_1d(x)[0]), "y": float(np.atleast_1d(y)[0]),
            "mag": float(cat.stars["mag"][i]),
        })

    out.sort(key=lambda o: (
        0 if o["kind"] == "dso" else 1,
        -(o.get("prominence") or 0.0) if o["kind"] == "dso" else (o.get("mag") or 99.0)))
    return out


# ------------------------------------------------------------------- render
def render_annotated(image_path: str, wcs: SimpleWCS, objects: Sequence[Dict],
                     out_path: str, max_side: int = 2200, show_grid: bool = True,
                     show_stars: bool = True, stretch: bool = True) -> Dict:
    from PIL import Image, ImageDraw, ImageOps

    im = Image.open(image_path)
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    src_w, src_h = im.size
    scale = min(1.0, max_side / max(src_w, src_h))
    if scale < 1.0:
        im = im.resize((max(1, int(src_w * scale)), max(1, int(src_h * scale))),
                       Image.LANCZOS)
    if stretch:
        im = Image.fromarray(_stretch_array(np.asarray(im)))

    W, H = im.size
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f_small = _font(max(12, int(min(W, H) / 95)))
    f_big = _font(max(15, int(min(W, H) / 65)))

    kx, ky = W / float(wcs.width), H / float(wcs.height)
    try:
        inv = np.linalg.inv(wcs.affine)
    except np.linalg.LinAlgError:
        inv = None

    if show_grid and inv is not None:
        _draw_grid(d, wcs, kx, ky, W, H)

    for o in objects:
        if o["kind"] == "star" and not show_stars:
            continue
        x, y = o["x"] * kx, o["y"] * ky
        if not (-60 <= x <= W + 60 and -60 <= y <= H + 60):
            continue
        if o["kind"] == "dso":
            col = TYPE_COLOR.get(o.get("type", ""), (255, 210, 120))
            poly = _ellipse_sky(wcs, o, inv)
            if poly:
                pts = [(px * kx, py * ky) for px, py in poly]
                d.line(pts + [pts[0]], fill=col + (220,), width=2, joint="curve")
                rad = max(abs(pts[0][0] - x), abs(pts[0][1] - y), 12.0)
            else:
                rad = 14.0
                d.ellipse([x - rad, y - rad, x + rad, y + rad],
                          outline=col + (220,), width=2)
            label = _dso_label(o)
            _label(d, x + rad + 4, y - 11, label, f_big, col)
        else:
            d.line([x - 7, y, x + 7, y], fill=(255, 255, 255, 170), width=1)
            d.line([x, y - 7, x, y + 7], fill=(255, 255, 255, 170), width=1)
            label = _star_label(o)
            if label:
                _label(d, x + 9, y + 4, label, f_small, (238, 238, 248))

    _scale_bar(d, W, H, wcs, f_small)

    out = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    out.save(out_path, quality=92)
    return {"output": out_path, "width": W, "height": H, "scale": scale}


def _dso_label(o: Dict) -> str:
    label = o["label"]
    if o.get("name_zh"):
        label += " " + o["name_zh"]
    elif o.get("common"):
        label += " " + o["common"].split(",")[0].strip()[:24]
    return label


def _star_label(o: Dict) -> str:
    zh = o.get("name_zh") or ""
    bayer = o.get("label") or ""
    if zh and bayer and bayer not in zh:
        return f"{zh} ({bayer})"
    return zh or bayer or ""


def _ellipse_sky(wcs: SimpleWCS, o: Dict, inv) -> List[Tuple[float, float]]:
    """Ellipse polygon for a deep-sky object, in image pixel coordinates."""
    maj = o.get("majax_deg") or 0.0
    mnr = o.get("minax_deg") or 0.0
    if maj <= 0 or inv is None:
        return []
    if mnr <= 0:
        mnr = maj
    a = (maj / 2.0) * D2R
    b = (mnr / 2.0) * D2R
    pa = math.radians(o.get("pa_deg") or 0.0)
    t = np.linspace(0, 2 * math.pi, 73)
    # major axis direction in the tangent plane: PA measured from north to east
    xi = a * np.cos(t) * math.sin(pa) + b * np.sin(t) * math.cos(pa)
    eta = a * np.cos(t) * math.cos(pa) - b * np.sin(t) * math.sin(pa)
    px = inv[0, 0] * xi + inv[0, 1] * eta
    py = inv[1, 0] * xi + inv[1, 1] * eta
    return list(zip((o["x"] + px).tolist(), (o["y"] + py).tolist()))


def _draw_grid(d, wcs: SimpleWCS, kx: float, ky: float, W: int, H: int):
    col = (110, 170, 255, 65)
    fov, _ = wcs.fov_deg()
    step = 1.0
    for c in (0.25, 0.5, 1.0, 2.0, 5.0, 10.0):
        if 3 <= fov / c <= 14:
            step = c
            break
    cra, cdec = wcs.center_sky()
    radius = wcs.corner_radius_deg()
    lat = math.floor((cdec - radius) / step) * step
    for _ in range(1, 60):
        if lat > cdec + radius:
            break
        lon = 0.0
        lons = np.arange(0.0, 360.0, 0.5)
        xs, ys = wcs.sky_to_pixel(lons, np.full_like(lons, lat))
        xs = np.atleast_1d(xs)
        ys = np.atleast_1d(ys)
        pts = [(a * kx, b * ky) for a, b in zip(xs, ys)
               if -80 < a < wcs.width + 80 and -80 < b < wcs.height + 80]
        if len(pts) > 1:
            d.line(pts, fill=col, width=1)
        lat += step
    lon0 = math.floor((cra - radius) / step) * step
    for _ in range(1, 60):
        if lon0 > cra + radius:
            break
        lats = np.arange(max(-89.9, cdec - radius), min(89.9, cdec + radius), 0.1)
        xs, ys = wcs.sky_to_pixel(np.full_like(lats, lon0 % 360.0), lats)
        xs = np.atleast_1d(xs)
        ys = np.atleast_1d(ys)
        pts = [(a * kx, b * ky) for a, b in zip(xs, ys)
               if -80 < a < wcs.width + 80 and -80 < b < wcs.height + 80]
        if len(pts) > 1:
            d.line(pts, fill=col, width=1)
        lon0 += step


def _label(d, x, y, text, font, color):
    if not text:
        return
    try:
        bbox = d.textbbox((x, y), text, font=font)
    except Exception:  # noqa: BLE001
        bbox = (x, y, x + 8 * len(text), y + 14)
    pad = 3
    d.rectangle([bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad],
                fill=(0, 0, 0, 155))
    d.text((x, y), text, font=font, fill=tuple(color[:3]) + (255,))


def _scale_bar(d, W: int, H: int, wcs: SimpleWCS, font):
    scale = wcs.pixel_scale_arcsec()
    if scale <= 0:
        return
    target_px = W * 0.18
    want_arcsec = target_px * scale
    nice = [5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 18000]
    best = min(nice, key=lambda v: abs(v - want_arcsec))
    px_len = best / scale
    if px_len > W * 0.6:
        return
    x0, y0 = W * 0.05, H * 0.94
    d.line([x0, y0, x0 + px_len, y0], fill=(255, 255, 255, 235), width=3)
    for xx in (x0, x0 + px_len):
        d.line([xx, y0 - 7, xx, y0 + 7], fill=(255, 255, 255, 235), width=3)
    _label(d, x0, y0 - 26, fmt_size(best / 3600.0), font, (255, 255, 255))


def render_thumbnail(image_path: str, out_path: str, max_side: int = 640) -> str:
    from PIL import Image, ImageOps
    im = Image.open(image_path)
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    im.save(out_path, quality=86)
    return out_path
