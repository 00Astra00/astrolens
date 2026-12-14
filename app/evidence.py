"""Compact, inspectable image measurements; no inferred optical diagnosis."""
from __future__ import annotations

import math

import numpy as np


def measure(detections, background, width: int, height: int, detection_scale: float = 1.0):
    usable = [d for d in detections if all(math.isfinite(float(v)) for v in
              (d.x,d.y,d.fwhm,d.elong,d.pa)) and d.fwhm > 0 and 0 <= d.x < width and 0 <= d.y < height]
    cells, samples = [], []
    bh,bw = background.shape
    for row in range(3):
        for col in range(3):
            group = [d for d in usable if min(2,int(d.x/width*3)) == col and min(2,int(d.y/height*3)) == row]
            block = background[round(row*bh/3):round((row+1)*bh/3), round(col*bw/3):round((col+1)*bw/3)]
            finite = block[np.isfinite(block)]
            cells.append({"row":row,"col":col,"n":len(group),
                          "fwhm_px":float(np.median([d.fwhm for d in group])) if group else None,
                          "elongation":float(np.median([d.elong for d in group])) if group else None,
                          "background":float(np.median(finite)) if finite.size else None})
            for d in sorted(group,key=lambda d:d.flux,reverse=True)[:16]:
                samples.append({"x":float(d.x),"y":float(d.y),"fwhm_px":float(d.fwhm),
                                "elongation":float(d.elong),"pa_deg":float(d.pa),"saturated":bool(d.saturated)})
    if usable:
        values = [d.fwhm for d in usable]
        low,high = min(values),max(values)
        if low == high:
            low,high = max(0,low-.5),high+.5
        counts,edges = np.histogram(values,bins=12,range=(low,high))
        histogram = {"counts":counts.tolist(),"edges":edges.tolist()}
    else:
        histogram = {"counts":[],"edges":[]}
    return {"version":1,"width":width,"height":height,"measured_stars":len(usable),
            "samples":samples,"cells":cells,"histogram":histogram,"detection_scale":detection_scale,
            "note":"星点大小由二阶矩估计。坐标与 FWHM 已换算到原图像素；背景为当前文件归一化后的数值，不表示物理天空亮度。"}


def comparison(items):
    notes = []
    rigs = [(i.get("context") or {}).get("equipment") for i in items]
    fields = ("focal","sensor","pixel","aperture")
    same_device = bool(all(rigs) and all(r.get(k) is not None for r in rigs for k in fields)
                       and all(rigs[0].get(k) == rigs[1].get(k) for k in fields))
    if not same_device:
        notes.append("设备参数不同或缺失，无法确认使用了同一设备。")
    scales = [(i.get("wcs") or {}).get("scale_arcsec") for i in items]
    same_scale = bool(all(s is not None and math.isfinite(s) and s > 0 for s in scales)
                      and abs(scales[0]/scales[1]-1) <= 0.05)
    if not same_scale:
        notes.append("像素采样比例不同或未知，FWHM 像素值不宜直接比较。")
    dimensions = [(i.get("evidence") or {}).get("width") for i in items], [(i.get("evidence") or {}).get("height") for i in items]
    same_shape = bool(all(dimensions[0]) and all(dimensions[1]) and dimensions[0][0] == dimensions[0][1]
                      and dimensions[1][0] == dimensions[1][1])
    if not same_shape:
        notes.append("图像尺寸不同或证据缺失，裁切与缩放会影响统计。")
    det_scales = [(i.get("evidence") or {}).get("detection_scale") for i in items]
    if det_scales[0] != det_scales[1] or None in det_scales:
        notes.append("检测分辨率不同或未知，星点测量存在方法差异。")
    centres = [(i.get("wcs") or {}).get("center") for i in items]
    if all(centres):
        from .astro import angsep
        if angsep(centres[0]["ra"],centres[0]["dec"],centres[1]["ra"],centres[1]["dec"]) > 0.2:
            notes.append("照片中心天区不同，星场密度和目标结构会影响统计。")
    else:
        notes.append("缺少完整天球定位，无法确认两张照片覆盖同一天区。")
    for i in items:
        if (i.get("stats") or {}).get("n_stars",0) < 20:
            notes.append("至少一张照片的可用星点少于 20，测量与解算结果需要复核。")
            break
    exifs = [(i.get("stats") or {}).get("exif") or {} for i in items]
    for key,label in (("EXPTIME","曝光时间"),("FILTER","滤镜"),("GAIN","增益")):
        values = [e.get(key) for e in exifs]
        if values[0] != values[1]:
            notes.append(label+"不同或未完整记录，需结合拍摄条件解读。")
    comparable = same_device and same_scale and same_shape and det_scales[0] == det_scales[1] and None not in det_scales
    return {"same_device":same_device,"same_sampling":same_scale,"comparable":comparable,
            "notes":notes or ["记录设备、像素采样和检测分辨率一致；仍需结合目标、曝光和处理过程判断。"]}
