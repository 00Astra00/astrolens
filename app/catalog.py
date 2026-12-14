"""Catalog loading, spatial indexing and object metadata."""
from __future__ import annotations

import csv
import json
import math
import os
import threading
from typing import Dict, List, Optional, Tuple

import numpy as np

from .config import CATALOG_DIR

# ------------------------------------------------------------------ labels
TYPE_ZH = {
    "G": "星系", "GPair": "星系对", "GTrpl": "星系三重", "GGroup": "星系群",
    "GCl": "球状星团", "OCl": "疏散星团", "Cl+N": "星团+星云",
    "PN": "行星状星云", "HII": "电离氢区", "SNR": "超新星遗迹",
    "Neb": "星云", "RfN": "反射星云", "EmN": "发射星云", "DrkN": "暗星云",
    "*": "恒星", "**": "双星", "*Ass": "星协",
    "Nova": "新星", "NonEx": "不存在", "Dup": "重复条目",
    "Other": "其他", "": "天体",
}

# Curated Chinese names for well-known deep-sky objects (keyed by OpenNGC name)
DSO_ZH = {
    "NGC0224": "仙女座星系", "NGC0598": "三角座星系", "NGC3031": "波德星系",
    "NGC3034": "雪茄星系", "NGC5194": "涡状星系", "NGC5195": "涡状星系伴星系",
    "NGC1976": "猎户座大星云", "NGC1982": "德梅兰星云", "NGC2068": "火焰星云",
    "NGC2071": "火焰星云", "NGC2024": "火焰星云", "NGC2264": "圣诞树星团",
    "NGC2237": "玫瑰星云", "NGC2238": "玫瑰星云", "NGC2239": "玫瑰星云星团",
    "NGC6960": "面纱星云（西）", "NGC6992": "面纱星云（东）", "NGC6995": "面纱星云",
    "NGC6888": "新月星云", "NGC7000": "北美洲星云", "NGC7023": "鸢尾花星云",
    "NGC7293": "螺旋星云", "NGC6543": "猫眼星云", "NGC6853": "哑铃星云",
    "NGC6720": "环状星云", "NGC1952": "蟹状星云", "NGC3587": "猫头鹰星云",
    "NGC7635": "气泡星云", "NGC281": "吃豆人星云", "NGC1499": "加州星云",
    "NGC7822": "NGC7822", "NGC2359": "雷神头盔", "NGC3372": "船底座星云",
    "NGC6334": "猫爪星云", "NGC6357": "龙虾星云", "NGC6188": "战斧星云",
    "NGC2467": "骷髅星云", "NGC6302": "蝴蝶星云", "NGC3132": "八裂星云",
    "NGC3918": "蓝孔雀星云", "NGC6369": "小精灵星云", "NGC6818": "小宝石星云",
    "NGC7027": "魔毯星云", "NGC1514": "水晶球星云", "NGC2371": "双极星云",
    "NGC1360": "知更鸟蛋星云", "NGC3242": "木星幽灵星云", "NGC2392": "爱斯基摩星云",
    "NGC2683": "UFO 星系", "NGC4565": "针状星系", "NGC891": "NGC 891",
    "NGC253": "玉夫座星系", "NGC2903": "NGC 2903", "NGC3628": "汉堡星系",
    "NGC4038": "触须星系", "NGC4039": "触须星系", "NGC5128": "半人马座 A",
    "NGC5139": "半人马座 ω", "NGC6205": "武仙座大球状星团",
    "NGC7078": "飞马座大球状星团", "NGC104":  "杜鹃座 47",
    "NGC0869": "英仙座双星团", "NGC0884": "英仙座双星团",
    "NGC1432": "昴星团", "NGC1435": "昴星团", "NGC2287": "M41",
    "NGC2168": "M35", "NGC2632": "蜂巢星团", "NGC7654": "M52",
    "NGC6705": "野鸭星团", "NGC6475": "托勒密星团", "NGC0752": "M34",
    "NGC1039": "M34", "NGC0752": "M34",
    "IC0434": "马头星云", "IC1396": "象鼻星云", "IC1805": "心脏星云",
    "IC1848": "灵魂星云", "IC405": "火焰星星云", "IC410": "蝌蚪星云",
    "IC443": "水母星云", "IC5146": "茧星云", "IC5070": "鹈鹕星云",
    "IC2118": "女巫头星云", "IC4604": "心宿二反射星云",
    "NGC0595": "蟹状星云", "NGC6853 ": "哑铃星云",
}

# Approximate distances in light years for popular objects (curated, literature values)
DSO_LY = {
    "NGC0224": 2_540_000, "NGC0598": 2_730_000, "NGC3031": 12_000_000,
    "NGC3034": 12_000_000, "NGC5194": 23_000_000, "NGC5195": 23_000_000,
    "NGC1976": 1_344, "NGC1982": 1_600, "NGC2024": 1_400, "NGC2068": 1_400,
    "NGC2264": 2_500, "NGC2237": 5_200, "NGC2238": 5_200, "NGC2239": 5_200,
    "NGC6960": 2_400, "NGC6992": 2_400, "NGC6995": 2_400, "NGC6888": 5_000,
    "NGC7000": 2_600, "NGC7023": 1_300, "NGC7293": 655, "NGC6543": 3_300,
    "NGC6853": 1_360, "NGC6720": 2_570, "NGC1952": 6_500, "NGC3587": 2_030,
    "NGC7635": 11_000, "NGC281": 9_500, "NGC1499": 1_000, "NGC2359": 12_000,
    "NGC3372": 7_500, "NGC6334": 5_500, "NGC6357": 8_000, "NGC6188": 4_000,
    "NGC6302": 4_000, "NGC3132": 2_600, "NGC3242": 2_000, "NGC2392": 6_500,
    "NGC4565": 40_000_000, "NGC253": 11_400_000, "NGC2903": 30_000_000,
    "NGC3628": 35_000_000, "NGC4038": 70_000_000, "NGC5128": 12_000_000,
    "NGC5139": 17_000, "NGC6205": 25_000, "NGC7078": 33_000, "NGC104": 13_000,
    "NGC0869": 7_500, "NGC0884": 7_500, "NGC1432": 444, "NGC2287": 2_300,
    "NGC2168": 2_800, "NGC2632": 577, "NGC7654": 4_600, "NGC6705": 5_600,
    "NGC6475": 980, "NGC1039": 1_500, "IC0434": 1_500, "IC1396": 2_400,
    "IC1805": 7_500, "IC1848": 7_500, "IC405": 1_500, "IC410": 12_000,
    "IC443": 5_000, "IC5146": 4_000, "IC5070": 1_800, "IC2118": 1_000,
}


class SkyGrid:
    """Uniform RA/Dec bucket index for fast cone queries."""

    def __init__(self, ra: np.ndarray, dec: np.ndarray, cell_deg: float = 2.0):
        self.ra = np.asarray(ra, dtype=np.float64)
        self.dec = np.asarray(dec, dtype=np.float64)
        self.cell = float(cell_deg)
        self.n_ra = max(2, int(math.ceil(360.0 / self.cell)))
        self.n_dec = max(2, int(math.ceil(180.0 / self.cell)))
        self.buckets: Dict[Tuple[int, int], List[int]] = {}
        ira = np.clip((self.ra / 360.0 * self.n_ra).astype(np.int32), 0, self.n_ra - 1)
        idec = np.clip(((self.dec + 90.0) / 180.0 * self.n_dec).astype(np.int32), 0, self.n_dec - 1)
        for idx in range(len(self.ra)):
            key = (int(ira[idx]), int(idec[idx]))
            self.buckets.setdefault(key, []).append(idx)

    def cone(self, ra0: float, dec0: float, radius_deg: float) -> np.ndarray:
        r = float(radius_deg)
        dec_lo = max(-90.0, dec0 - r)
        dec_hi = min(90.0, dec0 + r)
        # RA span widens near the poles
        if dec_lo <= -89.5 or dec_hi >= 89.5:
            ra_lo, ra_hi = 0.0, 360.0
        else:
            cosd = math.cos(math.radians(min(abs(dec0) + r, 89.9)))
            half = min(180.0, r / max(cosd, 1e-6) + 0.5)
            ra_lo, ra_hi = ra0 - half, ra0 + half

        i0 = int(math.floor((dec_lo + 90.0) / 180.0 * self.n_dec))
        i1 = int(math.floor((dec_hi + 90.0) / 180.0 * self.n_dec))
        cand: List[int] = []
        seen = set()
        spans = []
        if ra_hi - ra_lo >= 360.0:
            spans = [(0, self.n_ra - 1)]
        else:
            def to_idx(deg):
                return int(math.floor(((deg % 360.0) / 360.0) * self.n_ra))
            a = to_idx(ra_lo)
            b = to_idx(ra_hi)
            if a <= b:
                spans = [(a, b)]
            else:
                spans = [(a, self.n_ra - 1), (0, b)]
        for (a, b) in spans:
            for j in range(max(0, i0), min(self.n_dec - 1, i1) + 1):
                for i in range(a, b + 1):
                    for idx in self.buckets.get((i, j), ()):  # noqa: B007
                        if idx not in seen:
                            seen.add(idx)
                            cand.append(idx)
        if not cand:
            return np.array([], dtype=np.int64)
        cand_arr = np.array(cand, dtype=np.int64)
        # exact angular cut
        ra_c = self.ra[cand_arr] * math.pi / 180.0
        dec_c = self.dec[cand_arr] * math.pi / 180.0
        a0 = ra0 * math.pi / 180.0
        d0 = dec0 * math.pi / 180.0
        cosd = (np.sin(dec_c) * math.sin(d0) +
                np.cos(dec_c) * math.cos(d0) * np.cos(ra_c - a0))
        sep = np.arccos(np.clip(cosd, -1.0, 1.0)) * 180.0 / math.pi
        return cand_arr[sep <= r]


class Catalog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self.stars: Dict[str, np.ndarray] = {}
        self.star_grid: Optional[SkyGrid] = None
        self.deep: Dict[str, np.ndarray] = {}
        self.deep_grid: Optional[SkyGrid] = None
        self.dso: List[dict] = []
        self.dso_grid: Optional[SkyGrid] = None
        self.dso_by_name: Dict[str, dict] = {}
        self.messier: Dict[int, dict] = {}
        self.names_zh: Dict[str, str] = {}

    # ------------------------------------------------------------ loading
    def load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            self._load_stars()
            self._load_deep()
            self._load_dso()
            self._load_zh()
            self._loaded = True

    def _load_stars(self):
        path = os.path.join(CATALOG_DIR, "stars.npz")
        if not os.path.exists(path):
            raise FileNotFoundError(
                "stars.npz missing - run: python scripts/fetch_catalogs.py")
        with np.load(path, allow_pickle=True) as z:
            self.stars = {k: z[k] for k in z.files}
        self.star_grid = SkyGrid(self.stars["ra"], self.stars["dec"], 2.0)

    def _load_deep(self):
        """Gaia-based deep index used for narrow-field plate solving."""
        path = os.path.join(CATALOG_DIR, "stars_deep.npz")
        if not os.path.exists(path):
            self.deep = {}
            self.deep_grid = None
            return
        with np.load(path, allow_pickle=True) as z:
            self.deep = {"ra": z["ra"], "dec": z["dec"], "mag": z["mag"]}
        self.deep_grid = SkyGrid(self.deep["ra"], self.deep["dec"], 1.0)

    @property
    def has_deep(self) -> bool:
        return self.deep_grid is not None and len(self.deep.get("ra", [])) > 0

    def _load_dso(self):
        path = os.path.join(CATALOG_DIR, "dso.csv")
        if not os.path.exists(path):
            raise FileNotFoundError(
                "dso.csv missing - run: python scripts/fetch_catalogs.py")
        rows = []
        with open(path, "r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    r["ra"] = float(r["ra"])
                    r["dec"] = float(r["dec"])
                except (TypeError, ValueError):
                    continue
                for k in ("majax", "minax", "pa", "mag_b", "mag_v"):
                    try:
                        r[k] = float(r[k]) if r.get(k) not in (None, "", "None") else None
                    except (TypeError, ValueError):
                        r[k] = None
                # OpenNGC stores angular diameters in arcminutes; the app uses degrees.
                for k in ("majax", "minax"):
                    if r[k] is not None:
                        r[k] /= 60.0
                r["type_zh"] = TYPE_ZH.get(r.get("type", ""), r.get("type") or "天体")
                r["cat"] = "M" if r.get("messier") else (
                    "NGC" if r.get("ngc") else ("IC" if r.get("ic") else ""))
                mnum = None
                if r.get("messier"):
                    try:
                        mnum = int(str(r["messier"]).strip())
                    except ValueError:
                        mnum = None
                r["mnum"] = mnum
                r["label"] = (f"M{mnum}" if mnum else
                              (r.get("ngc") or r.get("ic") or r.get("name") or ""))
                r["zh"] = DSO_ZH.get(r["name"], "")
                r["ly"] = DSO_LY.get(r["name"])
                # how likely is this object to be the subject of an amateur photo?
                mag = r.get("mag_v") if r.get("mag_v") is not None else r.get("mag_b")
                src = r.get("majax") or 0.0
                promo = 0.0
                if mnum:
                    promo += 62.0
                if r["zh"]:
                    promo += 26.0
                elif r.get("common"):
                    promo += 16.0
                promo += min(src * 55.0, 30.0)
                if mag is not None:
                    promo += max(0.0, 11.0 - mag) * 2.2
                if r.get("type") in ("DrkN", "Dup", "NonEx", "Other", "*", "**"):
                    promo -= 25.0
                r["prominence"] = promo
                rows.append(r)
        self.dso = rows
        self.dso_grid = SkyGrid(np.array([r["ra"] for r in rows]),
                                np.array([r["dec"] for r in rows]), 2.0)
        for r in rows:
            self.dso_by_name[r["name"]] = r
            if r.get("messier"):
                try:
                    self.messier[int(r["messier"])] = r
                except ValueError:
                    pass

    def _load_zh(self):
        path = os.path.join(CATALOG_DIR, "names_zh.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            self.names_zh = {k.strip(): v for k, v in (raw.get("stars") or {}).items()}

    # ------------------------------------------------------------- queries
    def solve_stars(self, source: str = "auto"):
        """Return (ra, dec, mag, grid) of the catalogue used for solving.

        ``auto`` prefers the deep Gaia index (needed for fields below a few
        degrees), falling back to the bright HYG catalogue if it is absent.
        """
        if source == "hyg" or not self.has_deep:
            return (self.stars["ra"], self.stars["dec"], self.stars["mag"],
                    self.star_grid)
        return (self.deep["ra"], self.deep["dec"], self.deep["mag"], self.deep_grid)

    def cone_stars(self, ra0: float, dec0: float, radius_deg: float,
                   mag_limit: float = 99.0, limit: int = 5000):
        if self.star_grid is None:
            return np.array([], dtype=np.int64)
        idx = self.star_grid.cone(ra0, dec0, radius_deg)
        if len(idx) == 0:
            return idx
        keep = self.stars["mag"][idx] <= mag_limit
        idx = idx[keep]
        if len(idx) > limit:
            order = np.argsort(self.stars["mag"][idx])[:limit]
            idx = idx[order]
        return idx

    def cone_deep(self, ra0: float, dec0: float, radius_deg: float,
                  mag_limit: float = 99.0, limit: int = 80000):
        """Cone search on the deep (Gaia) index."""
        if self.deep_grid is None:
            return np.array([], dtype=np.int64)
        idx = self.deep_grid.cone(ra0, dec0, radius_deg)
        if len(idx) == 0:
            return idx
        keep = self.deep["mag"][idx] <= mag_limit
        idx = idx[keep]
        if len(idx) > limit:
            order = np.argsort(self.deep["mag"][idx])[:limit]
            idx = idx[order]
        return idx

    def cone_any(self, ra0: float, dec0: float, radius_deg: float,
                 mag_limit: float = 99.0, min_count: int = 12,
                 limit: int = 80000):
        """Cone search that automatically picks the catalogue rich enough.

        A narrow field has almost no stars in the bright catalogue, so the deep
        index is used whenever it can supply more references.
        """
        deep = self.cone_deep(ra0, dec0, radius_deg, mag_limit, limit)
        if len(deep) >= min_count:
            return deep, "deep"
        bright = self.cone_stars(ra0, dec0, radius_deg, min(11.0, mag_limit), limit)
        if len(bright) > len(deep):
            return bright, "hyg"
        return deep, "deep"

    def cone_dso(self, ra0: float, dec0: float, radius_deg: float) -> List[dict]:
        if self.dso_grid is None:
            return []
        idx = self.dso_grid.cone(ra0, dec0, radius_deg)
        return [self.dso[i] for i in idx]

    def star_name(self, i: int) -> str:
        nm = str(self.stars["name"][i] or "").strip()
        if nm:
            return self.names_zh.get(nm, nm)
        bf = str(self.stars["bayer"][i] or "").strip()
        if bf:
            return bf
        fl = str(self.stars["flam"][i] or "").strip()
        if fl:
            return fl
        hip = str(self.stars["hip"][i] or "").strip()
        return f"HIP {hip}" if hip else ""

    def star_label_parts(self, i: int) -> Dict[str, str]:
        return {
            "proper": str(self.stars["name"][i] or "").strip(),
            "zh": self.names_zh.get(str(self.stars["name"][i] or "").strip(), ""),
            "bayer": str(self.stars["bayer"][i] or "").strip(),
            "flam": str(self.stars["flam"][i] or "").strip(),
            "hip": str(self.stars["hip"][i] or "").strip(),
            "spect": str(self.stars["spect"][i] or "").strip(),
        }

    def resolve_object(self, text: str) -> Optional[dict]:
        """Resolve 'M42', 'NGC 1976', or a name into a catalog row."""
        if not text:
            return None
        t = text.strip().upper().replace(" ", "")
        if t.startswith("M") and t[1:].isdigit():
            return self.messier.get(int(t[1:]))
        for r in self.dso:
            if r["name"].upper() == t:
                return r
        if t.startswith("NGC"):
            num = t[3:].lstrip("0")
            for r in self.dso:
                if r.get("ngc") and r["ngc"].lstrip("0") == num:
                    return r
        for r in self.dso:
            if r.get("common") and t in r["common"].upper().replace(" ", ""):
                return r
        for r in self.dso:
            if r.get("zh") and text.strip() == r["zh"]:
                return r
        return None


catalog = Catalog()
