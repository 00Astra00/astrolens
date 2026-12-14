"""Spherical camera footprints and small mosaics, in J2000 coordinates."""
from __future__ import annotations

import math
from typing import Dict

import numpy as np


def _number(data, key, low, high, default=None):
    try:
        value = float(data.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"构图参数 {key} 必须为数字")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"构图参数 {key} 须在 {low:g}–{high:g} 之间")
    return value


def _basis(ra, dec):
    a, d = np.radians([ra, dec])
    return (np.array([math.cos(d)*math.cos(a), math.cos(d)*math.sin(a), math.sin(d)]),
            np.array([-math.sin(a), math.cos(a), 0.0]),
            np.array([-math.sin(d)*math.cos(a), -math.sin(d)*math.sin(a), math.cos(d)]))


def _coordinates(v):
    v = v / np.linalg.norm(v)
    return [float(math.degrees(math.atan2(v[1], v[0])) % 360),
            float(math.degrees(math.atan2(v[2], math.hypot(v[0], v[1]))))]


def _offset(basis, x, y, angle):
    c, e, n = basis
    s, co = math.sin(angle), math.cos(angle)
    v = c + (x*co + y*s)*e + (-x*s + y*co)*n
    return v / np.linalg.norm(v)


def build(data: Dict, equipment: Dict) -> Dict:
    if not isinstance(data, dict):
        raise ValueError("构图参数格式不正确")
    if not equipment:
        raise ValueError("先选择设备，再设置构图")
    ra = _number(data, "ra", 0, 360) % 360
    dec = _number(data, "dec", -90, 90)
    rotation = _number(data, "rotation_deg", -360, 360, 0) % 360
    rows = _number(data, "rows", 1, 4, 1)
    cols = _number(data, "cols", 1, 4, 1)
    if not rows.is_integer() or not cols.is_integer():
        raise ValueError("马赛克行列数须为整数，最多 4×4")
    rows, cols = int(rows), int(cols)
    overlap = _number(data, "overlap", 0, 0.5, 0.15)
    fw = float(equipment["fov_w_deg"])
    fh = float(equipment["fov_h_deg"])
    if not (math.isfinite(fw) and math.isfinite(fh) and fw > 0 and fh > 0):
        raise ValueError("设备视场无效")
    span_w, span_h = fw*(1+(cols-1)*(1-overlap)), fh*(1+(rows-1)*(1-overlap))
    if math.hypot(span_w, span_h) > 30:
        raise ValueError("当前构图对角跨度超过 30°，请缩小面板数量或使用较小视场设备")
    view_fov = _number(data, "view_fov", 0.2, 150, min(150, max(0.2, max(span_w, span_h)*1.5)))
    survey = data.get("survey", "none")
    if survey not in ("none", "dss2_color", "dss2_red"):
        raise ValueError("不支持的巡天底图")
    base = _basis(ra, dec)
    angle = math.radians(rotation)
    hw, hh = math.tan(math.radians(fw/2)), math.tan(math.radians(fh/2))
    up = math.sin(angle)*base[1] + math.cos(angle)*base[2]
    panels = []
    for row in range(rows):
        for col in range(cols):
            # Column 1 is on the left of a north-up, east-left chart.
            x = ((cols-1)/2-col)*2*hw*(1-overlap)
            y = ((rows-1)/2-row)*2*hh*(1-overlap)
            centre = _offset(base, x, y, angle)
            pra, pdec = _coordinates(centre)
            own = _basis(pra, pdec)
            # Parallel transport the camera's up vector along the short great circle.
            pup = up - np.dot(up, centre)/(1+np.dot(base[0], centre))*(base[0]+centre)
            pa = math.atan2(np.dot(pup, own[1]), np.dot(pup, own[2]))
            corners_xy = [(hw,hh),(-hw,hh),(-hw,-hh),(hw,-hh)]
            corners = [_coordinates(_offset(own,a,b,pa)) for a,b in corners_xy]
            boundary = []
            for i, (a,b) in enumerate(corners_xy):
                a1,b1 = corners_xy[(i+1)%4]
                for step in range(8):
                    t = step/8
                    boundary.append(_coordinates(_offset(own,a+(a1-a)*t,b+(b1-b)*t,pa)))
            panels.append({"index":len(panels)+1,"row":row+1,"col":col+1,
                           "ra":pra,"dec":pdec,"rotation_deg":math.degrees(pa)%360,
                           "corners":corners,"boundary":boundary})
    return {"version":1,"ra":ra,"dec":dec,"rotation_deg":rotation,"rows":rows,"cols":cols,
            "overlap":overlap,"width_deg":fw,"height_deg":fh,"view_fov":view_fov,
            "survey":survey,"panels":panels,
            "note":"位置角为相机上方向相对天球北向东的角度。面板按球面平行移动调整位置角；重叠比例为中心切平面规划值，请复核边界。"}
