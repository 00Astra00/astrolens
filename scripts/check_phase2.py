"""Phase-two workflow checks using temporary databases and offline fixtures."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import check_phase1 as phase1
from app import db, main, planner, workspace


class WorkflowChecks(unittest.TestCase):
    setUp = phase1.TaskChecks.setUp
    tearDown = phase1.TaskChecks.tearDown
    request = phase1.TaskChecks.request

    def site(self, **changes):
        body = {"name": "屋顶", "lat": 39.9, "lon": 116.4, "bortle": 6, **changes}
        response = self.request("/api/profiles/site", "POST", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def rig(self, **changes):
        body = {"name": "我的 S50", "focal": 250, "aperture": 50, "pixel": 2.9,
                "sensor_w": 5.6, "sensor_h": 3.2, "exposure": 30, "count": 20, "filters": ["L"], **changes}
        response = self.request("/api/profiles/equipment", "POST", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def target(self):
        return {"name": "NGC1976", "label": "M42", "zh": "猎户座大星云", "ra": 83.82, "dec": -5.39, "majax": 1.2}

    def save_plan(self, **changes):
        with patch.object(main.catalog, "load"), patch.object(main.catalog, "resolve_object", return_value=self.target()):
            response = self.request("/api/plans", "POST", json={"target": "M42", "planned_for": "2026-10-26", **changes})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_profiles_selection_and_persistence(self):
        site, rig = self.site(), self.rig()
        response = self.request("/api/workspace/selection", "POST", json={"site_id": site["id"], "equipment_id": rig["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        db.connect().close(); db._conn = None
        result = self.request("/api/workspace").json()
        self.assertEqual(result["selection"]["site_id"], site["id"])
        self.assertEqual(str(result["selection"]["equipment_id"]), str(rig["id"]))
        self.assertAlmostEqual(result["equipment"][0]["fov_w_deg"], 1.2834, places=3)

    def test_invalid_profiles_rejected(self):
        for kind, data in (("site", {"name": "bad", "lat": 91, "lon": 0}),
                           ("equipment", {"name": "bad", "focal": 0}),
                           ("equipment", {"name": "bad", "focal": 250, "sensor_w": 5.6, "sensor_h": 3.2, "pixel": 2.9, "count": 1.5}),
                           ("site", {"name": "bad", "lat": "nan", "lon": 0})):
            self.assertEqual(self.request(f"/api/profiles/{kind}", "POST", json=data).status_code, 422)

    def test_other_accounts_cannot_read_or_select_profiles_and_plans(self):
        site = self.site()
        saved = self.save_plan()
        original_uid = self.uid
        self.uid = db.create_user("other", "hash", "salt")
        self.assertEqual(self.request("/api/workspace").json()["sites"], [])
        self.assertEqual(self.request("/api/plans").json()["items"], [])
        self.assertEqual(self.request("/api/workspace/selection", "POST", json={"site_id": site["id"]}).status_code, 404)
        self.assertEqual(self.request(f"/api/profiles/site/{site['id']}", "PUT", json={"name":"x","lat":0,"lon":0}).status_code, 404)
        self.assertEqual(self.request(f"/api/plans/{saved['id']}", "PUT", json={"status":"done"}).status_code, 404)
        self.assertEqual(self.request(f"/api/observations/draft/{self.iid}").status_code, 404)
        self.assertEqual(self.request("/api/observations", "POST", json={"image_id":self.iid}).status_code, 404)
        self.uid = original_uid

    def test_plan_deduplicates_and_preserves_snapshot(self):
        site, rig = self.site(), self.rig()
        self.request("/api/workspace/selection", "POST", json={"site_id":site["id"],"equipment_id":rig["id"]})
        first = self.save_plan(notes="保留备注")
        duplicate = self.save_plan(notes="不应覆盖")
        self.assertEqual(first["id"], duplicate["id"])
        self.assertFalse(duplicate["created"])
        self.assertEqual(duplicate["notes"], "保留备注")
        self.request(f"/api/profiles/site/{site['id']}", "PUT", json={"name":"郊外","lat":30,"lon":110,"bortle":3})
        row = self.request(f"/api/plans/{first['id']}", "PUT", json={"status":"active","notes":"补拍"}).json()
        self.assertEqual(row["context"]["site"]["name"], "屋顶")
        self.assertEqual(row["context"]["exposure"]["count"], 20)
        self.assertEqual(row["context"]["minutes_per_target"], 11)

    def test_plan_dates_status_and_csv(self):
        saved = self.save_plan(notes="=HYPERLINK(\"example\")")
        self.assertEqual(self.request(f"/api/plans/{saved['id']}", "PUT", json={"status":"wrong"}).status_code, 422)
        self.assertEqual(self.request(f"/api/plans/{saved['id']}", "PUT", json={"planned_for":"2026-02-30"}).status_code, 422)
        self.assertEqual(self.request("/api/plans?status=done").json()["items"], [])
        response = self.request("/api/plans/export")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertIn("'=HYPERLINK", response.text)
        self.assertIn("猎户座大星云", response.text)

    def test_capture_log_and_explicit_plan_completion(self):
        site, rig = self.site(), self.rig(filters=["R","G","B"])
        self.request("/api/workspace/selection", "POST", json={"site_id":site["id"],"equipment_id":rig["id"]})
        saved = self.save_plan()
        context = workspace.capture_context(self.uid, {"plan_id":saved["id"]})
        db.ex("UPDATE images SET context_json = ?, notes = ? WHERE id = ?", (json.dumps(context), "改善对焦", self.iid))
        db.save_result(self.iid, ok=True, method="fixture", objects_json=[{"kind":"dso", **self.target()}],
                       stats_json={"exif":{"DATE-OBS":"2026-10-26T20:30:00"}}, report_json={"findings":[{"severity":"warn","title":"星点偏胖"}]})
        draft = self.request(f"/api/observations/draft/{self.iid}").json()
        self.assertEqual(draft["location"], "屋顶")
        self.assertEqual(draft["instrument"], "我的 S50")
        self.assertEqual(draft["observed_at"], "2026-10-26")
        self.assertIn("星点偏胖", draft["notes"])
        self.assertEqual(db.list_observations(self.uid), [])  # generating a draft never saves
        response = self.request("/api/observations", "POST", json=draft)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(workspace.plan(self.uid, saved["id"])["status"], "todo")
        oid = response.json()["id"]
        response = self.request(f"/api/observations/{oid}", "PUT", json={"notes":"对焦已改善", "rating":4,"complete_plan":True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(workspace.plan(self.uid, saved["id"])["status"], "done")
        row = self.request("/api/observations").json()["items"][0]
        self.assertEqual(row["image_id"], self.iid)
        self.assertEqual(row["notes"], "对焦已改善")

    def test_gallery_filters_and_pagination(self):
        db.save_result(self.iid, ok=True, method="fixture", objects_json=[{"name":"NGC1976","label":"M42","name_zh":"猎户座"}],
                       stats_json={"exif":{"DATE-OBS":"2026-10-26T12:00:00"}})
        db.ex("UPDATE images SET context_json = ?, notes = ? WHERE id = ?", (json.dumps({"equipment":{"label":"我的 S50"}}), "初次拍摄", self.iid))
        second = db.add_image(self.uid, "unused2.png", "M31.png", 1, 1, 1, "png", "", {}, {})
        db.ex("UPDATE images SET uploaded_at = ? WHERE id = ?", (datetime(2026,10,27,12,tzinfo=timezone.utc).timestamp(), second))
        db.create_job(second)
        for query in ("q=M42", "q=初次", "instrument=S50", "status=solved", "date_from=2026-10-26&date_to=2026-10-26"):
            response = self.request("/api/gallery?" + query).json()
            self.assertEqual(response["total"], 1, query)
            self.assertEqual(response["images"][0]["id"], self.iid)
        response = self.request("/api/gallery?status=processing").json()
        self.assertEqual(response["images"][0]["id"], second)
        a, b = self.request("/api/gallery?page_size=1").json(), self.request("/api/gallery?page_size=1&page=2").json()
        self.assertEqual(a["total"], 2)
        self.assertNotEqual(a["images"][0]["id"], b["images"][0]["id"])
        self.assertEqual(self.request("/api/gallery?date_from=2026-12-01&date_to=2026-01-01").status_code, 422)

    def test_image_notes_and_unlinked_log(self):
        response = self.request(f"/api/image/{self.iid}/notes", "PUT", json={"notes":"补拍平场"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(db.image_row(self.iid)["notes"], "补拍平场")
        response = self.request("/api/observations", "POST", json={"title":"独立日志", "rating":3})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(db.list_observations(self.uid)[0]["image_id"])

    def test_log_and_completion_are_atomic(self):
        with self.assertRaisesRegex(ValueError,"关联计划"):
            db.write_observation(self.uid,{"title":"不可半保存", "plan_id":99999},complete_plan=True)
        self.assertEqual(db.list_observations(self.uid),[])

    def test_invalid_nested_context_rejected_and_unknown_target_not_saved(self):
        for context in ({"site": "bad"}, {"exposure": "bad"}):
            with patch.object(main.catalog,"load"), patch.object(main.catalog,"resolve_object",return_value=self.target()):
                response = self.request("/api/plans","POST",json={"target":"M42","context":context})
            self.assertEqual(response.status_code,422,response.text)
        with patch.object(main.catalog,"load"), patch.object(main.catalog,"resolve_object",return_value=None):
            response = self.request("/api/plans","POST",json={"target":"未知"})
        self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(self.request("/api/plans").json()["items"],[])

    def test_recommendation_api_uses_profiles_and_survives_weather_failure(self):
        site,rig = self.site(),self.rig()
        self.request("/api/workspace/selection","POST",json={"site_id":site["id"],"equipment_id":rig["id"]})
        with patch.object(main.catalog,"load"), patch.object(main.weather_mod,"forecast",return_value={"ok":False,"error":"offline"}), \
                patch.object(main,"plan_tonight",return_value={"targets":[],"weather_available":False}) as recommend:
            response = self.request("/api/plan?with_weather=true")
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(recommend.call_args.args[1:3],(39.9,116.4))
        self.assertAlmostEqual(recommend.call_args.kwargs["fov_deg"],rig["fov_w_deg"])
        self.assertFalse(response.json()["weather_available"])

    def test_saved_plan_recommendations_keep_original_equipment(self):
        rig = self.rig()
        saved = self.save_plan(context={"equipment_id":rig["id"]})
        updated = {"name":"改装设备","focal":500,"aperture":50,"pixel":2.9,"sensor_w":5.6,"sensor_h":3.2}
        self.request(f"/api/profiles/equipment/{rig['id']}","PUT",json=updated)
        with patch.object(main.catalog,"load"), patch.object(main,"plan_tonight",return_value={"targets":[]}) as recommend:
            response = self.request(f"/api/plan?plan_id={saved['id']}")
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(recommend.call_args.kwargs["fov_deg"],rig["fov_w_deg"])

    def test_upload_keeps_plan_context_and_is_ready_for_log_draft(self):
        from PIL import Image
        site, rig = self.site(), self.rig()
        saved = self.save_plan(context={"site_id":site["id"], "equipment_id":rig["id"]})
        image = io.BytesIO()
        Image.new("RGB", (32,32)).save(image, format="PNG")
        with patch.object(main, "UPLOAD_DIR", self.tmp.name), patch.object(main, "OUTPUT_DIR", self.tmp.name):
            response = self.request("/api/upload", "POST", files={"file":("sky.png",image.getvalue(),"image/png")},
                                    data={"context":json.dumps({"plan_id":saved["id"]}),"autostart":"0"})
        self.assertEqual(response.status_code,200,response.text)
        iid = response.json()["image_id"]
        context = json.loads(db.image_row(iid)["context_json"])
        self.assertEqual(context["plan_id"],saved["id"])
        self.assertEqual(context["site"]["name"],"屋顶")
        self.assertEqual(self.request(f"/api/observations/draft/{iid}").json()["instrument"],"我的 S50")

    def test_migration_preserves_phase_one_images_and_logs(self):
        db.connect().close(); db._conn = None
        db.DB_PATH = os.path.join(self.tmp.name,"legacy.db")
        schema = db.SCHEMA.replace("    context_json TEXT NOT NULL DEFAULT '{}',\n", "")
        schema = schema.replace("    notes        TEXT NOT NULL DEFAULT '',\n    uploaded_at", "    uploaded_at")
        schema = schema.replace("    plan_id      INTEGER,\n", "")
        conn = sqlite3.connect(db.DB_PATH)
        try:
            conn.executescript(schema)
            conn.execute("INSERT INTO images(user_id, original, basename, uploaded_at) VALUES(1,'old.png','old.png',1)")
            conn.execute("INSERT INTO observations(user_id, observed_at, notes, created_at) VALUES(1,'2026-10-26','旧日志',1)")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(db.image_row(1)["context_json"],"{}")
        self.assertEqual(db.image_row(1)["notes"],"")
        self.assertEqual(db.list_observations(1)[0]["notes"],"旧日志")
        self.assertIsNone(db.list_observations(1)[0]["plan_id"])


class RecommendationChecks(unittest.TestCase):
    def test_real_catalogue_diameters_use_degrees(self):
        from app.catalog import Catalog
        cat = Catalog()
        cat._load_dso()
        self.assertAlmostEqual(cat.dso_by_name["NGC1976"]["majax"],1.5)
        self.assertAlmostEqual(cat.dso_by_name["NGC1976"]["minax"],1.0)
        self.assertAlmostEqual(cat.dso_by_name["NGC0224"]["majax"],177.83/60)

    def test_weather_changes_best_time_and_fallback_remains_available(self):
        target = {"name":"NGC1976","label":"M42","ra":83.82,"dec":-5.39,"majax":1.2,"mag_v":4,"type":"Neb"}
        cat = SimpleNamespace(dso_by_name={"NGC1976":target})
        start = datetime(2026, 10, 26, 20, tzinfo=timezone.utc)
        forecast = {"ok":True,"timezone":"UTC","hours":[{"time":"2026-10-26T20:00","score":10},{"time":"2026-10-26T21:00","score":95}]}
        with patch.object(planner, "night_window", return_value=(start,start+timedelta(hours=2),"fixture")), \
                patch.object(planner,"moonless_window",return_value=None), \
                patch.object(planner,"altaz",side_effect=lambda ra,dec,lat,lon,t:(65 if t.hour==20 else 60,0)):
            result = planner.plan_tonight(cat, 40, 116, when=start, forecast=forecast, fov_deg=0.5)
            fallback = planner.plan_tonight(cat, 40, 116, when=start, forecast={"ok":False})
        self.assertEqual(result["targets"][0]["best_time"], "21:00")
        self.assertEqual(result["targets"][0]["weather_score"], 95)
        self.assertTrue(any("超过" in r for r in result["targets"][0]["reasons"]))
        self.assertEqual(fallback["targets"][0]["best_time"], "20:00")
        self.assertFalse(fallback["weather_available"])

    def test_bortle_and_custom_favorites_influence_recommendations(self):
        target = {"name":"TEST","label":"TEST","ra":1,"dec":1,"majax":0.2,"mag_v":10,"type":"G"}
        cat = SimpleNamespace(dso_by_name={"TEST":target})
        start = datetime(2026,10,26,20,tzinfo=timezone.utc)
        with patch.object(planner,"night_window",return_value=(start,start+timedelta(hours=1),"fixture")), \
                patch.object(planner,"moonless_window",return_value=None), patch.object(planner,"altaz",return_value=(60,0)):
            dark = planner.plan_tonight(cat,40,116,when=start,bortle=2,extra_names=["TEST"])
            city = planner.plan_tonight(cat,40,116,when=start,bortle=9,extra_names=["TEST"])
        self.assertGreater(dark["targets"][0]["score"],city["targets"][0]["score"])


class WorkspaceUIChecks(unittest.TestCase):
    setUp = phase1.FrontendChecks.setUp
    run_js = phase1.FrontendChecks.run_js

    def test_blank_observation_does_not_attach_last_viewed_image(self):
        self.ctx.eval("S.current = {image_id:42}; openObservation();")
        self.assertIsNone(self.ctx.eval("S.obsDraft.image_id || null"))
        self.assertEqual(self.ctx.eval("$('#oLinked').textContent"), "独立记录，未关联作品")

    def test_snapshot_capture_and_explicit_log_completion(self):
        self.ctx.eval("S.activeCapture = {plan_id:7}; openObservation({image_id:42,plan_id:7,object_name:'NGC1976',object_label:'M42'});")
        self.assertEqual(json.loads(self.ctx.eval("JSON.stringify(capturePayload())")), {"plan_id":7})
        self.assertFalse(self.ctx.eval("$('#oCompletePlan').checked"))
        self.assertEqual(self.ctx.eval("S.obsDraft.image_id"), 42)

    def test_selected_equipment_drives_decode_hint_and_budget(self):
        self.run_js(r"""
            applyFovEquip = __noop;
            S.loaded.chart = false;
            applyActiveEquipment({id:8,label:'我的设备',fov_w_deg:1.2,sensor:[5.6,3.2],focal:250,
                                  exposure:60,count:40,filters:['R','G','B']});
        """)
        self.assertEqual(self.ctx.eval("$('#fFov').value"), "1.2")
        self.assertEqual(self.ctx.eval("$('#pExpo').value"), 60)
        context = json.loads(self.ctx.eval("JSON.stringify(capturePayload())"))
        self.assertEqual(context["exposure"]["count"], 40)
        self.assertEqual(context["exposure"]["filters"], ["R","G","B"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
