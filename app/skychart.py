"""Sky-chart data service.

Serves everything the interactive star map needs. The client performs the
projection itself so panning and zooming stay smooth; the server only supplies
the objects inside the requested field.

Reference data (constellation figures, names, Milky Way outline) comes from
d3-celestial by Olaf Frohn, BSD-3-Clause.
"""
from __future__ import annotations

import json
import math
import os
import threading
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .astro import D2R, R2D, angsep
from .catalog import catalog
from .config import CATALOG_DIR

# --------------------------------------------------------------- Chinese names
CONSTELLATION_ZH = {
    "And": "仙女座", "Ant": "唧筒座", "Aps": "天燕座", "Aqr": "宝瓶座", "Aql": "天鹰座",
    "Ara": "天坛座", "Ari": "白羊座", "Aur": "御夫座", "Boo": "牧夫座", "Cae": "雕具座",
    "Cam": "鹿豹座", "Cnc": "巨蟹座", "CVn": "猎犬座", "CMa": "大犬座", "CMi": "小犬座",
    "Cap": "摩羯座", "Car": "船底座", "Cas": "仙后座", "Cen": "半人马座", "Cep": "仙王座",
    "Cet": "鲸鱼座", "Cha": "蝘蜓座", "Cir": "圆规座", "Col": "天鸽座", "Com": "后发座",
    "CrA": "南冕座", "CrB": "北冕座", "Crv": "乌鸦座", "Crt": "巨爵座", "Cru": "南十字座",
    "Cyg": "天鹅座", "Del": "海豚座", "Dor": "剑鱼座", "Dra": "天龙座", "Equ": "小马座",
    "Eri": "波江座", "For": "天炉座", "Gem": "双子座", "Gru": "天鹤座", "Her": "武仙座",
    "Hor": "时钟座", "Hya": "长蛇座", "Hyi": "水蛇座", "Ind": "印第安座", "Lac": "蝎虎座",
    "Leo": "狮子座", "LMi": "小狮座", "Lep": "天兔座", "Lib": "天秤座", "Lup": "豺狼座",
    "Lyn": "天猫座", "Lyr": "天琴座", "Men": "山案座", "Mic": "显微镜座", "Mon": "麒麟座",
    "Mus": "苍蝇座", "Nor": "矩尺座", "Oct": "南极座", "Oph": "蛇夫座", "Ori": "猎户座",
    "Pav": "孔雀座", "Peg": "飞马座", "Per": "英仙座", "Phe": "凤凰座", "Pic": "绘架座",
    "Psc": "双鱼座", "PsA": "南鱼座", "Pup": "船尾座", "Pyx": "罗盘座", "Ret": "网罟座",
    "Sge": "天箭座", "Sgr": "人马座", "Sco": "天蝎座", "Scl": "玉夫座", "Sct": "盾牌座",
    "Ser": "巨蛇座", "Sex": "六分仪座", "Tau": "金牛座", "Tel": "望远镜座", "Tri": "三角座",
    "TrA": "南三角座", "Tuc": "杜鹃座", "UMa": "大熊座", "UMi": "小熊座", "Vel": "船帆座",
    "Vir": "室女座", "Vol": "飞鱼座", "Vul": "狐狸座",
}

# planets shown on the chart: (key, Chinese name, colour hint)
PLANETS = [
    ("sun", "太阳", "#ffd27a"),
    ("moon", "月球", "#e8eef8"),
    ("mercury", "水星", "#c9c2b6"),
    ("venus", "金星", "#fff0c2"),
    ("mars", "火星", "#ff9b6a"),
    ("jupiter", "木星", "#ffd9a0"),
    ("saturn", "土星", "#f0dda6"),
    ("uranus", "天王星", "#a8e6ef"),
    ("neptune", "海王星", "#8fb4ff"),
]

DSO_SYMBOL = {
    "G": "galaxy", "GPair": "galaxy", "GTrpl": "galaxy", "GGroup": "galaxy",
    "GCl": "glob", "OCl": "open", "Cl+N": "open",
    "PN": "pn", "HII": "neb", "SNR": "neb", "Neb": "neb", "RfN": "neb",
    "EmN": "neb", "DrkN": "dark",
}


class SkyStatic:
    """Constellation figures, names and the Milky Way outline (loaded once)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self.figures: List[dict] = []
        self.names: List[dict] = []
        self.milkyway: List[list] = []

    def load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            self.figures, self.names = self._read_constellations()
            self.milkyway = self._read_milkyway()

    def _read_constellations(self):
        path = os.path.join(CATALOG_DIR, "constellations.json")
        if not os.path.exists(path):
            return [], []
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:  # noqa: BLE001
            return [], []
        figs = d.get("figures") or []
        names = []
        for n in (d.get("names") or []):
            n = dict(n)
            n["zh"] = CONSTELLATION_ZH.get(n.get("id", ""), n.get("zh") or "")
            names.append(n)
        return figs, names

    def _read_milkyway(self):
        path = os.path.join(CATALOG_DIR, "milkyway.json")
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f).get("polygons") or []
        except Exception:  # noqa: BLE001
            return []

    # ------------------------------------------------------------------
    def payload(self) -> Dict:
        self.load()
        return {"figures": self.figures, "names": self.names,
                "milkyway": self.milkyway,
                "source": "d3-celestial (BSD-3-Clause)"}


sky_static = SkyStatic()


# ------------------------------------------------------------------ queries
def _visible_mask(ra: np.ndarray, dec: np.ndarray, ra0: float, dec0: float,
                  radius: float) -> np.ndarray:
    a = np.asarray(ra, dtype=float) * D2R
    d = np.asarray(dec, dtype=float) * D2R
    a0, d0 = ra0 * D2R, dec0 * D2R
    cosd = np.sin(d) * math.sin(d0) + np.cos(d) * math.cos(d0) * np.cos(a - a0)
    return np.arccos(np.clip(cosd, -1.0, 1.0)) * R2D <= radius


def chart_stars(ra0: float, dec0: float, radius_deg: float, mag_limit: float,
                limit: int = 6000) -> Dict:
    """Stars inside a cone, from whichever catalogue is dense enough."""
    catalog.load()
    use_deep = False
    if catalog.has_deep and radius_deg < 8.0:
        # narrow fields need the deep index; the bright catalogue is too sparse
        n_deep = len(catalog.cone_deep(ra0, dec0, radius_deg, mag_limit, limit))
        if n_deep >= 25:
            use_deep = True

    if use_deep:
        idx = catalog.cone_deep(ra0, dec0, radius_deg, mag_limit, limit)
        src_ra = catalog.deep["ra"]
        src_dec = catalog.deep["dec"]
        src_mag = catalog.deep["mag"]
        names = None
        # overlay names from the bright catalogue so labels still appear
        nidx = catalog.cone_stars(ra0, dec0, radius_deg, 6.5, 4000)
        named = {}
        for i in nidx:
            key = (round(float(catalog.stars["ra"][i]), 3),
                   round(float(catalog.stars["dec"][i]), 3))
            named[key] = catalog.star_label_parts(int(i))
    else:
        idx = catalog.cone_stars(ra0, dec0, radius_deg, mag_limit, limit)
        src_ra = catalog.stars["ra"]
        src_dec = catalog.stars["dec"]
        src_mag = catalog.stars["mag"]
        names = catalog.stars["name"]
        nidx = idx
        named = None

    ra = np.asarray(src_ra[idx], dtype=float) if len(idx) else np.array([])
    dec = np.asarray(src_dec[idx], dtype=float) if len(idx) else np.array([])
    mag = np.asarray(src_mag[idx], dtype=float) if len(idx) else np.array([])

    # ---- colour class ------------------------------------------------------
    # Derived from the spectral type's first letter (the HYG catalogue carries
    # that). The client turns the class index into an RGB tint, which is what
    # gives the chart its visual signature without shipping colour per star.
    cls: List[int] = []
    if not use_deep and names is not None:
        specs = catalog.stars["spect"]
        for i in idx:
            cls.append(_spectral_class(str(specs[i] or "")))
    else:
        cls = [3] * len(idx)
        if named is not None:
            for k, i in enumerate(idx):
                key = (round(float(src_ra[i]), 3), round(float(src_dec[i]), 3))
                parts = named.get(key)
                if parts and parts.get("spect"):
                    cls[k] = _spectral_class(parts["spect"])

    # build labels: only for stars with a proper name / Bayer letter
    label_idx: List[int] = []
    label_txt: List[str] = []
    label_zh: List[str] = []
    if use_deep and named is not None:
        for k, i in enumerate(idx):
            key = (round(float(src_ra[i]), 3), round(float(src_dec[i]), 3))
            parts = named.get(key)
            if not parts:
                continue
            txt = parts["proper"] or parts["bayer"] or parts["hip"]
            if not txt:
                continue
            label_idx.append(k)
            label_txt.append(parts["proper"] or parts["bayer"] or ("HIP " + parts["hip"]))
            label_zh.append(parts["zh"])
    elif names is not None:
        for k, i in enumerate(idx):
            nm = str(names[i] or "").strip()
            bayer = str(catalog.stars["bayer"][i] or "").strip()
            if not (nm or bayer):
                continue
            label_idx.append(k)
            label_txt.append(nm or bayer)
            label_zh.append(catalog.names_zh.get(nm, ""))

    return {
        "n": int(len(idx)),
        "ra": [round(float(v), 4) for v in ra],
        "dec": [round(float(v), 4) for v in dec],
        "mag": [round(float(v), 2) for v in mag],
        "cls": cls,
        "label_i": label_idx,
        "label": label_txt,
        "label_zh": label_zh,
        "catalog": "gaia" if use_deep else "hyg",
    }


_SPECTRAL_ORDER = "OBAFGKM"


def _spectral_class(spect: str) -> int:
    """0 = O (hot blue) .. 6 = M (cool red); 3 = white, used when unknown."""
    if not spect:
        return 3
    for ch in spect.strip().upper():
        k = _SPECTRAL_ORDER.find(ch)
        if k >= 0:
            return k
        if ch in "WCSRN" and ch != "C":
            return 6
        if ch.isdigit() or ch in "+-":
            break
    return 3


def chart_dsos(ra0: float, dec0: float, radius_deg: float,
               mag_limit: float = 12.0, limit: int = 600) -> List[Dict]:
    catalog.load()
    rows = catalog.cone_dso(ra0, dec0, radius_deg)
    out = []
    for o in rows:
        mag = o.get("mag_v") if o.get("mag_v") is not None else o.get("mag_b")
        if mag is not None and mag > mag_limit:
            continue
        maj = o.get("majax") or 0.0
        # keep the chart readable: at wide fields only show notable objects
        if radius_deg > 25 and not (o.get("messier") or o.get("zh") or maj >= 0.5):
            continue
        out.append({
            "name": o["name"], "label": o["label"],
            "zh": o.get("zh") or "", "common": (o.get("common") or "").split(",")[0].strip(),
            "type": o.get("type") or "", "type_zh": o.get("type_zh") or "",
            "symbol": DSO_SYMBOL.get(o.get("type", ""), "other"),
            "ra": round(o["ra"], 4), "dec": round(o["dec"], 4),
            "mag": mag, "majax": maj, "minax": o.get("minax") or 0.0,
            "pa": o.get("pa") or 0.0,
            "prominence": round(o.get("prominence") or 0.0, 1),
        })
    out.sort(key=lambda d: -d["prominence"])
    return out[:limit]


def constellation_names_in_view(ra0: float, dec0: float,
                                radius_deg: float) -> List[Dict]:
    sky_static.load()
    out = []
    for n in sky_static.names:
        try:
            sep = angsep(ra0, dec0, float(n["ra"]), float(n["dec"]))
        except Exception:  # noqa: BLE001
            continue
        if sep <= radius_deg:
            out.append({"id": n.get("id"), "name": n.get("name"),
                        "zh": n.get("zh") or "", "ra": n["ra"], "dec": n["dec"],
                        "rank": n.get("rank") or 3})
    return out


def figures_in_view(ra0: float, dec0: float, radius_deg: float) -> List[Dict]:
    """Constellation stick figures that intersect the field (with clipping)."""
    sky_static.load()
    out = []
    for fig in sky_static.figures:
        kept = []
        for seg in fig["paths"]:
            chunk: List[list] = []
            for pt in seg:
                ra, dec = float(pt[0]), float(pt[1])
                if angsep(ra0, dec0, ra, dec) <= radius_deg * 1.15:
                    # decongest: keep every point, but this is a sparse line
                    chunk.append([round(ra, 3), round(dec, 3)])
                elif len(chunk) >= 2:
                    kept.append(chunk)
                    chunk = []
                elif chunk:
                    chunk = []
            if len(chunk) >= 2:
                kept.append(chunk)
        if kept:
            out.append({"id": fig["id"], "paths": kept})
    return out
