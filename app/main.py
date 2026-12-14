"""AstroLens web application (FastAPI)."""
from __future__ import annotations

import json
import csv
import io
import os
import secrets
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional
from datetime import datetime, date, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse, Response)
from fastapi.staticfiles import StaticFiles

from . import auth, db
from .catalog import catalog
from .config import (APP_DIR, DB_PATH, OUTPUT_DIR, UPLOAD_DIR, settings)
from .pipeline import process_image, sha256_of
from .planner import messier_progress, plan_tonight, moon_ra_dec_phase
from . import events as events_mod
from . import geo as geo_mod
from . import nightplan as nightplan_mod
from . import satellites as sat_mod
from . import skychart as chart_mod
from . import solarsystem as solar_mod
from . import starwhisper as starwhisper_mod
from . import weather as weather_mod
from . import workspace as workspace_mod
from . import framing as framing_mod
from . import surveys as surveys_mod
from . import evidence as evidence_mod

STATIC_DIR = os.path.join(APP_DIR, "static")
app = FastAPI(title="星镜 AstroLens", docs_url=None, redoc_url=None)

JOBS_LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="astrolens")

ALLOWED_EXT = {".fits", ".fit", ".fts", ".jpg", ".jpeg", ".png", ".tif", ".tiff",
               ".webp", ".bmp"}


# ------------------------------------------------------------------ helpers
def _user_or_none(request: Request):
    return auth.current_user(request.cookies.get(auth.COOKIE))


def _need_user(request: Request):
    u = _user_or_none(request)
    if not u:
        raise HTTPException(401, "请先登录")
    return u


def _need_admin(request: Request):
    u = _need_user(request)
    if not u["is_admin"]:
        raise HTTPException(403, "需要管理员权限")
    return u


def _job(image_id: int, **kw) -> int:
    with JOBS_LOCK:
        if not db.image_row(image_id):
            raise HTTPException(404, "找不到该照片")
        job = db.create_job(image_id, kw)
        job_id = job["id"]
        if not job["created"]:
            return job_id
    def run():
        try:
            db.update_job(job_id, state="running", started=time.time())
            process_image(image_id, job_id=job_id,
                          progress=lambda stage: db.update_job(job_id, stage=stage),
                          log=lambda *a: print(*a, flush=True), **kw)
            db.update_job(job_id, state="done", stage=6, finished=time.time())
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            db.update_job(job_id, state="error", error=str(e), finished=time.time())
    try:
        POOL.submit(run)
    except RuntimeError:
        db.update_job(job_id, state="error", error="处理服务正在关闭，请稍后重试。", finished=time.time())
        raise HTTPException(503, "处理服务正在关闭，请稍后重试。")
    return job_id


def _result_json(image_id: int) -> Dict:
    r = db.result_row(image_id)
    if not r:
        return {"ready": False}
    def j(x, default):
        try:
            return json.loads(x) if x else default
        except Exception:  # noqa: BLE001
            return default
    return {
        "ready": True,
        "ok": bool(r["ok"]),
        "method": r["method"],
        "message": r["message"],
        "wcs": j(r["wcs_json"], None),
        "fov": j(r["fov_json"], None),
        "rms_arcsec": r["rms_arcsec"],
        "n_matched": r["n_matched"],
        "stats": j(r["stats_json"], {}),
        "report": j(r["report_json"], {}),
        "objects": j(r["objects_json"], []),
        "explanation": j(r["explain_json"], None),
        "annotated": r["annotated"],
        "thumbnail": r["thumbnail"],
        "elapsed_s": r["elapsed_s"],
        "job_id": r["job_id"],
    }


# -------------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    p = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(p):
        return HTMLResponse("<h1>星镜 AstroLens</h1><p>static/index.html 缺失</p>")
    with open(p, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/favicon.ico")
def favicon():
    p = os.path.join(STATIC_DIR, "favicon.ico")
    if os.path.exists(p):
        return FileResponse(p)
    return Response(status_code=204)


if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# --------------------------------------------------------------------- auth
@app.get("/api/state")
def api_state(request: Request):
    u = _user_or_none(request)
    return {
        "site_name": settings["site_name"],
        "logged_in": bool(u),
        "user": ({"id": u["id"], "username": u["username"],
                  "display_name": u["display_name"], "is_admin": bool(u["is_admin"])}
                 if u else None),
        "users": db.user_count(),
        "max_users": settings["max_users"],
        "needs_setup": db.user_count() == 0,
        "open_registration": bool(settings["allow_open_registration"]),
        "catalog_ready": os.path.exists(os.path.join(
            os.path.dirname(DB_PATH), "catalogs", "stars.npz")),
        "llm_enabled": bool(settings["llm_enabled"]),
        "astrometry_configured": bool(settings["astrometry_api_key"]),
        "site_lat": settings["site_lat"],
        "site_lon": settings["site_lon"],
        "site_name_obs": settings["site_name_obs"],
        "site_bortle": settings["site_bortle"],
    }


@app.post("/api/setup")
async def api_setup(payload: Dict):
    if db.user_count() > 0:
        raise HTTPException(400, "站点已初始化")
    uid = auth.register(payload.get("username", ""), payload.get("password", ""),
                        display_name=payload.get("display_name", ""),
                        invite=settings["invite_code"])
    token = auth.login(payload["username"], payload["password"])
    resp = JSONResponse({"ok": True, "user_id": uid})
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax",
                    max_age=30 * 86400)
    return resp


@app.post("/api/register")
async def api_register(payload: Dict, request: Request):
    auth.register(payload.get("username", ""), payload.get("password", ""),
                  display_name=payload.get("display_name", ""),
                  invite=payload.get("invite", ""))
    token = auth.login(payload["username"], payload["password"],
                       ua=request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax",
                    max_age=30 * 86400)
    return resp


@app.post("/api/login")
async def api_login(payload: Dict, request: Request):
    token = auth.login(payload.get("username", ""), payload.get("password", ""),
                       ua=request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax",
                    max_age=30 * 86400)
    return resp


@app.post("/api/logout")
async def api_logout(request: Request):
    t = request.cookies.get(auth.COOKIE)
    if t:
        db.drop_session(t)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.post("/api/password")
async def api_password(payload: Dict, request: Request):
    u = _need_user(request)
    auth.change_password(int(u["id"]), payload.get("old", ""), payload.get("new", ""))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


# ------------------------------------------------------------------- upload
@app.post("/api/upload")
async def api_upload(request: Request,
                     file: UploadFile = File(...),
                     target: str = Form(""),
                     ra: str = Form(""),
                     dec: str = Form(""),
                     fov: str = Form(""),
                     fov_mode: str = Form("auto"),
                     context: str = Form("{}"),
                     autostart: str = Form("1")):
    u = _need_user(request)
    try:
        capture = json.loads(context)
    except (ValueError, TypeError):
        raise HTTPException(422, "拍摄信息格式不正确")
    if not isinstance(capture, dict):
        raise HTTPException(422, "拍摄信息格式不正确")
    capture = _workspace_call(workspace_mod.capture_context, int(u["id"]), capture)
    name = os.path.basename(file.filename or "upload")
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"不支持的文件类型 {ext}；支持 FITS / JPEG / PNG / TIFF")
    limit = int(settings["max_upload_mb"]) * 1024 * 1024
    data = await file.read()
    if len(data) > limit:
        raise HTTPException(413, f"文件超过 {settings['max_upload_mb']} MB 上限")

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    stored = f"{int(time.time())}_{secrets.token_hex(6)}{ext}"
    path = os.path.join(UPLOAD_DIR, stored)
    with open(path, "wb") as f:
        f.write(data)

    # basic metadata
    width = height = 0
    fmt = ext.lstrip(".")
    exif: Dict = {}
    header: Dict = {}
    try:
        from .detect import load_image
        info = load_image(path)
        width, height = info.width, info.height
        fmt = info.source_format
        exif = info.exif
        header = {k: v for k, v in info.header.items() if k != "COMMENT"}
    except Exception as e:  # noqa: BLE001
        print("metadata probe failed:", e, flush=True)

    sha = sha256_of(path)
    image_id = db.add_image(int(u["id"]), path, name, width, height, len(data),
                            fmt, sha, exif, header)
    db.ex("UPDATE images SET context_json = ? WHERE id = ?",
          (json.dumps(capture, ensure_ascii=False), image_id))

    hint: Dict = {"target": target.strip()}
    try:
        if ra.strip():
            hint["ra"] = float(ra)
        if dec.strip():
            hint["dec"] = float(dec)
    except ValueError:
        pass
    if fov_mode != "auto":
        try:
            f = float(fov)
            hint["fov"] = f if fov_mode == "width" else f
        except ValueError:
            pass
    if capture.get("panel"):
        hint.update(ra=capture["panel"]["ra"],dec=capture["panel"]["dec"],
                    fov=capture["framing"]["width_deg"])

    job_id = None
    if autostart in ("1", "true", "yes"):
        job_id = _job(image_id, hint=hint, prefer_local=True)
    return {"ok": True, "image_id": image_id, "width": width, "height": height,
            "job_id": job_id,
            "format": fmt, "bytes": len(data), "basename": name,
            "thumbnail": f"/media/thumb/{image_id}" if os.path.exists(
                os.path.join(OUTPUT_DIR, f"thumb_{image_id}.jpg")) else None}


@app.post("/api/process/{image_id}")
async def api_process(image_id: int, request: Request, payload: Optional[Dict] = None):
    u = _need_user(request)
    row = db.image_row(image_id, int(u["id"]))
    if not row:
        raise HTTPException(404, "找不到该照片")
    payload = payload or {}
    previous = db.latest_job(image_id)
    options = json.loads(previous["options_json"]) if previous else {}
    previous_hint = options.get("hint") or {}
    hint = {
        "target": (payload.get("target", previous_hint.get("target")) or "").strip(),
        "ra": payload.get("ra", previous_hint.get("ra")),
        "dec": payload.get("dec", previous_hint.get("dec")),
        "fov": payload.get("fov", previous_hint.get("fov")),
    }
    hint = {k: v for k, v in hint.items() if v not in (None, "")}
    job_id = _job(image_id, hint=hint,
                  prefer_local=bool(payload.get("prefer_local", options.get("prefer_local", True))),
                  want_llm=payload.get("llm", options.get("want_llm")))
    return {"ok": True, "image_id": image_id, "job_id": job_id, "queued": True}


@app.get("/api/jobs")
def api_jobs(request: Request):
    u = _need_user(request)
    return {"items": [dict(r) for r in db.active_jobs(int(u["id"]))]}


@app.get("/api/job/{image_id}")
def api_job(image_id: int, request: Request, job_id: Optional[int] = None):
    u = _need_user(request)
    if not db.image_row(image_id, int(u["id"])):
        raise HTTPException(404, "找不到该照片")
    job = (db.one("SELECT * FROM jobs WHERE id = ? AND image_id = ?", (job_id, image_id))
           if job_id is not None else db.latest_job(image_id))
    if job_id is not None and not job:
        raise HTTPException(404, "找不到该处理任务")
    st = dict(job) if job else {"state": "idle", "stage": 0}
    r = db.result_row(image_id)
    if r and not job:
        st["state"] = "done"
        st["stage"] = 6
    st["has_result"] = bool(r and (not job or (
        r["job_id"] == job["id"] and st["state"] == "done")))
    return st


@app.get("/api/result/{image_id}")
def api_result(image_id: int, request: Request, job_id: Optional[int] = None):
    u = _need_user(request)
    if not db.image_row(image_id, int(u["id"])):
        raise HTTPException(404, "找不到该照片")
    job = (db.one("SELECT * FROM jobs WHERE id = ? AND image_id = ?", (job_id, image_id))
           if job_id is not None else db.latest_job(image_id))
    if job_id is not None and not job:
        raise HTTPException(404, "找不到该处理任务")
    d = _result_json(image_id)
    image = db.image_row(image_id, int(u["id"]))
    d["image"] = {"basename": image["basename"], "notes": image["notes"],
                  "context": json.loads(image["context_json"])}
    if job and (job["state"] in ("queued", "running") or (
            job_id is not None and (job["state"] != "done" or d.get("job_id") != job_id))):
        return {"ready": False, "job_id": job["id"], "state": job["state"]}
    d["previous_result"] = bool(job and job["state"] == "error" and d.get("ready"))
    if d.get("ready"):
        version = f"?job_id={d['job_id']}" if d.get("job_id") else ""
        d["annotated_url"] = f"/media/annotated/{image_id}{version}" if d.get("annotated") else None
        d["thumb_url"] = f"/media/thumb/{image_id}{version}" if d.get("thumbnail") else None
        d["original_url"] = f"/media/original/{image_id}"
    return d


@app.get("/api/gallery")
def api_gallery(request: Request, q: str = "", status: str = "", instrument: str = "",
                date_from: str = "", date_to: str = "", page: int = 1, page_size: int = 24):
    u = _need_user(request)
    if status not in ("", "solved", "unsolved", "processing", "error"):
        raise HTTPException(422, "作品状态无效")
    date_from = _workspace_call(workspace_mod.plan_date, date_from)
    date_to = _workspace_call(workspace_mod.plan_date, date_to)
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "开始日期不能晚于结束日期")
    page, page_size = max(1, page), max(1, min(100, page_size))
    filters = dict(search=q[:200], status=status, instrument=instrument[:100], date_from=date_from, date_to=date_to)

    def j(x, default):
        try:
            return json.loads(x) if x else default
        except Exception:  # noqa: BLE001
            return default

    out = []
    jobs = {r["image_id"]: dict(r) for r in db.q(
        """SELECT j.* FROM jobs j JOIN images i ON i.id = j.image_id
           WHERE i.user_id = ? AND j.id = (SELECT MAX(j2.id) FROM jobs j2 WHERE j2.image_id = j.image_id)""",
        (int(u["id"]),))}
    for r in db.gallery(int(u["id"]), page_size, (page - 1) * page_size, **filters):
        # everything below comes from the single JOINed row: no per-image query
        objs = j(r["objects_json"], [])
        reps = j(r["report_json"], {}) or {}
        stats = j(r["stats_json"], {}) or {}
        exif = stats.get("exif") or {}
        dsos = [o for o in objs if o.get("kind") == "dso"][:3]
        shot = exif.get("DATE-OBS") or exif.get("DATE_OBS") or exif.get("date-obs")
        version = f"?job_id={r['result_job_id']}" if r["result_job_id"] else ""
        out.append({
            "id": int(r["id"]), "basename": r["basename"], "width": r["width"],
            "job": jobs.get(r["id"]),
            "height": r["height"], "format": r["fmt"],
            "uploaded_at": r["uploaded_at"],
            "notes": r["notes"], "context": j(r["context_json"], {}),
            "shot_at": shot if isinstance(shot, str) else None,
            "exposure": exif.get("EXPTIME"),
            "instrument": exif.get("INSTRUME") or exif.get("TELESCOP"),
            "ok": bool(r["ok"]) if r["ok"] is not None else None,
            "method": r["method"], "rms": r["rms_arcsec"], "matched": r["n_matched"],
            "score": reps.get("score"), "grade": reps.get("grade"),
            "thumb": f"/media/thumb/{r['id']}{version}" if r["thumbnail"] else None,
            "annotated": f"/media/annotated/{r['id']}{version}" if r["annotated"] else None,
            "targets": [{"label": o.get("label"), "zh": o.get("name_zh"),
                         "type": o.get("type_zh")} for o in dsos],
        })
    return {"images": out, "page": page, "page_size": page_size,
            "total": db.gallery(int(u["id"]), count_only=True, **filters)}


@app.put("/api/image/{image_id}/notes")
def api_image_notes(image_id: int, request: Request, payload: Dict):
    u = _need_user(request)
    if not db.image_row(image_id, int(u["id"])):
        raise HTTPException(404, "找不到该照片")
    notes = _workspace_call(workspace_mod.text, payload.get("notes"), 4000)
    db.ex("UPDATE images SET notes = ? WHERE id = ? AND user_id = ?", (notes, image_id, int(u["id"])))
    return {"ok": True}


@app.delete("/api/image/{image_id}")
def api_delete_image(image_id: int, request: Request):
    u = _need_user(request)
    row = db.image_row(image_id, int(u["id"]))
    if not row:
        raise HTTPException(404, "找不到该照片")
    with JOBS_LOCK:
        job = db.latest_job(image_id)
        if job and job["state"] in ("queued", "running"):
            raise HTTPException(409, "照片正在处理中，请等任务结束后再删除。")
        artifacts = [row["original"],
                     os.path.join(OUTPUT_DIR, f"annotated_{image_id}.jpg"),
                     os.path.join(OUTPUT_DIR, f"thumb_{image_id}.jpg")]
        for task in db.q("SELECT id FROM jobs WHERE image_id = ?", (image_id,)):
            for kind in ("annotated", "thumb"):
                artifacts.append(os.path.join(OUTPUT_DIR, f"{kind}_{image_id}_{task['id']}.jpg"))
        db.delete_image(image_id, int(u["id"]))
    for p in artifacts:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True}


# ------------------------------------------------------------------- media
@app.get("/media/{kind}/{image_id}")
def media(kind: str, image_id: int, request: Request, job_id: Optional[int] = None):
    u = _user_or_none(request)
    row = db.image_row(image_id)
    if not row:
        raise HTTPException(404, "not found")
    if not u or (int(u["id"]) != int(row["user_id"]) and not u["is_admin"]):
        raise HTTPException(403, "无权访问")
    if kind == "original":
        return FileResponse(row["original"])
    result = db.result_row(image_id)
    if job_id is not None and (not result or result["job_id"] != job_id):
        raise HTTPException(404, "结果已更新，请刷新页面。")
    if kind == "annotated":
        p = os.path.join(OUTPUT_DIR, result["annotated"] if result and result["annotated"]
                         else f"annotated_{image_id}.jpg")
    elif kind == "thumb":
        p = os.path.join(OUTPUT_DIR, result["thumbnail"] if result and result["thumbnail"]
                         else f"thumb_{image_id}.jpg")
        if not os.path.exists(p):
            from .annotate import render_thumbnail
            try:
                render_thumbnail(row["original"], p)
            except Exception:  # noqa: BLE001
                raise HTTPException(404, "缩略图不可用")
    else:
        raise HTTPException(404, "unknown media kind")
    if not os.path.exists(p):
        raise HTTPException(404, "文件不存在")
    return FileResponse(p)


# -------------------------------------------------------------- observing
@app.get("/api/plan")
def api_plan(request: Request, lat: Optional[float] = None, lon: Optional[float] = None,
             bortle: Optional[int] = None, equipment_id: str = "", with_weather: bool = False,
             plan_id: Optional[int] = None):
    u = _need_user(request)
    chosen = workspace_mod.selection(int(u["id"]))
    site = workspace_mod.profile(int(u["id"]), chosen["site_id"], "site") if chosen["site_id"] else {}
    snapshot = _workspace_call(workspace_mod.plan, int(u["id"]), plan_id)["context"] if plan_id else None
    if snapshot:
        site = snapshot.get("site") or {}
    lat = float(lat if lat is not None else site.get("lat", settings["site_lat"]))
    lon = float(lon if lon is not None else site.get("lon", settings["site_lon"]))
    bortle = int(bortle if bortle is not None else site.get("bortle", settings["site_bortle"]))
    for key, value, low, high in (("lat",lat,-90,90),("lon",lon,-180,180),("bortle",bortle,1,9)):
        _workspace_call(workspace_mod.number, {key:value}, key, low, high)
    catalog.load()
    shot = db.captured_object_names(int(u["id"]))
    rig = snapshot.get("equipment") if snapshot else _workspace_call(
        workspace_mod.equipment, int(u["id"]), equipment_id or chosen["equipment_id"])
    weather = weather_mod.forecast(lat, lon, 48) if with_weather else None
    saved = workspace_mod.plans(int(u["id"]))
    plan = plan_tonight(catalog, lat, lon, bortle=bortle, shot_names=shot,
                        fov_deg=rig["fov_w_deg"] if rig else None,
                        forecast=weather, extra_names=[p["target_name"] for p in saved if p["status"] != "done"])
    plan["weather"] = weather
    plan["equipment"] = rig
    return plan


def _workspace_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e))


@app.get("/api/workspace")
def api_workspace(request: Request):
    return workspace_mod.load(int(_need_user(request)["id"]))


@app.post("/api/workspace/selection")
def api_workspace_select(request: Request, payload: Dict):
    return _workspace_call(workspace_mod.select, int(_need_user(request)["id"]), payload)


@app.post("/api/profiles/{kind}")
def api_profile_add(kind: str, request: Request, payload: Dict):
    return _workspace_call(workspace_mod.save_profile, int(_need_user(request)["id"]), kind, payload)


@app.put("/api/profiles/{kind}/{profile_id}")
def api_profile_update(kind: str, profile_id: int, request: Request, payload: Dict):
    return _workspace_call(workspace_mod.save_profile, int(_need_user(request)["id"]), kind, payload, profile_id)


@app.get("/api/plans")
def api_saved_plans(request: Request, status: str = ""):
    return {"items": _workspace_call(workspace_mod.plans, int(_need_user(request)["id"]), status)}


@app.post("/api/plans")
def api_plan_save(request: Request, payload: Dict):
    u = _need_user(request)
    catalog.load()
    target = catalog.resolve_object(str(payload.get("target") or ""))
    return _workspace_call(workspace_mod.save_plan, int(u["id"]), payload, target)


@app.put("/api/plans/{plan_id}")
def api_plan_update(plan_id: int, request: Request, payload: Dict):
    return _workspace_call(workspace_mod.save_plan, int(_need_user(request)["id"]), payload, plan_id=plan_id)


@app.get("/api/plans/export")
def api_plan_export(request: Request):
    rows = workspace_mod.plans(int(_need_user(request)["id"]))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["目标", "RA_deg", "Dec_deg", "日期", "状态", "地点", "设备", "单帧秒数", "帧数每滤镜", "滤镜", "预计分钟", "备注"])
    def cell(value):
        value = str(value or "")
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
    for row in rows:
        ctx = row["context"]
        exp = ctx["exposure"]
        writer.writerow([cell(row["target_label"]), row["ra"], row["dec"], row["planned_for"], row["status"],
                         cell((ctx.get("site") or {}).get("name")), cell((ctx.get("equipment") or {}).get("label")),
                         exp["time"], exp["count"], cell("/".join(exp["filters"])), ctx["minutes_per_target"], cell(row["notes"])])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="astrolens-plans.csv"'})


@app.post("/api/framing/preview")
def api_framing(request: Request, payload: Dict):
    uid = int(_need_user(request)["id"])
    context = _workspace_call(workspace_mod.capture_context,uid,payload.get("context") or {},require_panel=False)
    return _workspace_call(framing_mod.build,payload.get("framing"),context.get("equipment"))


@app.get("/api/plans/{plan_id}/panels")
def api_plan_panels(plan_id: int, request: Request):
    saved = _workspace_call(workspace_mod.plan,int(_need_user(request)["id"]),plan_id)
    frame = saved["context"].get("framing")
    if not frame:
        raise HTTPException(422,"该计划尚未保存构图")
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["面板","行","列","RA_J2000_deg","Dec_J2000_deg","相机位置角_deg","视场宽_deg","视场高_deg","重叠比例"])
    for panel in frame["panels"]:
        writer.writerow([panel["index"],panel["row"],panel["col"],panel["ra"],panel["dec"],
                         panel["rotation_deg"],frame["width_deg"],frame["height_deg"],frame["overlap"]])
    return Response("\ufeff"+stream.getvalue(),media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":f'attachment; filename="astrolens-panels-{plan_id}.csv"'})


@app.get("/api/surveys/cutout")
def api_survey(request: Request, survey: str, ra: float, dec: float, fov: float, cache_only: bool = False):
    _need_user(request)
    return _workspace_call(surveys_mod.cutout,survey,ra,dec,fov,cache_only)


@app.get("/api/surveys/image/{key}")
def api_survey_image(key: str, request: Request):
    _need_user(request)
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise HTTPException(404,"找不到底图缓存")
    row = db.one("SELECT key FROM survey_cache WHERE key = ?",(key,))
    path = os.path.join(surveys_mod.CACHE_DIR,key+".jpg")
    if not row or not os.path.isfile(path):
        raise HTTPException(404,"找不到底图缓存")
    return FileResponse(path,media_type="image/jpeg",headers={"Cache-Control":"private, max-age=86400"})


@app.get("/api/compare")
def api_compare(request: Request, left: int, right: int):
    uid = int(_need_user(request)["id"])
    if left == right:
        raise HTTPException(422,"请选择两张不同的照片")
    images = [db.image_row(iid,uid) for iid in (left,right)]
    if not all(images):
        raise HTTPException(404,"找不到关联作品")
    items = []
    for row in images:
        job = db.latest_job(row["id"])
        if job and job["state"] in ("queued","running"):
            raise HTTPException(409,"照片正在处理，请结束后再比较")
        result = _result_json(row["id"])
        if not result.get("ready"):
            raise HTTPException(422,"请先完成两张照片的解码与诊断")
        version = f"?job_id={result['job_id']}" if result.get("job_id") else ""
        items.append({"image_id":row["id"],"basename":row["basename"],"context":json.loads(row["context_json"]),
                      "stats":{k:v for k,v in result["stats"].items() if k != "evidence"},
                      "report":result["report"],"wcs":result["wcs"],
                      "evidence":result["stats"].get("evidence"),
                      "previous_result":bool(job and job["state"] == "error"),
                      "thumb_url":f"/media/thumb/{row['id']}{version}"})
    return {"items":items,"comparison":evidence_mod.comparison(items)}


@app.get("/api/messier")
def api_messier(request: Request):
    u = _need_user(request)
    catalog.load()
    shot = db.captured_object_names(int(u["id"]))
    return messier_progress(catalog, shot)


@app.get("/api/objects")
def api_objects(request: Request, q: str = "", limit: int = 20):
    _need_user(request)
    catalog.load()
    q = (q or "").strip()
    if not q:
        return {"items": []}
    items = []
    o = catalog.resolve_object(q)
    if o:
        items.append({"name": o["name"], "label": o["label"], "zh": o.get("zh") or "",
                      "type": o.get("type_zh"), "ra": o["ra"], "dec": o["dec"],
                      "mag": o.get("mag_v"), "size": o.get("majax")})
    if len(items) < limit:
        up = q.upper()
        for r in catalog.dso:
            if len(items) >= limit:
                break
            if r["name"] == (o or {}).get("name"):
                continue
            zh = r.get("zh") or ""
            common = (r.get("common") or "").upper()
            if up in r["name"].upper() or up in common or (zh and q in zh):
                items.append({"name": r["name"], "label": r["label"], "zh": zh,
                              "type": r.get("type_zh"), "ra": r["ra"], "dec": r["dec"],
                              "mag": r.get("mag_v"), "size": r.get("majax")})
    return {"items": items}


# ------------------------------------------------------------ observations
def _observation_fields(user_id: int, payload: Dict, existing=None) -> Dict:
    values = dict(existing) if existing else {}
    values.update(payload)
    image_id = values.get("image_id")
    image = db.image_row(image_id, user_id) if image_id is not None else None
    if image_id is not None and not image:
        raise HTTPException(404, "找不到关联作品")
    context = json.loads(image["context_json"]) if image else {}
    plan_id = values.get("plan_id") or context.get("plan_id")
    if plan_id:
        plan_id = _workspace_call(int, plan_id)
        _workspace_call(workspace_mod.plan, user_id, plan_id)
    if context.get("plan_id") and plan_id != context["plan_id"]:
        raise HTTPException(422, "关联计划与作品的拍摄计划不一致")
    observed_at = values.get("observed_at") or datetime.now().astimezone().date().isoformat()
    observed_at = _workspace_call(workspace_mod.plan_date, observed_at)
    rating = _workspace_call(workspace_mod.number, values, "rating", 0, 5, 0)
    if not rating.is_integer():
        raise HTTPException(422, "评分须为整数")
    clean = {k: _workspace_call(workspace_mod.text, values.get(k), 4000 if k == "notes" else 200)
             for k in ("title", "object_name", "object_label", "location", "instrument", "notes")}
    return {**clean, "image_id": image_id, "plan_id": plan_id, "observed_at": observed_at,
            "rating": int(rating), "is_public": bool(values.get("is_public"))}


@app.get("/api/observations/draft/{image_id}")
def api_obs_draft(image_id: int, request: Request):
    u = _need_user(request)
    image = db.image_row(image_id, int(u["id"]))
    if not image:
        raise HTTPException(404, "找不到该照片")
    context = json.loads(image["context_json"])
    result = _result_json(image_id)
    obj = next((o for o in result.get("objects", []) if o.get("kind") == "dso"), {})
    exif = result.get("stats", {}).get("exif") or {}
    label = obj.get("name_zh") or obj.get("label") or image["basename"]
    shot = str(exif.get("DATE-OBS") or exif.get("DATE_OBS") or "")[:10]
    try:
        date.fromisoformat(shot)
    except ValueError:
        shot = datetime.fromtimestamp(image["uploaded_at"]).astimezone().date().isoformat()
    findings = [f.get("title", "") for f in result.get("report", {}).get("findings", [])
                if f.get("severity") in ("warn", "bad")][:3]
    return {"image_id": image_id, "plan_id": context.get("plan_id"), "title": f"{label} 观测记录",
            "object_name": obj.get("name", ""), "object_label": obj.get("label", ""), "observed_at": shot,
            "location": (context.get("site") or {}).get("name", ""),
            "instrument": (context.get("equipment") or {}).get("label") or exif.get("INSTRUME") or exif.get("TELESCOP") or "",
            "notes": image["notes"] + (("\n" if image["notes"] else "") + "诊断待改进：" + "；".join(findings) if findings else ""),
            "rating": 0}


@app.post("/api/observations")
async def api_add_obs(request: Request, payload: Dict):
    u = _need_user(request)
    clean = _observation_fields(int(u["id"]), payload)
    if payload.get("complete_plan") and not clean["plan_id"]:
        raise HTTPException(422, "这条记录没有关联拍摄计划")
    oid = _workspace_call(db.write_observation, int(u["id"]), clean,
                           complete_plan=bool(payload.get("complete_plan")))
    return {"ok": True, "id": oid}


@app.put("/api/observations/{oid}")
def api_update_obs(oid: int, request: Request, payload: Dict):
    uid = int(_need_user(request)["id"])
    existing = db.one("SELECT * FROM observations WHERE id = ? AND user_id = ?", (oid, uid))
    if not existing:
        raise HTTPException(404, "找不到该记录")
    clean = _observation_fields(uid, payload, existing)
    if payload.get("complete_plan") and not clean["plan_id"]:
        raise HTTPException(422, "这条记录没有关联拍摄计划")
    _workspace_call(db.write_observation, uid, clean, oid=oid, complete_plan=bool(payload.get("complete_plan")))
    return {"ok": True, "id": oid}


@app.get("/api/observations")
def api_list_obs(request: Request):
    u = _need_user(request)
    rows = db.list_observations(int(u["id"]))
    return {"items": [{
        "id": int(r["id"]), "title": r["title"], "object_name": r["object_name"],
        "object_label": r["object_label"], "observed_at": r["observed_at"],
        "location": r["location"], "instrument": r["instrument"],
        "notes": r["notes"], "rating": r["rating"], "image_id": r["image_id"],
        "plan_id": r["plan_id"],
        "thumb": f"/media/thumb/{r['image_id']}" if r["image_id"] and r["thumbnail"] else None,
    } for r in rows]}


@app.delete("/api/observations/{oid}")
def api_del_obs(oid: int, request: Request):
    u = _need_user(request)
    if not db.delete_observation(oid, int(u["id"])):
        raise HTTPException(404, "找不到该记录")
    return {"ok": True}


# ----------------------------------------------------------------- settings
@app.get("/api/settings")
def api_settings_get(request: Request):
    u = _need_user(request)
    is_admin = bool(u["is_admin"])
    d = settings.as_dict(redact=True)
    if is_admin:
        # the invite code has to be shareable, so an admin may see it in full
        d["invite_code"] = settings["invite_code"]
    d.pop("secret_key", None)
    d.pop("secret_key_hint", None)
    d.pop("secret_key_set", None)
    return d


@app.post("/api/settings")
async def api_settings_set(request: Request, payload: Dict):
    """Update settings.

    Secrets are tri-state:
      * key absent from the payload      -> leave the stored value untouched
      * key present with a non-empty value -> replace it
      * key present but empty            -> clear it

    The UI never receives the stored secret, so an empty input box means "do
    not change" on a plain save; clearing is an explicit action (or an explicit
    "" in the payload).
    """
    u = _need_admin(request)
    payload = payload or {}
    allowed = {"site_name", "allow_open_registration", "invite_code", "max_users",
               "astrometry_api_key", "astrometry_api_url", "llm_enabled",
               "llm_base_url", "llm_api_key", "llm_model",
               "site_lat", "site_lon", "site_name_obs", "site_bortle",
               "allow_online_catalog", "max_upload_mb", "host", "port",
               "starwhisper_root"}
    patch = {}
    for k, v in payload.items():
        if k not in allowed or v is None:
            continue
        if k in ("astrometry_api_key", "llm_api_key"):
            v = str(v).strip()
            if not v and not payload.get(k + "_clear"):
                continue          # blank input on a normal save = keep existing
        patch[k] = v
    settings.update(patch)
    d = settings.as_dict()
    d.pop("secret_key", None)
    d.pop("secret_key_set", None)
    d.pop("secret_key_hint", None)
    return {"ok": True, "settings": d}


@app.get("/api/health")
def health():
    return {"ok": True, "time": time.time(), "users": db.user_count()}


# ------------------------------------------------------------- star chart
@app.get("/api/sky/static")
def api_sky_static():
    """Constellation figures, names and the Milky Way outline (cacheable)."""
    d = chart_mod.sky_static.payload()
    return JSONResponse(d, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/sky/chart")
def api_sky_chart(ra: float = 0.0, dec: float = 0.0, fov: float = 60.0,
                  mag: float = 6.5, lat: float = 39.9042, lon: float = 116.4074,
                  t: Optional[float] = None, dso: int = 1, solar: int = 1):
    """Stars, deep-sky objects and solar-system bodies inside the field.

    ``fov`` is the field *width* in degrees; the cone radius is derived from it.
    """
    from datetime import datetime, timezone
    radius = max(0.05, min(90.0, fov * 0.75))
    mag = max(0.0, min(13.0, mag))
    out: Dict = {
        "ra": ra, "dec": dec, "fov": fov, "mag": mag, "radius": radius,
        "stars": chart_mod.chart_stars(ra, dec, radius, mag),
        "constellations": chart_mod.constellation_names_in_view(ra, dec, radius),
        "figures": chart_mod.figures_in_view(ra, dec, radius),
        "dsos": chart_mod.chart_dsos(ra, dec, radius) if dso else [],
    }
    if solar:
        when = (datetime.fromtimestamp(t, tz=timezone.utc) if t
                else datetime.now(timezone.utc))
        try:
            out["solar"] = solar_mod.body_positions(when, lat, lon)
        except Exception as e:  # noqa: BLE001
            out["solar"] = {"bodies": [], "error": str(e)[:120]}
    return out


@app.get("/api/sky/solar")
def api_sky_solar(lat: float = 39.9042, lon: float = 116.4074,
                  t: Optional[float] = None, hours: float = 24.0):
    from datetime import datetime, timedelta, timezone
    when = (datetime.fromtimestamp(t, tz=timezone.utc) if t
            else datetime.now(timezone.utc))
    d = solar_mod.body_positions(when, lat, lon)
    detail = []
    for b in d["bodies"]:
        try:
            ev = solar_mod.body_events(b["ra"], b["dec"], lat, lon, when,
                                       min(hours, 36), 10)
        except Exception:  # noqa: BLE001
            ev = {}
        detail.append({**b, "events": ev})
    return {"when": d["when"], "bodies": detail}


@app.get("/api/sky/search")
def api_sky_search(q: str = "", lat: float = 39.9042, lon: float = 116.4074,
                   limit: int = 12):
    """Search by object name, catalogue id, or Chinese name."""
    catalog.load()
    q = (q or "").strip()
    if len(q) < 1:
        return {"items": []}
    items = []
    up = q.upper()

    # planets and the Moon first - people look these up most often
    for key, zh, en in (("moon", "月球", "Moon"), ("sun", "太阳", "Sun"),
                        ("mercury", "水星", "Mercury"), ("venus", "金星", "Venus"),
                        ("mars", "火星", "Mars"), ("jupiter", "木星", "Jupiter"),
                        ("saturn", "土星", "Saturn"), ("uranus", "天王星", "Uranus"),
                        ("neptune", "海王星", "Neptune")):
        if q in zh or up in en.upper():
            items.append({"kind": "planet", "key": key, "name": zh, "label": en})

    o = catalog.resolve_object(q)
    if o:
        items.append({"kind": "dso", "name": o["name"], "label": o["label"],
                      "zh": o.get("zh") or "", "type": o.get("type_zh"),
                      "ra": o["ra"], "dec": o["dec"], "mag": o.get("mag_v"),
                      "majax": o.get("majax")})

    if len(items) < limit:
        for r in catalog.dso:
            if len(items) >= limit:
                break
            if o and r["name"] == o["name"]:
                continue
            zh = r.get("zh") or ""
            common = (r.get("common") or "").upper()
            if up in r["name"].upper() or (common and up in common) or (zh and q in zh):
                items.append({"kind": "dso", "name": r["name"], "label": r["label"],
                              "zh": zh, "type": r.get("type_zh"), "ra": r["ra"],
                              "dec": r["dec"], "mag": r.get("mag_v"),
                              "majax": r.get("majax")})

    if len(items) < limit:
        stars = catalog.stars
        names = stars.get("name")
        for i in range(len(stars["ra"])):
            if len(items) >= limit:
                break
            nm = str(names[i] or "").strip() if names is not None else ""
            bayer = str(stars["bayer"][i] or "").strip()
            zh = catalog.names_zh.get(nm, "")
            if (nm and up in nm.upper()) or (zh and q in zh) or \
                    (bayer and up == bayer.upper()):
                items.append({"kind": "star", "name": nm or bayer,
                              "label": bayer or nm, "zh": zh,
                              "ra": float(stars["ra"][i]),
                              "dec": float(stars["dec"][i]),
                              "mag": float(stars["mag"][i])})
    return {"items": items[:limit]}


# ------------------------------------------------------- events / weather
@app.get("/api/events")
def api_events(lat: Optional[float] = None, lon: Optional[float] = None):
    lat = float(lat if lat is not None else settings["site_lat"])
    lon = float(lon if lon is not None else settings["site_lon"])
    return events_mod.upcoming(lat=lat, lon=lon)


@app.get("/api/weather")
def api_weather(lat: Optional[float] = None, lon: Optional[float] = None,
                hours: int = 48):
    lat = float(lat if lat is not None else settings["site_lat"])
    lon = float(lon if lon is not None else settings["site_lon"])
    return weather_mod.forecast(lat, lon, max(12, min(72, hours)))


@app.get("/api/satellites")
def api_satellites(lat: Optional[float] = None, lon: Optional[float] = None,
                   hours: float = 72, min_alt: float = 10.0):
    lat = float(lat if lat is not None else settings["site_lat"])
    lon = float(lon if lon is not None else settings["site_lon"])
    hours = min(168.0, max(6.0, hours))
    return sat_mod.predict_passes(lat, lon, hours, min_alt)


# ------------------------------------------------------------- night plan
def _nightplan_config(cfg: Dict) -> Dict:
    """Normalise a request into an observe_config the upstream skill accepts.

    ``inherit`` is set explicitly rather than left out: the StarWhisper skill
    warns when it is missing ("the planner will not know whether to reuse the
    previous schedule"), and AstroLens genuinely never inherits a schedule.
    """
    out = nightplan_mod.normalise_config(cfg)
    out["inherit"] = False
    return out


@app.get("/api/nightplan/equipment")
def api_equipment():
    return {"items": nightplan_mod.all_equipment(),
            "default_config": nightplan_mod.DEFAULT_CONFIG,
            "engine": starwhisper_mod.status()}


@app.get("/api/starwhisper/status")
def api_starwhisper_status():
    """Whether the official StarWhisper skill is being used, and where from."""
    return starwhisper_mod.status()


@app.get("/api/starwhisper/endpoints")
def api_starwhisper_endpoints():
    """The NGSS route contract — description only, never called."""
    return starwhisper_mod.endpoints()


@app.post("/api/nightplan/budget")
async def api_nightplan_budget(payload: Dict):
    cfg = (payload or {}).get("config") or {}
    slew = float((payload or {}).get("slew_seconds") or 60.0)
    norm = _nightplan_config(cfg)

    if starwhisper_mod.available():
        res = starwhisper_mod.budget(norm, slew)
        if res.get("ok"):
            problems = res["problems"]
            return {"budget": res["budget"], "problems": problems,
                    "engine": "starwhisper", "engine_note": "由官方 StarWhisper 脚本计算",
                    "ok": not any(p.get("level") == "error" for p in problems)}
        # fall through to the built-in port, but say so instead of hiding it
        note = f"StarWhisper 脚本不可用，已回退到内置实现（{res.get('error')}）"
    else:
        note = "未找到 StarWhisper 技能包，使用内置实现"

    problems = nightplan_mod.validate_config(norm)
    return {"budget": nightplan_mod.budget(norm, slew), "problems": problems,
            "engine": "builtin", "engine_note": note,
            "ok": not any(p["level"] == "error" for p in problems)}


@app.post("/api/nightplan/lint")
async def api_nightplan_lint(payload: Dict):
    rows = (payload or {}).get("targets") or []
    cfg = (payload or {}).get("config") or {}
    slew = float((payload or {}).get("slew_seconds") or 60.0)
    norm = _nightplan_config(cfg)

    if starwhisper_mod.available() and rows:
        res = starwhisper_mod.lint_targets(rows, norm, slew)
        if res.get("ok"):
            res["engine_note"] = "由官方 StarWhisper 脚本校验（重复目标按 error 处理）"
            return res
        note = f"StarWhisper 脚本不可用，已回退到内置实现（{res.get('error')}）"
    elif starwhisper_mod.available():
        note = "没有可校验的目标"
    else:
        note = "未找到 StarWhisper 技能包，使用内置实现"

    out = nightplan_mod.lint_targets(rows, norm, slew)
    out["engine"] = "builtin"
    out["engine_note"] = note
    return out


# ------------------------------------------------------------ place lookup
@app.get("/api/geo/search")
def api_geo_search(q: str = "", limit: int = 8):
    """Look up a place name so the observing site can be picked, not typed."""
    return geo_mod.search(q, limit)


# ------------------------------------------------------------------ tools
@app.get("/api/tools/fov")
def api_tools_fov(target: str = "", equipment: str = "", lat: float = 39.9042,
                  lon: float = 116.4074, focal: float = 0.0, aperture: float = 0.0,
                  sensor_w: float = 0.0, sensor_h: float = 0.0, pixel: float = 0.0):
    """Field-of-view and sampling calculator, optionally against a real target."""
    rigs = {e["id"]: e for e in nightplan_mod.all_equipment()}
    rig = rigs.get(equipment)
    if focal > 0 and sensor_w > 0 and sensor_h > 0:
        rig = nightplan_mod.equipment_fov({
            "id": "custom", "label": "自定义组合", "focal": focal,
            "aperture": aperture or 50.0,
            "sensor": [sensor_w, sensor_h], "pixel": pixel or 3.8,
            "note": "根据输入的焦距与传感器尺寸计算",
        })
    out: Dict = {"equipment": rig}
    if target:
        catalog.load()
        o = catalog.resolve_object(target)
        if o:
            out["target"] = {"name": o["name"], "label": o["label"],
                             "zh": o.get("zh") or "", "type": o.get("type_zh"),
                             "ra": o["ra"], "dec": o["dec"],
                             "majax_deg": o.get("majax") or 0.0,
                             "mag": o.get("mag_v")}
            if rig:
                fov_w = rig["fov_w_deg"]
                maj = o.get("majax") or 0.0
                out["fit"] = {
                    "fov_w_deg": fov_w,
                    "object_deg": maj,
                    "fill": round(maj / fov_w, 3) if fov_w else None,
                    "verdict": ("太小，建议换长焦" if (fov_w and maj / fov_w < 0.08)
                                else "偏小" if (fov_w and maj / fov_w < 0.2)
                                else "合适" if (fov_w and maj / fov_w <= 1.1)
                                else "目标超出视场，建议换广角"),
                }
    return out


@app.on_event("startup")
def _startup():
    try:
        db.connect()
        db.recover_jobs()
        db.purge_sessions()
        catalog.load()
        chart_mod.sky_static.load()
        print(f"[AstroLens] catalogues loaded: {len(catalog.dso)} DSO, "
              f"{len(catalog.stars.get('ra', []))} stars"
              f"{', deep index ' + str(len(catalog.deep.get('ra', []))) if catalog.has_deep else ''}",
              flush=True)
        print(f"[AstroLens] sky chart: {len(chart_mod.sky_static.figures)} "
              f"constellation figures, "
              f"{len(chart_mod.sky_static.milkyway)} Milky Way polygons", flush=True)
    except Exception as e:  # noqa: BLE001
        print("[AstroLens] startup warning:", e, flush=True)
    print(f"[AstroLens] listening on http://{settings['host']}:{settings['port']}",
          flush=True)
