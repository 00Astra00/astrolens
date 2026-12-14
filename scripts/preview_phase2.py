"""Run an isolated, localhost-only UI acceptance site with disposable fixtures.

No real accounts, images, settings or weather cache are changed. Close with Ctrl+C.
"""
from __future__ import annotations

import os
import json
import io
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import uvicorn
from PIL import Image, ImageDraw
from app import auth, db, main, pipeline, weather
from app import evidence, workspace, surveys
from app.detect import Detection
import numpy as np


def run():
    with tempfile.TemporaryDirectory(prefix="astrolens-phase2-") as folder:
        db.DB_PATH = os.path.join(folder, "preview.db")
        main.UPLOAD_DIR = main.OUTPUT_DIR = pipeline.OUTPUT_DIR = folder
        main.settings._cfg = {**main.settings._cfg, "site_lat":39.9, "site_lon":116.4,
                              "site_name_obs":"验收地点", "llm_enabled":False,
                              "llm_api_key":"", "astrometry_api_key":"", "host":"127.0.0.1", "port":8876}
        uid = db.create_user("preview", "unused", "unused", display_name="隔离验收账号")
        auth.current_user = lambda token: db.user_by_id(uid)
        surveys.CACHE_DIR = os.path.join(folder,"survey_cache")

        def forecast(lat, lon, hours=48, now=None):
            start = datetime.now(timezone(timedelta(hours=8))).replace(hour=0,minute=0,second=0,microsecond=0)
            rows = [{"time":(start+timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M"),
                     "cloud":15,"humidity":60,"temp":15,"wind":7.2,"score":82,"label":"不错","notes":["模拟天气，用于页面验收"]}
                    for i in range(96)]
            return weather._forecast_view({"ok":True,"timezone":"Asia/Shanghai","utc_offset_seconds":28800,
                "lat":lat,"lon":lon,"hours":rows,"cached":False,"source":"隔离验收 · 模拟天气"},hours,now)
        main.weather_mod.forecast = forecast

        path = os.path.join(folder, "fixture.jpg")
        im = Image.new("RGB", (640,480), "#04060b")
        draw = ImageDraw.Draw(im)
        for x,y in ((80,60),(210,130),(350,180),(420,300),(150,360),(540,85)):
            draw.ellipse((x-2,y-2,x+2,y+2),fill="white")
        draw.text((20,440),"AstroLens UI fixture - simulated result",fill="#ffc978")
        im.save(path)
        iid = db.add_image(uid,path,"验收样例_M42.jpg",640,480,1000,"jpg","fixture",{}, {})
        db.save_result(iid,ok=True,method="验收模拟",thumbnail="fixture.jpg",objects_json=[{
            "kind":"dso","name":"NGC1976","label":"M42","name_zh":"猎户座大星云","ra":83.82,"dec":-5.39}],
            stats_json={"exif":{"DATE-OBS":"2026-10-26T20:00:00"}},
            report_json={"score":70,"grade":"验收样例","metrics":{},"findings":[{
                "severity":"warn","title":"示例：星点偏胖","detail":"模拟诊断，仅验证界面","advice":"检查对焦"}]})
        if "--phase3" in sys.argv:
            rig = workspace.save_profile(uid,"equipment",{"name":"验收 S50","focal":250,"aperture":50,"pixel":2.9,
                "sensor_w":5.6,"sensor_h":3.2,"exposure":30,"count":20})
            workspace.select(uid,{"equipment_id":rig["id"]})
            target = {"name":"NGC1976","label":"M42","ra":83.82,"dec":-5.39,"majax":1.5}
            plan = workspace.save_plan(uid,{"framing":{"ra":83.82,"dec":-5.39,"rows":2,"cols":3,"rotation_deg":25}},target)
            dets = [Detection(x,y,100-i,1,20,2.5,1.1,35,1) for i,(x,y) in
                    enumerate(((80,60),(210,130),(350,180),(420,300),(150,360),(540,85)))]
            stats = {"n_stars":6,"evidence":evidence.measure(dets,np.zeros((480,640)),640,480)}
            report = {"score":70,"grade":"验收模拟","metrics":{"n_stars":6,"fwhm_px":2.5,"elongation":1.1},"findings":[]}
            for iid,name in ((iid,"验收样例_M42.jpg"),(None,"验收样例_M42_第二张.jpg")):
                if iid is None:
                    iid = db.add_image(uid,path,name,640,480,1000,"jpg","fixture2",{}, {})
                db.ex("UPDATE images SET context_json = ? WHERE id = ?",(json.dumps(plan["context"]),iid))
                db.save_result(iid,ok=False,method="验收模拟",thumbnail="fixture.jpg",stats_json=stats,report_json=report)
            # The UI fixture has no external traffic. Real survey requests are checked separately.
            survey_image = io.BytesIO()
            im.resize((512,512)).save(survey_image,format="JPEG")
            main.surveys_mod._download = lambda params: survey_image.getvalue()
            def stop_preview():
                server.should_exit = True
                return {"ok":True}
            main.app.add_api_route("/api/preview-stop",stop_preview,methods=["POST"])
        try:
            server = uvicorn.Server(uvicorn.Config(main.app,host="127.0.0.1",port=8876,access_log=False))
            server.run()
        finally:
            db.connect().close()
            db._conn = None


if __name__ == "__main__":
    run()
