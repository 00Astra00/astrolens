"""Natural-language explanation layer.

Two modes:
* **template** (always available, offline) - composes Chinese text purely from
  catalogue facts. Numbers therefore always trace back to a catalogue.
* **LLM** (optional) - asks an OpenAI-compatible endpoint to rewrite the
  structured facts into fluent prose. The prompt forbids inventing numbers.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Sequence

import httpx

from .astro import SimpleWCS, fmt_dec, fmt_dist, fmt_ra, fmt_size

TYPE_BLURB = {
    "G": "这是一个星系，由上千亿颗恒星、气体和尘埃组成，在照片上通常呈现为柔和的椭圆形或旋涡状光斑。",
    "GPair": "这是一对正在相互作用的星系，引力会把它们拉出潮汐尾或物质桥。",
    "GTrpl": "这是一个三重星系系统。",
    "GGroup": "这是一个星系群，由引力束缚的若干个星系组成。",
    "GCl": "这是一个球状星团——上万到数百万颗老年恒星被引力紧紧束缚成的球形天体，是银河系中最古老的天体之一。",
    "OCl": "这是一个疏散星团，几十到几千颗年轻的恒星诞生于同一片分子云，至今仍聚在一起。",
    "Cl+N": "这是一个星团与星云的复合体，年轻恒星正照亮着孕育它们的残留气体。",
    "PN": "这是一个行星状星云。名字有误导性——它其实是类太阳恒星临终时抛出的外层大气，被中心白矮星的紫外辐射激发而发光。",
    "HII": "这是一片电离氢区，也就是恒星形成区：年轻炽热恒星的紫外辐射把周围的氢气电离，让星云发出红色的 Hα 光。",
    "SNR": "这是超新星遗迹——大质量恒星爆炸后向外膨胀的激波壳层，仍在与星际介质相互作用。",
    "Neb": "这是一片星云，由星际气体和尘埃组成。",
    "RfN": "这是一片反射星云，本身不发光，靠反射附近亮星的蓝光而可见，因此通常呈蓝色。",
    "EmN": "这是一片发射星云，气体被附近年轻恒星的紫外辐射激发而自身发光。",
    "DrkN": "这是一片暗星云，是浓密的尘埃云挡住了背后的星光，在星场中表现为明显的“空洞”。",
    "star": "这是一颗恒星。",
}


def _name(o: Dict) -> str:
    parts = []
    if o.get("label"):
        parts.append(o["label"])
    if o.get("name_zh"):
        parts.append(o["name_zh"])
    elif o.get("common"):
        c = o["common"].split(",")[0].strip()
        if c and c not in parts:
            parts.append(c)
    if not parts:
        return "未知天体"
    if len(parts) == 1:
        return parts[0]
    return parts[0] + "（" + "、".join(parts[1:]) + "）"


def object_card(o: Dict, wcs: Optional[SimpleWCS] = None) -> Dict:
    """One structured card per detected object - all numbers come from catalogues."""
    if o["kind"] == "star":
        desc = [f"视星等 {o['mag']:.2f}"]
        if o.get("spect"):
            desc.append(f"光谱型 {o['spect']}")
        if o.get("bayer"):
            desc.append(f"拜耳编号 {o['bayer']}")
        if o.get("hip"):
            desc.append(f"HIP {o['hip']}")
        return {
            "kind": "star", "label": o.get("label"), "name_zh": o.get("name_zh") or "",
            "title": _name(o), "type_zh": "恒星",
            "facts": desc,
            "ra": o["ra"], "dec": o["dec"],
            "ra_hms": fmt_ra(o["ra"]), "dec_dms": fmt_dec(o["dec"]),
            "x": o["x"], "y": o["y"],
            "text": "", "blurb": TYPE_BLURB["star"],
        }

    facts = [f"类型：{o.get('type_zh') or '天体'}"]
    if o.get("mag") is not None:
        facts.append(f"视星等 {o['mag']:.1f}")
    if o.get("majax_deg"):
        size = fmt_size(o["majax_deg"])
        if o.get("minax_deg") and abs(o["minax_deg"] - o["majax_deg"]) > 1e-6:
            size += f" × {fmt_size(o['minax_deg'])}"
        facts.append(f"视大小 {size}")
    if o.get("ly"):
        facts.append(f"距离约 {fmt_dist(o['ly'])}")
    if o.get("const"):
        facts.append(f"位于 {o['const']} 座")
    facts.append(f"赤经 {fmt_ra(o['ra'])}，赤纬 {fmt_dec(o['dec'])}")

    return {
        "kind": "dso", "label": o.get("label"), "name_zh": o.get("name_zh") or "",
        "title": _name(o), "type_zh": o.get("type_zh") or "天体",
        "facts": facts, "ra": o["ra"], "dec": o["dec"],
        "ra_hms": fmt_ra(o["ra"]), "dec_dms": fmt_dec(o["dec"]),
        "x": o["x"], "y": o["y"],
        "messier": o.get("messier") or "",
        "blurb": TYPE_BLURB.get(o.get("type", ""), TYPE_BLURB["Neb"]),
        "text": _template_text(o),
    }


def _template_text(o: Dict) -> str:
    bits = [f"{_name(o)}"]
    t = o.get("type_zh") or "天体"
    bits.append(f"是一个{t}" if t != "星系" else "是一个星系")
    s = "".join(bits) + "。"
    s += TYPE_BLURB.get(o.get("type", ""), "")
    extra = []
    if o.get("ly"):
        extra.append(f"它距离我们约 {fmt_dist(o['ly'])}")
    if o.get("majax_deg"):
        extra.append(f"视直径约 {fmt_size(o['majax_deg'])}")
    if o.get("mag") is not None:
        extra.append(f"亮度为 {o['mag']:.1f} 等")
    if extra:
        s += "，".join(extra) + "。"
    if o.get("name_zh") and o.get("label") and o["label"] not in o["name_zh"]:
        s += f"在星表里的编号是 {o['label']}。"
    return s


def headline(objects: Sequence[Dict], wcs: SimpleWCS, report: Dict) -> str:
    dsos = [o for o in objects if o["kind"] == "dso"]
    cra, cdec = wcs.center_sky()
    loc = f"视场中心位于赤经 {fmt_ra(cra)}、赤纬 {fmt_dec(cdec)}"
    fw, fh = wcs.fov_deg()
    size = f"画面覆盖约 {fmt_size(fw)} × {fmt_size(fh)} 的天空"
    if not dsos:
        return f"{loc}，{size}。画面中没有编目深空天体，主要是一片星场。"
    main = dsos[0]
    n = len(dsos)
    more = f"，另外还拍到了 {n - 1} 个编目天体" if n > 1 else ""
    return (f"{loc}，{size}。画面主体是 {_name(main)}（{main.get('type_zh')}）"
            f"{more}。")


def build_explanation(objects: Sequence[Dict], wcs: SimpleWCS, report: Dict,
                      stats: Dict, llm_text: Optional[str] = None) -> Dict:
    cards = [object_card(o, wcs) for o in objects]
    dsos = [c for c in cards if c["kind"] == "dso"]
    stars = [c for c in cards if c["kind"] == "star"]
    return {
        "headline": headline(objects, wcs, report),
        "objects": cards[:60],
        "n_dso": len(dsos),
        "n_star": len(stars),
        "llm": llm_text or "",
    }


# --------------------------------------------------------------- LLM layer
SYSTEM_PROMPT = """你是一位耐心、严谨的天文科普作者，为天文爱好者解读他们自己拍摄的照片。

严格规则：
1. 只能使用我提供给你的结构化事实（星表数据、图像测量值）。绝对不要编造任何数字——
   不要自己计算距离、年龄、亮度，也不要补充未给出的数值。
2. 如果某个事实没有提供，就不要提及它。
3. 用简体中文，语气亲切但专业，不要用感叹号堆砌情绪。
4. 输出结构：
   - 第一段：用 2-3 句话说明这张照片拍到了什么。
   - 第二段：讲解每个主要天体的物理本质（它是什么、为什么会发光/呈现这种形态）。
   - 第三段：结合给出发的成像质量测量，用通俗的语言指出照片的优点与可改进之处，
     并给出 2-3 条具体、可执行的建议。
   - 最后：如果合适，给一两条"下次可以试试"的观测建议。
5. 全文控制在 500 字以内。不要使用 Markdown 标题。"""


def llm_explain(payload: Dict, cfg) -> Optional[str]:
    """Call an OpenAI-compatible chat completion endpoint."""
    if not cfg.get("llm_enabled"):
        return None
    key = cfg.get("llm_api_key")
    base = (cfg.get("llm_base_url") or "").rstrip("/")
    model = cfg.get("llm_model")
    if not (key and base and model):
        return None
    try:
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "temperature": 0.4,
            "max_tokens": 1200,
        }
        with httpx.Client(timeout=90.0) as cli:
            r = cli.post(f"{base}/chat/completions", json=body,
                         headers={"Authorization": f"Bearer {key}"})
            r.raise_for_status()
            js = r.json()
            return js["choices"][0]["message"]["content"].strip()
    except Exception as e:  # noqa: BLE001
        return f"[AI 解读调用失败：{e}]"


def llm_payload(objects: Sequence[Dict], wcs: SimpleWCS, report: Dict, stats: Dict) -> Dict:
    cra, cdec = wcs.center_sky()
    fw, fh = wcs.fov_deg()
    return {
        "拍摄目标（星表判定）": [
            {"名称": _name(o), "类型": o.get("type_zh"),
             "视星等": o.get("mag"), "视大小角分": round((o.get("majax_deg") or 0) * 60, 2) or None,
             "距离光年": o.get("ly")}
            for o in objects if o["kind"] == "dso"
        ][:8],
        "画面中的亮星": [
            {"名称": _name(o), "星等": round(o["mag"], 2), "光谱型": o.get("spect")}
            for o in objects if o["kind"] == "star"
        ][:10],
        "视场": {"中心赤经度": round(cra, 4), "中心赤纬度": round(cdec, 4),
                 "宽角分": round(fw * 60, 1), "高角分": round(fh * 60, 1),
                 "像素比例角秒": round(wcs.pixel_scale_arcsec(), 3)},
        "成像质量测量": {
            "检出恒星数": stats.get("n_stars"),
            "星点FWHM像素": round(stats["fwhm_median"], 2) if stats.get("fwhm_median") else None,
            "星点椭圆度中位数": round(stats["elong_median"], 3) if stats.get("elong_median") else None,
            "边缘与中心FWHM之比": round(stats["field_asymmetry"], 3) if stats.get("field_asymmetry") else None,
            "背景梯度占动态范围比例": round((stats.get("gradient") or {}).get("range", 0), 3),
            "暗角程度": round(stats.get("vignetting") or 0, 3),
            "检测到拖线数": stats.get("n_trails"),
            "过曝星数": stats.get("saturated"),
        },
        "规则提醒": "只使用上面的数值，不要自行推算或补充任何未给出的数字。",
    }
