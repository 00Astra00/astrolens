"""Account-owned observing profiles and saved target plans."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from datetime import date
from typing import Dict, Optional

from . import db, nightplan, framing


def number(data: Dict, key: str, low: float, high: float, default=None) -> float:
    try:
        value = float(data.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"{key} 请填写数字")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{key} 须在 {low:g} 到 {high:g} 之间")
    return value


def text(value, limit: int) -> str:
    value = str(value or "").strip()
    if len(value) > limit:
        raise ValueError(f"内容不能超过 {limit} 个字符")
    return value


def profile_data(kind: str, data: Dict) -> Dict:
    if not isinstance(data, dict):
        raise ValueError("档案格式无效")
    name = text(data.get("name") or data.get("label"), 100)
    if not name:
        raise ValueError("请填写档案名称")
    if kind == "site":
        bortle = number(data, "bortle", 1, 9, 6)
        if not bortle.is_integer():
            raise ValueError("波特尔等级须为整数")
        return {"name": name, "lat": number(data, "lat", -90, 90),
                "lon": number(data, "lon", -180, 180),
                "bortle": int(bortle)}
    if kind != "equipment":
        raise ValueError("未知档案类型")
    count = number(data, "count", 1, 100000, 20)
    if not count.is_integer():
        raise ValueError("帧数须为整数")
    filters = data.get("filters", ["L"])
    if not isinstance(filters, list) or not 1 <= len(filters) <= 12 or any(
            not isinstance(f, str) or not f.strip() or len(f) > 12 for f in filters):
        raise ValueError("请填写 1–12 个滤镜名称")
    return {"name": name, "label": name, "focal": number(data, "focal", 1, 50000),
            "sensor": [number(data, "sensor_w", 0.1, 200), number(data, "sensor_h", 0.1, 200)],
            "pixel": number(data, "pixel", 0.1, 100), "aperture": number(data, "aperture", 1, 5000, 50),
            "exposure": number(data, "exposure", 0.01, 86400, 30),
            "count": int(count), "filters": [f.strip() for f in filters], "note": "我的设备"}


def profile(user_id: int, profile_id: int, kind: str) -> Dict:
    row = db.one("SELECT * FROM profiles WHERE id = ? AND user_id = ? AND kind = ?",
                 (profile_id, user_id, kind))
    if not row:
        raise LookupError("找不到该档案")
    data = {**json.loads(row["data_json"]), "id": row["id"]}
    return nightplan.equipment_fov(data) if kind == "equipment" else data


def save_profile(user_id: int, kind: str, data: Dict, profile_id: Optional[int] = None) -> Dict:
    clean = profile_data(kind, data)
    if profile_id is None:
        profile_id = db.ex("INSERT INTO profiles(user_id, kind, name, data_json, updated_at) VALUES(?,?,?,?,?)",
                           (user_id, kind, clean["name"], json.dumps(clean, ensure_ascii=False), time.time()))
    else:
        profile(user_id, profile_id, kind)
        db.ex("UPDATE profiles SET name = ?, data_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
              (clean["name"], json.dumps(clean, ensure_ascii=False), time.time(), profile_id, user_id))
    return profile(user_id, profile_id, kind)


def equipment(user_id: int, equipment_id) -> Optional[Dict]:
    if equipment_id in (None, ""):
        return None
    for item in nightplan.all_equipment():
        if item["id"] == str(equipment_id):
            return item
    try:
        return profile(user_id, int(equipment_id), "equipment")
    except (TypeError, ValueError):
        raise LookupError("找不到该设备")


def selection(user_id: int) -> Dict:
    row = db.one("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,))
    return {"site_id": row["site_id"], "equipment_id": row["equipment_id"]} if row else {
        "site_id": None, "equipment_id": None}


def select(user_id: int, payload: Dict) -> Dict:
    chosen = {**selection(user_id), **{k: v for k, v in payload.items() if k in ("site_id", "equipment_id")}}
    if chosen["site_id"] is not None:
        chosen["site_id"] = int(chosen["site_id"])
        profile(user_id, chosen["site_id"], "site")
    equipment(user_id, chosen["equipment_id"])
    db.ex("INSERT OR REPLACE INTO user_preferences(user_id, site_id, equipment_id) VALUES(?,?,?)",
          (user_id, chosen["site_id"], chosen["equipment_id"]))
    return chosen


def load(user_id: int) -> Dict:
    ids = db.q("SELECT id, kind FROM profiles WHERE user_id = ? ORDER BY updated_at DESC, id DESC", (user_id,))
    return {"sites": [profile(user_id, r["id"], "site") for r in ids if r["kind"] == "site"],
            "equipment": [profile(user_id, r["id"], "equipment") for r in ids if r["kind"] == "equipment"],
            "selection": selection(user_id)}


def plan(user_id: int, plan_id: int) -> Dict:
    row = db.one("SELECT * FROM target_plans WHERE id = ? AND user_id = ?", (plan_id, user_id))
    if not row:
        raise LookupError("找不到该计划")
    data = dict(row)
    data["context"] = json.loads(data.pop("context_json"))
    if data["context"].get("framing"):
        data["context"]["mosaic_minutes"] = round(data["context"].get("minutes_per_target",0)*
            len(data["context"]["framing"]["panels"]),2)
    return data


def capture_context(user_id: int, payload: Dict, require_panel: bool = True) -> Dict:
    if not isinstance(payload, dict):
        raise ValueError("拍摄信息格式无效")
    if payload.get("plan_id"):
        saved = plan(user_id, int(payload["plan_id"]))
        context = {**saved["context"], "plan_id": saved["id"]}
        frame = context.get("framing")
        if frame and require_panel:
            panel_index = payload.get("panel_index",1 if len(frame["panels"]) == 1 else None)
            if isinstance(panel_index,bool) or not isinstance(panel_index,int) or not 1 <= panel_index <= len(frame["panels"]):
                raise ValueError("请选择本次拍摄的马赛克面板")
            context["panel"] = frame["panels"][panel_index-1]
        return context
    chosen = {**selection(user_id), **payload}
    site = profile(user_id, int(chosen["site_id"]), "site") if chosen.get("site_id") else None
    if payload.get("site") is not None:
        site = profile_data("site", payload["site"])
    rig = equipment(user_id, chosen.get("equipment_id"))
    exp = payload.get("exposure") or {}
    if not isinstance(exp, dict):
        raise ValueError("曝光参数格式无效")
    count = number(exp, "count", 1, 100000, (rig or {}).get("count", 20))
    if not count.is_integer():
        raise ValueError("帧数须为整数")
    filters = exp.get("filters", (rig or {}).get("filters", ["L"]))
    if not isinstance(filters, list) or not 1 <= len(filters) <= 12 or any(
            not isinstance(f, str) or not f.strip() or len(f) > 12 for f in filters):
        raise ValueError("滤镜名称无效")
    exp = {"count": int(count), "time": number(exp, "time", 0.01, 86400, (rig or {}).get("exposure", 30)),
           "wait": number(exp, "wait", 0, 60, 0), "filters": filters,
           "slew_seconds": number(exp, "slew_seconds", 0, 3600, 60)}
    budget = nightplan.budget({"exposure": exp, "filters": filters, "time_windows": {"night": 1}}, exp["slew_seconds"])
    return {"site": site, "equipment": rig, "exposure": exp,
            "minutes_per_target": budget["minutes_per_target"],
            "integration_minutes": budget["integration_minutes"]}


def plan_date(value) -> str:
    value = text(value, 10)
    if value:
        return date.fromisoformat(value).isoformat()
    return value


def save_plan(user_id: int, payload: Dict, target: Optional[Dict] = None, plan_id: Optional[int] = None) -> Dict:
    existing = plan(user_id, plan_id) if plan_id is not None else None
    planned_for = plan_date(payload.get("planned_for", existing["planned_for"] if existing else ""))
    status = payload.get("status", existing["status"] if existing else "todo")
    if status not in ("todo", "active", "done"):
        raise ValueError("计划状态无效")
    notes = text(payload.get("notes", existing["notes"] if existing else ""), 4000)
    if existing:
        context = existing["context"]
        if "framing" in payload:
            context = {**context,"framing":framing.build(payload["framing"],context.get("equipment"))}
        try:
            db.ex("UPDATE target_plans SET planned_for = ?, status = ?, notes = ?, context_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                  (planned_for, status, notes, json.dumps(context,ensure_ascii=False),time.time(), plan_id, user_id))
        except sqlite3.IntegrityError:
            raise ValueError("该目标在这一天已有计划")
        return plan(user_id, plan_id)
    if not target:
        raise ValueError("请选择星表中的目标")
    duplicate = db.one("SELECT id FROM target_plans WHERE user_id = ? AND target_name = ? AND planned_for = ?",
                       (user_id, target["name"], planned_for))
    if duplicate:
        return {**plan(user_id, duplicate["id"]), "created": False}
    context = capture_context(user_id, payload.get("context") or {}, require_panel=False)
    context.pop("plan_id", None)
    context.pop("panel", None)
    if "framing" in payload:
        context["framing"] = framing.build(payload["framing"],context.get("equipment"))
    now = time.time()
    try:
        plan_id = db.ex("""INSERT INTO target_plans(user_id, target_name, target_label, ra, dec, size_deg,
                       planned_for, status, notes, context_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (user_id, target["name"], target.get("zh") or target["label"], target["ra"], target["dec"],
                        target.get("majax") or 0, planned_for, status, notes, json.dumps(context, ensure_ascii=False), now, now))
    except sqlite3.IntegrityError:
        duplicate = db.one("SELECT id FROM target_plans WHERE user_id = ? AND target_name = ? AND planned_for = ?",
                           (user_id, target["name"], planned_for))
        if not duplicate:
            raise
        return {**plan(user_id, duplicate["id"]), "created": False}
    return {**plan(user_id, plan_id), "created": True}


def plans(user_id: int, status: str = "") -> list:
    if status and status not in ("todo", "active", "done"):
        raise ValueError("计划状态无效")
    rows = db.q("SELECT id FROM target_plans WHERE user_id = ?" + (" AND status = ?" if status else "") +
                " ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'todo' THEN 1 ELSE 2 END, planned_for, id DESC",
                (user_id, status) if status else (user_id,))
    return [plan(user_id, r["id"]) for r in rows]
