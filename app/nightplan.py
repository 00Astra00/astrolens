"""Night exposure budget and target-list validation.

The arithmetic follows the StarWhisper Telescope / NGSS night-planning model:

    单目标 = 滤镜数 x (曝光张数 x 曝光时长 + (张数-1) x 间隔) + 转向开销
    一夜容量 = 各时间窗小时数之和 / 单目标

This is a **geometric upper bound**: it deliberately excludes altitude, moon
avoidance, weather and slew paths, so the real number of targets that can be
captured is always smaller. AstroLens reports it as a ceiling, never as a
promise - the same discipline the StarWhisper skill insists on.

Reference: https://doi.org/10.1038/s44172-025-00520-4 (Apache-2.0 skill pack)
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

# Common amateur rigs: (label, focal mm, aperture mm, sensor w x h mm, pixel um)
EQUIPMENT = [
    dict(id="seestar_s50", label="ZWO Seestar S50", focal=250, aperture=50,
         sensor=[5.6, 3.2], pixel=2.9, note="智能望远镜，视场约 1.3°×0.7°"),
    dict(id="seestar_s30", label="ZWO Seestar S30", focal=150, aperture=30,
         sensor=[5.6, 3.2], pixel=2.9, note="广角智能望远镜，视场更大"),
    dict(id="dwarf3", label="DwarfLab Dwarf 3", focal=150, aperture=35,
         sensor=[5.6, 3.2], pixel=2.0, note="双镜智能望远镜"),
    dict(id="dslr_200", label="单反/微单 + 200mm", focal=200, aperture=50,
         sensor=[22.3, 14.9], pixel=3.7, note="经典星野/广域深空组合"),
    dict(id="dslr_50", label="单反/微单 + 50mm", focal=50, aperture=35,
         sensor=[35.8, 23.9], pixel=5.9, note="银河与星座摄影"),
    dict(id="apo_80_560", label="80mm APO + 减焦 (560mm)", focal=448, aperture=80,
         sensor=[23.5, 15.7], pixel=3.8, note="入门深空主力组合"),
    dict(id="newton_150_750", label="150mm 牛反 (750mm)", focal=750, aperture=150,
         sensor=[23.5, 15.7], pixel=3.8, note="中小口径深空"),
    dict(id="sct_8_1280", label="8 英寸施卡 + 减焦 (1280mm)", focal=1280, aperture=203,
         sensor=[23.5, 15.7], pixel=3.8, note="长焦深空与行星"),
    dict(id="phone", label="手机主摄", focal=24, aperture=7,
         sensor=[9.8, 7.3], pixel=1.4, note="星野与流星雨记录"),
]


def equipment_fov(item: Dict) -> Dict:
    """Field of view and sampling for a rig."""
    f = float(item["focal"])
    w_mm, h_mm = item["sensor"]
    fov_w = 2.0 * math.degrees(math.atan(w_mm / (2.0 * f)))
    fov_h = 2.0 * math.degrees(math.atan(h_mm / (2.0 * f)))
    scale = 206.265 * float(item["pixel"]) / f
    return {
        **item,
        "fov_w_deg": round(fov_w, 4),
        "fov_h_deg": round(fov_h, 4),
        "pixel_scale": round(scale, 3),
        "fov_w_arcmin": round(fov_w * 60, 1),
        "fov_h_arcmin": round(fov_h * 60, 1),
    }


def all_equipment() -> List[Dict]:
    return [equipment_fov(e) for e in EQUIPMENT]


# ------------------------------------------------------------------- budget
DEFAULT_CONFIG = {
    "time_windows": {"night": 6.0},
    "constraints": {"d_moon": 30.0},
    "filters": ["L"],
    "exposure": {"count": 20, "time": 30.0, "wait": 0.0},
}


def normalise_config(cfg: Optional[Dict]) -> Dict:
    cfg = dict(cfg or {})
    out = {
        "time_windows": dict(cfg.get("time_windows") or DEFAULT_CONFIG["time_windows"]),
        "constraints": dict(cfg.get("constraints") or DEFAULT_CONFIG["constraints"]),
        "filters": list(cfg.get("filters") or DEFAULT_CONFIG["filters"]),
        "exposure": dict(cfg.get("exposure") or DEFAULT_CONFIG["exposure"]),
    }
    return out


def validate_config(cfg: Dict) -> List[Dict]:
    """Field-level problems, in the spirit of StarWhisper's check-config."""
    problems: List[Dict] = []
    cfg = normalise_config(cfg)

    windows = cfg["time_windows"]
    if not windows:
        problems.append({"level": "error", "field": "time_windows",
                         "message": "没有可用的时间窗"})
    for name, hours in windows.items():
        try:
            h = float(hours)
        except (TypeError, ValueError):
            problems.append({"level": "error", "field": f"time_windows.{name}",
                             "message": f"必须为数字，当前为 {hours!r}"})
            continue
        if h <= 0:
            problems.append({"level": "error", "field": f"time_windows.{name}",
                             "message": "必须为正数"})
        elif h > 14:
            problems.append({"level": "warn", "field": f"time_windows.{name}",
                             "message": f"{h} 小时超过一个夜晚的合理长度"})

    exp = cfg["exposure"]
    for key, allow_zero in (("count", False), ("time", False), ("wait", True)):
        v = exp.get(key)
        try:
            fv = float(v)
        except (TypeError, ValueError):
            problems.append({"level": "error", "field": f"exposure.{key}",
                             "message": f"必须为数字，当前为 {v!r}"})
            continue
        if fv < 0 or (fv == 0 and not allow_zero):
            problems.append({"level": "error", "field": f"exposure.{key}",
                             "message": "必须为正数"})

    if not cfg["filters"]:
        problems.append({"level": "error", "field": "filters", "message": "缺少滤镜"})

    d_moon = cfg["constraints"].get("d_moon")
    try:
        dm = float(d_moon)
        if dm < 0 or dm > 180:
            problems.append({"level": "error", "field": "constraints.d_moon",
                             "message": "月距角必须在 0-180 度之间"})
        elif dm < 15:
            problems.append({"level": "warn", "field": "constraints.d_moon",
                             "message": f"{dm}° 偏小，目标可能离月亮太近"})
    except (TypeError, ValueError):
        problems.append({"level": "error", "field": "constraints.d_moon",
                         "message": f"必须为数字，当前为 {d_moon!r}"})
    return problems


def budget(cfg: Optional[Dict] = None, slew_seconds: float = 60.0) -> Dict:
    """Per-target time and how many targets fit (a geometric upper bound).

    The rounding mirrors ``plan_night.py`` exactly (2 decimals for minutes, 1 for
    seconds) so the built-in port and the official script are interchangeable:
    the same configuration produces the same numbers whichever engine ran.
    ``scripts/check_starwhisper.py`` enforces that.
    """
    cfg = normalise_config(cfg)
    exp = cfg["exposure"]
    count = float(exp.get("count") or 0)
    exp_time = float(exp.get("time") or 0)
    wait_min = float(exp.get("wait") or 0)
    n_filters = len(cfg["filters"]) or 1

    per_filter = count * exp_time + max(count - 1, 0) * wait_min * 60.0
    per_target = n_filters * per_filter + float(slew_seconds)
    windows = {k: float(v) for k, v in cfg["time_windows"].items()}
    total_hours = sum(windows.values())
    capacity = (total_hours * 3600.0) / per_target if per_target > 0 else 0.0

    return {
        "filters": cfg["filters"],
        "exposures_per_filter": count,
        "exposure_seconds": exp_time,
        "wait_minutes_between_exposures": wait_min,
        "slew_overhead_seconds": float(slew_seconds),
        "per_filter_seconds": round(per_filter, 1),
        "seconds_per_target": round(per_target, 1),
        "minutes_per_target": round(per_target / 60.0, 2),
        "window_hours": windows,
        "total_window_hours": round(total_hours, 2),
        "targets_that_fit": int(capacity),
        "capacity_exact": round(capacity, 2),
        "integration_minutes": round(n_filters * count * exp_time / 60.0, 1),
        "note": "几何容量上界，未计入方位角、月亮规避、天气与转向路径；"
                "实际可拍数量一定更少",
    }


def lint_targets(rows: Sequence[Dict], cfg: Optional[Dict] = None,
                 slew_seconds: float = 60.0) -> Dict:
    """Validate a target table before anyone commits to a night."""
    cap = budget(cfg, slew_seconds)["targets_that_fit"]
    errors: List[Dict] = []
    warns: List[Dict] = []
    seen: Dict[str, int] = {}
    ok_rows = 0

    for i, r in enumerate(rows):
        name = (r.get("name") or r.get("target") or r.get("objname")
                or r.get("source_name") or "").strip()
        ra = r.get("ra", r.get("RA"))
        dec = r.get("dec", r.get("DEC", r.get("decl")))
        if not name:
            errors.append({"row": i + 1, "message": "缺少目标名（name / target / objname）"})
            continue
        try:
            ra_f = float(ra)
        except (TypeError, ValueError):
            errors.append({"row": i + 1, "target": name, "message": f"RA 无法解析：{ra!r}"})
            continue
        try:
            dec_f = float(dec)
        except (TypeError, ValueError):
            errors.append({"row": i + 1, "target": name, "message": f"Dec 无法解析：{dec!r}"})
            continue
        if not (0.0 <= ra_f <= 360.0):
            errors.append({"row": i + 1, "target": name,
                           "message": f"RA 超出 0-360°，当前 {ra_f}"})
            continue
        if not (-90.0 <= dec_f <= 90.0):
            errors.append({"row": i + 1, "target": name,
                           "message": f"Dec 超出 ±90°，当前 {dec_f}"})
            continue
        key = name.lower()
        if key in seen:
            # a duplicate wastes a slot in a real night, and the official
            # StarWhisper linter calls it an error - so does this one, otherwise
            # the verdict would change just because the skill pack is absent
            errors.append({"row": i + 1, "target": name,
                           "message": f"与第 {seen[key]} 行重复"})
            continue
        seen[key] = i + 1
        ok_rows += 1

    if ok_rows > cap:
        warns.append({"message": f"目标数 {ok_rows} 超过一夜几何容量 {cap}，"
                                 f"需要取舍或分夜"})
    return {
        "rows": len(rows), "valid": ok_rows, "errors": errors, "warnings": warns,
        "capacity": cap,
        "verdict": "可提交" if not errors else "存在错误，先修正",
    }
