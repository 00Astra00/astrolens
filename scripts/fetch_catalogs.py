"""Download and preprocess the catalog data used by AstroLens.

Outputs (into data/catalogs/):
  stars.npz   - bright-star catalog (RA/Dec/mag/names) used for annotation + offline solving
  dso.csv     - deep-sky object catalog derived from OpenNGC
  meta.json   - provenance information

Run:  python scripts/fetch_catalogs.py
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, "data", "catalogs", "raw")
OUT = os.path.join(BASE, "data", "catalogs")

UA = {"User-Agent": "AstroLens/1.0 (personal astronomy helper)"}


def log(*a):
    print(*a, flush=True)


def fetch(urls, dest, min_bytes=200):
    """Try a list of mirror URLs, save the first that works."""
    if os.path.exists(dest) and os.path.getsize(dest) > min_bytes:
        log("  cached:", os.path.basename(dest), os.path.getsize(dest), "bytes")
        return dest
    last = None
    for url in urls:
        try:
            log("  GET", url)
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if len(data) < min_bytes:
                raise ValueError("too small: %d bytes" % len(data))
            with open(dest, "wb") as f:
                f.write(data)
            log("  saved:", os.path.basename(dest), len(data), "bytes")
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            log("  failed:", type(e).__name__, e)
            time.sleep(1)
    raise RuntimeError("all mirrors failed for %s: %s" % (dest, last))


# ---------------------------------------------------------------- OpenNGC ----
OPENNGC_MIRRORS = [
    "https://cdn.jsdelivr.net/gh/mattiaverga/OpenNGC@master/database_files/NGC.csv",
    "https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/NGC.csv",
    "https://gitee.com/mirrors_github/OpenNGC/raw/master/database_files/NGC.csv",
]
OPENNGC_ADD_MIRRORS = [
    "https://cdn.jsdelivr.net/gh/mattiaverga/OpenNGC@master/database_files/addendum.csv",
    "https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/addendum.csv",
]

# -------------------------------------------------------------- HYG stars ----
HYG_MIRRORS = [
    "https://cdn.jsdelivr.net/gh/astronexus/HYG-Database@main/hyg/CURRENT/hygdata_v41.csv",
    "https://raw.githubusercontent.com/astronexus/HYG-Database/main/hyg/CURRENT/hygdata_v41.csv",
    "https://cdn.jsdelivr.net/gh/astronexus/HYG-Database@main/hyg/v3/hyg_v37.csv",
    "https://raw.githubusercontent.com/astronexus/HYG-Database/main/hyg/v3/hyg_v37.csv",
]


def build_dso():
    log("[1/3] OpenNGC -> dso.csv")
    src = fetch(OPENNGC_MIRRORS, os.path.join(CACHE, "openngc.csv"))
    add = None
    try:
        add = fetch(OPENNGC_ADD_MIRRORS, os.path.join(CACHE, "openngc_addendum.csv"), min_bytes=100)
    except Exception as e:  # noqa: BLE001
        log("  addendum skipped:", e)

    rows = []
    files = [src] + ([add] if add else [])
    for path in files:
        with open(path, "r", encoding="utf-8", newline="") as f:
            for rec in csv.DictReader(f, delimiter=";"):
                def g(k):
                    v = (rec.get(k) or "").strip()
                    return v if v else None

                ra_h = g("RA")
                dec = g("Dec")
                if not ra_h or not dec:
                    continue
                try:
                    ra_deg = float(ra_h.split(":")[0]) * 15.0
                    if ":" in ra_h:
                        p = [float(x) for x in ra_h.split(":")]
                        ra_deg = (p[0] + p[1] / 60.0 + p[2] / 3600.0) * 15.0
                    sign = -1.0 if dec.strip().startswith("-") else 1.0
                    dp = [float(x) for x in dec.replace("+", "").replace("-", "").split(":")]
                    dec_deg = sign * (dp[0] + (dp[1] / 60.0 if len(dp) > 1 else 0) + (dp[2] / 3600.0 if len(dp) > 2 else 0))
                except Exception:  # noqa: BLE001
                    continue

                def fnum(k):
                    v = g(k)
                    if not v:
                        return None
                    try:
                        return float(v)
                    except ValueError:
                        return None

                rows.append({
                    "name": g("Name") or "",
                    "type": g("Type") or "",
                    "ra": round(ra_deg, 6),
                    "dec": round(dec_deg, 6),
                    "majax": fnum("MajAx"),
                    "minax": fnum("MinAx"),
                    "pa": fnum("PosAng"),
                    "mag_b": fnum("BMag"),
                    "mag_v": fnum("VMag"),
                    "messier": g("M") or "",
                    "ngc": g("NGC") or "",
                    "ic": g("IC") or "",
                    "common": g("Common names") or "",
                    "identifiers": g("Identifiers") or "",
                    "const": g("Const") or "",
                })

    # de-duplicate by name, preferring the first occurrence (main catalog)
    seen = set()
    uniq = []
    for r in rows:
        if r["name"] in seen:
            continue
        seen.add(r["name"])
        uniq.append(r)

    dest = os.path.join(OUT, "dso.csv")
    with open(dest, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(uniq[0].keys()))
        w.writeheader()
        w.writerows(uniq)
    log("  objects:", len(uniq), "->", dest)
    return len(uniq)


def build_stars():
    log("[2/3] HYG -> stars.npz")
    import numpy as np

    src = fetch(HYG_MIRRORS, os.path.join(CACHE, "hyg.csv"), min_bytes=1_000_000)
    ra, dec, mag, names, bayer, flam, hip, spect = [], [], [], [], [], [], [], []

    with open(src, "r", encoding="utf-8", newline="") as f:
        rd = csv.DictReader(f)
        cols = set(rd.fieldnames or [])
        for rec in rd:
            try:
                m = float(rec.get("mag") or "nan")
            except ValueError:
                continue
            if not (m == m) or m > 11.5:      # keep down to mag 11.5
                continue
            try:
                r_ = float(rec["ra"]) * 15.0  # HYG ra is in hours
                d_ = float(rec["dec"])
            except (KeyError, ValueError):
                continue
            ra.append(r_)
            dec.append(d_)
            mag.append(m)
            nm = (rec.get("proper") or "").strip()
            names.append(nm)
            bayer.append((rec.get("bf") or "").strip() if "bf" in cols else "")
            flam.append((rec.get("flam") or "").strip() if "flam" in cols else "")
            hip.append((rec.get("hip") or "").strip() if "hip" in cols else "")
            spect.append((rec.get("spect") or "").strip() if "spect" in cols else "")

    arr_ra = np.asarray(ra, dtype=np.float32)
    arr_dec = np.asarray(dec, dtype=np.float32)
    arr_mag = np.asarray(mag, dtype=np.float32)
    order = np.argsort(arr_mag)

    dest = os.path.join(OUT, "stars.npz")
    np.savez_compressed(
        dest,
        ra=arr_ra[order],
        dec=arr_dec[order],
        mag=arr_mag[order],
        name=np.asarray(names, dtype=object)[order],
        bayer=np.asarray(bayer, dtype=object)[order],
        flam=np.asarray(flam, dtype=object)[order],
        hip=np.asarray(hip, dtype=object)[order],
        spect=np.asarray(spect, dtype=object)[order],
        allow_pickle=True,
    )
    log("  stars:", len(order), "->", dest)
    return len(order)


def build_zh_names():
    """Small curated Chinese name table for the brightest objects."""
    log("[3/3] Chinese names table")
    stars_zh = {
        "Sirius": "天狼星", "Canopus": "老人星", "Arcturus": "大角星", "Rigil Kentaurus": "南门二",
        "Vega": "织女星", "Capella": "五车二", "Rigel": "参宿七", "Procyon": "南河三",
        "Achernar": "水委一", "Betelgeuse": "参宿四", "Hadar": "马腹一", "Altair": "河鼓二（牛郎星）",
        "Acrux": "十字架二", "Aldebaran": "毕宿五", "Antares": "心宿二", "Spica": "角宿一",
        "Pollux": "北河三", "Fomalhaut": "北落师门", "Deneb": "天津四", "Mimosa": "十字架三",
        "Regulus": "轩辕十四", "Adhara": "弧矢七", "Castor": "北河二", "Gacrux": "十字架一",
        "Shaula": "尾宿八", "Bellatrix": "参宿五", "Elnath": "五车五", "Miaplacidus": "南船五",
        "Alnilam": "参宿二", "Alnair": "鹤一", "Alnitak": "参宿一", "Alioth": "北斗五（玉衡）",
        "Dubhe": "北斗二（天璇）", "Mirfak": "天船三", "Wezen": "弧矢一", "Sargas": "尾宿五",
        "Kaus Australis": "箕宿三", "Avior": "海石一", "Alkaid": "北斗七（摇光）", "Menkalinan": "五车三",
        "Atria": "三角形三", "Alhena": "井宿三", "Peacock": "孔雀十一", "Alsephina": "天狗五",
        "Mirzam": "军市一", "Alphard": "星宿一", "Hamal": "娄宿三", "Diphda": "土司空",
        "Polaris": "北极星（勾陈一）", "Mizar": "北斗六（开阳）", "Merak": "北斗一（天枢）",
        "Phecda": "北斗三（天玑）", "Megrez": "北斗四（天权）", "Denebola": "五帝座一",
        "Algieba": "轩辕十二", "Alphecca": "贯索四", "Vindemiatrix": "东次将", "Zubenelgenubi": "氐宿一",
        "Unukalhai": "蜀", "Rasalhague": "侯", "Sabik": "天市右垣十一", "Shaula ": "尾宿八",
        "Nunki": "斗宿四", "Kaus Media": "箕宿二", "Ascella": "斗宿六", "Alnasl": "箕宿一",
        "Rukbat": "斗宿一", "Menkent": "库楼三", "Alnair ": "鹤一", "Ankaa": "火鸟六",
        "Acamar": "天园六", "Zaurak": "九州殊口二", "Almach": "天大将军一", "Mirach": "奎宿九",
        "Alpheratz": "壁宿二", "Markab": "室宿一", "Scheat": "室宿二", "Algenib": "壁宿一",
        "Enif": "危宿三", "Sadalmelik": "危宿一", "Sadalsuud": "虚宿一", "Deneb Algedi": "垒壁阵四",
        "Altair ": "河鼓二", "Tarazed": "河鼓三", "Alshain": "河鼓一", "Albireo": "辇道增七",
        "Deneb ": "天津四", "Sadr": "天津一", "Gienah": "天津九", "Aljanah": "天津九",
        "Delta Cygni": "天津二", "Izar": "梗河一", "Seginus": "招摇", "Muphrid": "右摄提二",
        "Cor Caroli": "常陈一", "Mizar ": "开阳", "Thuban": "右枢", "Kochab": "北极二",
        "Eltanin": "天棓四", "Rastaban": "天棓三", "Altais": "天厨二", "Alrakis": "天厨一",
        "Grumium": "天棓二", "Betelgeuse ": "参宿四", "Bellatrix ": "参宿五", "Saiph": "参宿六",
        "Meissa": "觜宿一", "Alnitak ": "参宿一", "Alnilam ": "参宿二", "Mintaka": "参宿三",
        "Rigel ": "参宿七", "Sirius ": "天狼星", "Adhara ": "弧矢七", "Wezen ": "弧矢一",
        "Mirzam ": "军市一", "Muliphein": "弧矢增二十二", "Aludra": "弧矢二", "Furud": "丈人一",
        "Canopus ": "老人星", "Suhail": "天记", "Naos": "弧矢增三十二", "Regor": "天社一",
        "Avior ": "海石一", "Miaplacidus ": "南船五", "Aspidiske": "海石二", "Alpha Crucis": "十字架二",
        "Castor ": "北河二", "Pollux ": "北河三", "Alhena ": "井宿三", "Propus": "钺",
        "Tejat": "井宿二", "Mebsuta": "井宿五", "Alzirr": "井宿四", "Wasat": "钺二",
    }
    dest = os.path.join(OUT, "names_zh.json")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump({"stars": stars_zh}, f, ensure_ascii=False, indent=1)
    log("  zh names:", len(stars_zh), "->", dest)


def main():
    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    n_dso = build_dso()
    n_star = build_stars()
    build_zh_names()
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "dso_count": n_dso,
            "star_count": n_star,
            "sources": {
                "dso": "OpenNGC (CC-BY-SA-4.0) https://github.com/mattiaverga/OpenNGC",
                "stars": "HYG Database v4.1 (CC-BY-SA-4.0) https://github.com/astronexus/HYG-Database",
            },
        }, f, ensure_ascii=False, indent=2)
    log("DONE")


if __name__ == "__main__":
    sys.exit(main())
