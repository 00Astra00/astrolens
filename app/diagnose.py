"""Turn the raw image measurements into a human readable quality report."""
from __future__ import annotations

import math
from typing import Dict, List, Optional

SEV = {"good": "good", "info": "info", "warn": "warn", "bad": "bad"}
LABEL = {"good": "良好", "info": "提示", "warn": "注意", "bad": "问题"}


def _f(exif: Dict, *keys) -> Optional[float]:
    for k in keys:
        v = exif.get(k)
        if v in (None, ""):
            continue
        try:
            return float(str(v).split()[0])
        except (TypeError, ValueError):
            continue
    return None


def build_report(stats: Dict, meta: Dict) -> Dict:
    """meta: wcs info, exif, solve method, instrument guesses."""
    exif = stats.get("exif") or {}
    scale = meta.get("pixel_scale") or None
    findings: List[Dict] = []

    def add(key, title, sev, detail, advice=""):
        findings.append({"key": key, "title": title, "severity": sev,
                         "detail": detail, "advice": advice,
                         "severity_label": LABEL[sev]})

    fwhm = stats.get("fwhm_median")
    n_stars = stats.get("n_stars") or 0
    elong = stats.get("elong_median")
    elong90 = stats.get("elong_p90")
    asym = stats.get("field_asymmetry")
    grad = stats.get("gradient") or {}
    vig = stats.get("vignetting") or 0.0
    trails = stats.get("n_trails") or 0
    sat = stats.get("saturated") or 0
    hot = stats.get("hot_pixels") or 0
    noise = stats.get("noise") or 0.0
    exposure = _f(exif, "ExposureTime", "ShutterSpeedValue")
    iso = _f(exif, "ISOSpeedRatings", "PhotographicSensitivity")
    fnum = _f(exif, "FNumber")
    focal = _f(exif, "FocalLength")

    # ---- star count / detectability ---------------------------------------
    if n_stars < 5:
        add("stars", "可用恒星不足", "bad",
            f"整幅图只检测到 {n_stars} 颗恒星。",
            "解算与标注都需要至少 5～10 颗可辨认的恒星。请确认照片确实指向天空、"
            "没有严重拖线或整体过曝。")
    elif n_stars < 20:
        add("stars", "可用恒星偏少", "warn",
            f"检测到 {n_stars} 颗恒星，数量偏少。",
            "可能是曝光时间不足、对焦不准或视场过小。如果可以，增加总曝光时间或换用更大视场。")
    else:
        add("stars", "可识别恒星充足", "good",
            f"检测到 {n_stars} 颗恒星，足以完成精确定位与标注。")

    # ---- focus / seeing ----------------------------------------------------
    if fwhm:
        fwhm_arc = f"{fwhm * scale:.1f}\"" if scale else "未知"
        if fwhm < 1.3:
            add("focus", "对焦与视宁度极佳", "good",
                f"星点半高全宽（FWHM）中位数 {fwhm:.2f} 像素（约 {fwhm_arc}）。",
                "这是非常好的水准，说明对焦准确、当晚大气稳定。")
        elif fwhm < 2.6:
            add("focus", "对焦正常", "good",
                f"星点 FWHM 中位数 {fwhm:.2f} 像素（约 {fwhm_arc}）。",
                "属于正常范围。若想更锐利，可尝试更精细的电子对焦（Bahtinov 或自动对焦程序）。")
        elif fwhm < 4.5:
            add("focus", "星点偏胖", "warn",
                f"星点 FWHM 中位数 {fwhm:.2f} 像素（约 {fwhm_arc}），比通常偏大。",
                "常见原因：① 对焦略有偏差；② 当晚视宁度差；③ 光学系统未热平衡；"
                "④ 叠加时对齐不良。先用单张原图确认，再检查对焦与导星。")
        else:
            add("focus", "星点明显失焦或严重拖线", "bad",
                f"星点 FWHM 中位数 {fwhm:.2f} 像素（约 {fwhm_arc}），显著偏大。",
                "优先检查：对焦是否准确、跟踪是否有拖线、镜头/望远镜是否有露水或结霜。")

    # ---- trailing ----------------------------------------------------------
    if trails:
        pa = stats.get("trail_pa")
        length = stats.get("trail_len_p90")
        horiz = "水平" if pa is not None and (pa < 20 or pa > 160) else "竖直/倾斜"
        add("trail", f"检测到 {trails} 条拖线", "bad" if trails > 3 else "warn",
            f"最长拖线约 {length:.0f} 像素，方向以{horiz}为主（位置角 {pa:.0f}°）。"
            if pa is not None else f"检测到 {trails} 条拖线，最长约 {length:.0f} 像素。",
            "沿赤经方向（东西）的拖线通常是赤道仪跟踪误差或极轴偏差；"
            "若是长直亮线跨越整幅画面，多半是卫星或飞机轨迹——可以在叠加时剔除该帧。")
    elif elong and elong > 1.35:
        add("shape", "星点呈椭圆但未形成拖线", "warn",
            f"星点椭圆度中位数 {elong:.2f}（1.00 为正圆）。",
            "轻微拉长常见于极轴未对准、导星抖动、风的影响，或光学系统的彗差。"
            "若拉长方向在画面各处一致 → 跟踪问题；若越靠边缘越明显 → 光学问题。")

    # ---- roundness ---------------------------------------------------------
    rr = stats.get("round_star_ratio")
    if rr is not None and elong and elong <= 1.35:
        if rr > 0.85:
            add("round", "星点圆润", "good", f"{rr * 100:.0f}% 的星点椭圆度小于 1.15。")
        elif rr > 0.65:
            add("round", "星点基本圆润", "info", f"{rr * 100:.0f}% 的星点接近正圆。")
        else:
            add("round", "星点圆度不足", "warn",
                f"只有 {rr * 100:.0f}% 的星点接近正圆。",
                "建议检查极轴对准精度、导星参数与平衡。")

    # ---- field asymmetry (coma / field curvature) -------------------------
    if asym:
        if asym < 1.25:
            add("field", "全画幅星点一致", "good",
                f"边缘星点与中心星点的 FWHM 之比为 {asym:.2f}，说明像场很平整。")
        elif asym < 1.8:
            add("field", "边缘略有劣化", "info",
                f"边缘/中心 FWHM 之比 {asym:.2f}。",
                "轻微彗差或场曲属于正常现象。缩小光圈 1～2 档，或加装平场镜可以改善。")
        else:
            add("field", "边缘像差明显", "warn",
                f"边缘星点比中心胖 {asym:.2f} 倍。",
                "典型的彗差或场曲。建议：① 缩小光圈；② 使用平场镜/减焦平场镜；"
                "③ 若用折射镜，检查后截距是否合适。")

    # ---- background gradient ----------------------------------------------
    amp = grad.get("amplitude") or 0.0
    rng = grad.get("range") or 0.0
    if rng > 0.30:
        add("gradient", "背景亮度梯度很大", "warn",
            f"背景在画面两端的差值为 {rng * 100:.0f}% 动态范围。",
            "通常来自城市光污染、月光或附近光源。拍摄时尽量远离光源、加装光害滤镜，"
            "后期用背景提取（DBE/ABE）校正。")
    elif rng > 0.15:
        add("gradient", "背景存在一定梯度", "info",
            f"背景两端差值约 {rng * 100:.0f}%。",
            "后期做一次背景平坦化即可，不影响主体。")
    else:
        add("gradient", "背景均匀", "good", f"背景两端差值仅 {rng * 100:.0f}%，天空条件不错。")

    # ---- vignetting --------------------------------------------------------
    if vig > 0.25:
        add("vignette", "暗角明显", "warn",
            f"画面中心的背景比边缘亮 {vig * 100:.0f}%。",
            "必须拍摄平场帧（flat）并做平场校准，否则叠加后会出现同心圆状亮度不均。")
    elif vig > 0.12:
        add("vignette", "存在轻微暗角", "info",
            f"中心比边缘亮 {vig * 100:.0f}%。",
            "建议拍摄平场帧；若已在用平场镜，检查后截距。")

    # ---- saturation / hot pixels ------------------------------------------
    if sat > max(6, n_stars * 0.25):
        add("saturation", f"{sat} 颗星过曝", "warn",
            f"有 {sat} 颗星的核心达到饱和。",
            "亮星过曝会丢失颜色，也影响星点质心精度。可缩短单帧曝光、降低增益/ISO，"
            "通过增加帧数弥补总曝光。")
    if hot > max(10, n_stars * 0.3):
        add("hotpix", f"疑似坏点/热噪点 {hot} 个", "info",
            f"检测到 {hot} 个单像素亮斑。",
            "拍摄暗场帧（dark）并在叠加时剔除，或开启相机的坏点抑制。")

    # ---- noise -------------------------------------------------------------
    if noise > 0.02:
        add("noise", "背景噪声偏高", "info",
            f"背景噪声（σ）为 {noise * 100:.1f}% 满量程。",
            "增加总积分时间是最有效的降噪手段；也可以用抖动（dither）配合剔除。")

    # ---- capture parameters -----------------------------------------------
    params = []
    if exposure:
        params.append(f"曝光 {exposure:g}s")
    if fnum:
        params.append(f"光圈 f/{fnum:g}")
    if iso:
        params.append(f"ISO {iso:g}")
    if focal:
        params.append(f"焦距 {focal:g}mm")
    if params:
        add("params", "拍摄参数", "info", "、".join(params))
    if focal and scale:
        add("sampling", "像元采样", "info",
            f"当前为 {scale:.2f}\"/像素（焦距 {focal:g}mm 对应）。",
            "采样在 1～2\"/像素 之间通常最佳；过大则浪费分辨率，"
            "过小（<0.5\"/像素）容易欠采样导致星点发硬。")

    counts = {k: sum(1 for f in findings if f["severity"] == k) for k in LABEL}
    score = 100 - counts["warn"] * 8 - counts["bad"] * 20
    score = max(30, min(100, score))

    tips = [f["advice"] for f in findings if f["severity"] in ("warn", "bad") and f["advice"]]
    return {
        "findings": findings,
        "counts": counts,
        "score": score,
        "grade": "优秀" if score >= 90 else ("良好" if score >= 75 else
                                             ("一般" if score >= 60 else "需要改进")),
        "top_tips": tips[:4],
        "metrics": {
            "n_stars": n_stars,
            "fwhm_px": fwhm,
            "fwhm_arcsec": (fwhm * scale) if (fwhm and scale) else None,
            "elongation": elong,
            "elongation_p90": elong90,
            "round_ratio": rr,
            "field_asymmetry": asym,
            "gradient_range": rng,
            "vignetting": vig,
            "trails": trails,
            "saturated": sat,
            "hot_pixels": hot,
            "noise": noise,
        },
    }
