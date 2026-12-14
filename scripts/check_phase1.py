"""Offline regressions for weather windows and persistent decoding tasks.

Uses a temporary database and mocked weather/processing; never touches user data.
Run: .venv\\Scripts\\python.exe -B scripts\\check_phase1.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import httpx

from app import db, main, weather


class WeatherChecks(unittest.TestCase):
    def data(self, offset=8):
        start = datetime(2026, 10, 26)
        times = [(start + timedelta(hours=i)).isoformat(timespec="minutes") for i in range(96)]
        return {"latitude": 39.9, "longitude": 116.4,
                "timezone": "Asia/Shanghai", "utc_offset_seconds": offset * 3600,
                "hourly": {"time": times, "cloud_cover": [0] * 96,
                           "wind_speed_10m": [7.2] * 96}}

    def forecast(self, when, data=None):
        response = httpx.Response(200, json=data or self.data(),
                                  request=httpx.Request("GET", weather.API))
        with patch.object(weather, "_cache_get", return_value=None), \
                patch.object(weather, "_cache_put"), \
                patch.object(httpx.Client, "get", return_value=response) as get:
            result = weather.forecast(39.9, 116.4, 48, now=when)
        self.assertEqual(get.call_args.kwargs["params"]["wind_speed_unit"], "kmh")
        return result

    def test_wind_units(self):
        result = self.forecast(datetime(2026, 10, 26, 4, tzinfo=timezone.utc))
        self.assertEqual(result["hours"][0]["wind"], 7.2)
        self.assertEqual(result["hours"][0]["score"], 100)  # 7.2 km/h = 2 m/s

    def test_evening_and_after_midnight(self):
        for utc_hour, expected_date in ((12, "2026-10-26"), (18, "2026-10-26")):
            now = datetime(2026, 10, 26, utc_hour, tzinfo=timezone.utc)
            result = self.forecast(now)
            self.assertEqual(len(result["hours"]), 48)
            night = result["night"]
            self.assertEqual(night["date"], expected_date)
            self.assertTrue(night["hours"])
            self.assertTrue(all(datetime.fromisoformat(r["time"]).replace(
                tzinfo=timezone(timedelta(hours=8))) + timedelta(hours=1) > now
                                for r in night["hours"]))
            self.assertTrue(all(r["time"][:10] in ("2026-10-26", "2026-10-27")
                                for r in night["hours"]))

    def test_morning_selects_upcoming_night(self):
        result = self.forecast(datetime(2026, 10, 26, 1, tzinfo=timezone.utc))
        self.assertEqual(result["night"]["date"], "2026-10-26")
        self.assertTrue(all(r["time"] >= "2026-10-26T12:00" for r in result["night"]["hours"]))

    def test_unknown_scores_are_not_zero(self):
        data = self.data()
        data["hourly"]["cloud_cover"] = [None] * 96
        result = self.forecast(datetime(2026, 10, 26, 12, tzinfo=timezone.utc), data)
        self.assertIsNone(result["night"]["avg_score"])
        self.assertIsNone(result["night"]["best_hour"])

    def test_cache_recalculates_window_at_midnight(self):
        cached = []
        response = httpx.Response(200, json=self.data(), request=httpx.Request("GET", weather.API))
        with patch.object(weather, "_cache_get", return_value=None), \
                patch.object(weather, "_cache_put", side_effect=lambda key, data: cached.append(data)), \
                patch.object(httpx.Client, "get", return_value=response):
            weather.forecast(39.9, 116.4, now=datetime(2026, 10, 26, 15, tzinfo=timezone.utc))
        now = datetime(2026, 10, 26, 18, tzinfo=timezone.utc)
        with patch.object(weather, "_cache_get", return_value=cached[0]), \
                patch.object(httpx.Client, "get", side_effect=AssertionError("cache must avoid network")):
            result = weather.forecast(39.9, 116.4, now=now)
        self.assertTrue(result["cached"])
        self.assertEqual(result["night"]["date"], "2026-10-26")
        self.assertTrue(all(r["time"] >= "2026-10-27T02:00" for r in result["night"]["hours"]))

    def test_site_date_does_not_use_host_timezone(self):
        data = self.data()
        data.update(timezone="Etc/GMT+7", utc_offset_seconds=-7 * 3600, latitude=34, longitude=-118)
        result = self.forecast(datetime(2026, 10, 27, 4, tzinfo=timezone.utc), data)
        self.assertEqual(result["night"]["date"], "2026-10-26")
        self.assertEqual(result["hours"][0]["time"], "2026-10-26T21:00")


class TaskChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous_conn, self.previous_path = db._conn, db.DB_PATH
        db._conn, db.DB_PATH = None, os.path.join(self.tmp.name, "test.db")
        self.uid = db.create_user("tester", "hash", "salt")
        self.iid = db.add_image(self.uid, "unused.png", "test.png", 10, 10, 10, "png", "sha", {}, {})

    def tearDown(self):
        db.connect().close()
        db._conn, db.DB_PATH = self.previous_conn, self.previous_path
        self.tmp.cleanup()

    def request(self, path, method="GET", **kwargs):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                return await client.request(method, path, **kwargs)
        with patch.object(main, "_need_user", return_value={"id": self.uid}):
            return asyncio.run(run())

    def test_old_result_does_not_complete_new_job(self):
        db.save_result(self.iid, ok=True, method="old")
        jid = db.create_job(self.iid)["id"]
        response = self.request(f"/api/job/{self.iid}").json()
        self.assertEqual(response["state"], "queued")
        self.assertFalse(response["has_result"])
        self.assertEqual(response["id"], jid)
        self.assertFalse(self.request(f"/api/result/{self.iid}?job_id={jid}").json()["ready"])

    def test_persistence_and_interruption(self):
        jid = db.create_job(self.iid)["id"]
        db.update_job(jid, state="running", stage=2, started=123)
        db.connect().close()
        db._conn = None
        self.assertEqual(db.latest_job(self.iid)["stage"], 2)
        db.recover_jobs()
        response = self.request(f"/api/job/{self.iid}").json()
        self.assertEqual(response["state"], "error")
        self.assertIn("中断", response["error"])
        self.assertTrue(db.image_row(self.iid))

    def test_crash_after_saving_result(self):
        jid = db.create_job(self.iid)["id"]
        db.update_job(jid, state="running")
        db.save_result(self.iid, ok=True, method="new", job_id=jid)
        db.recover_jobs()
        self.assertEqual(db.latest_job(self.iid)["state"], "done")
        self.assertTrue(self.request(f"/api/job/{self.iid}").json()["has_result"])

    def test_duplicate_and_ownership(self):
        first = db.create_job(self.iid)
        second = db.create_job(self.iid)
        self.assertEqual(first["id"], second["id"])
        self.assertFalse(second["created"])
        self.assertEqual(len(self.request("/api/jobs").json()["items"]), 1)
        other = db.add_image(self.uid + 1, "other.png", "other.png", 1, 1, 1, "png", "", {}, {})
        other_job = db.create_job(other)["id"]
        self.assertEqual(self.request(f"/api/job/{other}").status_code, 404)
        self.assertEqual(self.request(f"/api/job/{self.iid}?job_id={other_job}").status_code, 404)
        self.assertEqual(self.request(f"/api/result/{self.iid}?job_id={other_job}").status_code, 404)

    def test_stage_updates_and_result_identity(self):
        class InlinePool:
            def submit(self, callback):
                callback()

        stages = []
        def process(image_id, *, job_id, progress, **kw):
            for stage in range(6):
                progress(stage)
                stages.append(db.latest_job(image_id)["stage"])
            db.save_result(image_id, ok=True, method="new", job_id=job_id)

        with patch.object(main, "POOL", InlinePool()), patch.object(main, "process_image", process):
            jid = main._job(self.iid)
        self.assertEqual(stages, list(range(6)))
        response = self.request(f"/api/job/{self.iid}?job_id={jid}").json()
        self.assertEqual(response["state"], "done")
        self.assertEqual(response["stage"], 6)
        self.assertTrue(response["has_result"])
        self.assertEqual(self.request(f"/api/result/{self.iid}?job_id={jid}").json()["job_id"], jid)

    def test_retries_keep_hints_and_deduplicate_submissions(self):
        class HoldingPool:
            def __init__(self):
                self.callbacks = []

            def submit(self, callback):
                self.callbacks.append(callback)

        pool = HoldingPool()
        with patch.object(main, "POOL", pool):
            jid = main._job(self.iid, hint={"target": "M42", "fov": 1.29}, prefer_local=True)
            self.assertEqual(main._job(self.iid), jid)
            self.assertEqual(len(pool.callbacks), 1)
            db.update_job(jid, state="error")
            response = self.request(f"/api/process/{self.iid}", "POST", json={})
        self.assertEqual(response.status_code, 200)
        options = json.loads(db.latest_job(self.iid)["options_json"])
        self.assertEqual(options["hint"], {"target": "M42", "fov": 1.29})
        self.assertEqual(len(pool.callbacks), 2)

    def test_active_task_cannot_be_deleted(self):
        db.create_job(self.iid)
        self.assertEqual(self.request(f"/api/image/{self.iid}", "DELETE").status_code, 409)
        self.assertTrue(db.image_row(self.iid))

    def test_failed_retry_retains_previous_result(self):
        db.save_result(self.iid, ok=True, method="previous")
        jid = db.create_job(self.iid)["id"]
        db.update_job(jid, state="error", error="interrupted")
        result = self.request(f"/api/result/{self.iid}").json()
        self.assertTrue(result["ready"])
        self.assertTrue(result["previous_result"])
        self.assertEqual(result["method"], "previous")
        gallery = self.request("/api/gallery").json()["images"][0]
        self.assertEqual(gallery["job"]["state"], "error")

    def test_pipeline_keeps_old_artifacts_until_new_result_is_saved(self):
        from PIL import Image
        from app import pipeline
        from app.astro import SimpleWCS
        from app.solve import SolveResult

        path = os.path.join(self.tmp.name, "input.png")
        Image.new("RGB", (640, 480)).save(path)
        db.ex("UPDATE images SET original = ? WHERE id = ?", (path, self.iid))
        old = os.path.join(self.tmp.name, "annotated_old.jpg")
        with open(old, "wb") as f:
            f.write(b"previous result")
        db.save_result(self.iid, ok=True, method="old", annotated="annotated_old.jpg")
        jid = db.create_job(self.iid)["id"]
        solution = SolveResult(True, "fixture", SimpleWCS(83.82, -5.39, 8, 0, 640, 480))
        with patch.object(pipeline, "OUTPUT_DIR", self.tmp.name), \
                patch.object(pipeline.catalog, "load"), \
                patch.object(pipeline, "solve", return_value=solution), \
                patch.object(pipeline, "collect_objects", return_value=[]):
            with patch.object(pipeline, "build_report", side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    pipeline.process_image(self.iid, job_id=jid, log=lambda *a: None, want_llm=False)
            self.assertEqual(db.result_row(self.iid)["method"], "old")
            with open(old, "rb") as f:
                self.assertEqual(f.read(), b"previous result")
            stages = []
            pipeline.process_image(self.iid, job_id=jid, progress=stages.append,
                                   log=lambda *a: None, want_llm=False)
        self.assertEqual(stages, list(range(6)))
        result = db.result_row(self.iid)
        self.assertEqual(result["job_id"], jid)
        proof = json.loads(result["stats_json"])["evidence"]
        self.assertEqual((proof["width"],proof["height"]),(640,480))
        self.assertEqual(len(proof["cells"]),9)
        self.assertEqual(result["annotated"], f"annotated_{self.iid}_{jid}.jpg")
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, result["annotated"])))
        db.update_job(jid, state="done", stage=6)
        with patch.object(main, "OUTPUT_DIR", self.tmp.name), \
                patch.object(main, "_user_or_none", return_value={"id": self.uid, "is_admin": False}):
            self.assertEqual(self.request(f"/media/annotated/{self.iid}?job_id={jid}").status_code, 200)
            self.assertEqual(self.request(f"/media/annotated/{self.iid}?job_id={jid + 1}").status_code, 404)

    def test_legacy_schema_migration_preserves_results(self):
        with sqlite3.connect(os.path.join(self.tmp.name, "legacy.db")) as conn:
            conn.execute("CREATE TABLE results (image_id INTEGER PRIMARY KEY, method TEXT)")
            conn.execute("INSERT INTO results VALUES (7, 'legacy')")
        conn.close()
        db.connect().close()
        db._conn, db.DB_PATH = None, os.path.join(self.tmp.name, "legacy.db")
        self.assertEqual(db.result_row(7)["method"], "legacy")
        self.assertIsNone(db.result_row(7)["job_id"])


class FrontendChecks(unittest.TestCase):
    def setUp(self):
        import quickjs
        from check_frontend import HARNESS
        self.ctx = quickjs.Context()
        with open(os.path.join(ROOT, "app", "static", "app.js"), encoding="utf-8") as f:
            self.ctx.eval(HARNESS + "\n" + f.read())
        self.ctx.eval(r"""
            var storage = {}, nodes = {}, requests = [], rendered = null;
            var clearTimeout = __noop;
            localStorage = {
              getItem: k => storage[k] || null,
              setItem: (k, v) => { storage[k] = v; },
              removeItem: k => { delete storage[k]; }
            };
            document.querySelector = s => nodes[s] || (nodes[s] = {
              style: {}, dataset: {}, value: '', innerHTML: '', textContent: '',
              classList: { add: __noop, remove: __noop, toggle: __noop },
              querySelector: s => document.querySelector(s),
              querySelectorAll: () => [], insertAdjacentHTML: __noop
            });
            document.querySelectorAll = () => [];
            S.me = { id: 3, username: 'tester', is_admin: false };
            S.state = { site_lat: 39.9, site_lon: 116.4, site_bortle: 8, site_name_obs: '默认' };
            renderResult = (d, id) => { rendered = { ...d, image_id: id }; };
            showView = v => { nodes.view = v; };
        """)

    def run_js(self, code):
        self.ctx.eval("var outcome = null, failure = null;\n" + code)
        for _ in range(100):
            if not self.ctx.execute_pending_job():
                break
        failure = self.ctx.eval("failure")
        self.assertIsNone(failure)

    def test_location_restore_and_account_isolation(self):
        site = {"site_lat": 23.1, "site_lon": 113.2, "site_bortle": 6, "site_name_obs": "广州"}
        self.ctx.eval("storage.al_site = " + json.dumps(json.dumps(site)) + "; restoreSite();")
        self.assertEqual(self.ctx.eval("S.state.site_lat"), 23.1)
        self.assertIsNone(self.ctx.eval("storage.al_site || null"))
        self.assertTrue(self.ctx.eval("!!storage['al_site:3']"))
        self.ctx.eval("S.me.id = 4; S.state.site_lat = 39.9; restoreSite();")
        self.assertEqual(self.ctx.eval("S.state.site_lat"), 39.9)
        self.ctx.eval("S.me.id = 3; S.me.is_admin = true; restoreSite();")
        self.assertEqual(self.ctx.eval("S.state.site_lat"), 39.9)
        self.ctx.eval("S.me.is_admin = false; storage['al_site:3'] = '{bad'; restoreSite();")
        self.assertEqual(self.ctx.eval("S.state.site_lat"), 39.9)

    def test_saved_site_matches_settings_and_plan(self):
        self.run_js(r"""
            loadHeader = __noop;
            $('#sLat').value = '23.1'; $('#sLon').value = '113.2';
            $('#sBortle').value = '6'; $('#sSiteName').value = '广州';
            saveSite().then(() => { outcome = true; }).catch(e => { failure = String(e); });
        """)
        self.assertEqual(self.ctx.eval("$('#pLat').value"), 23.1)
        self.assertEqual(self.ctx.eval("JSON.parse(storage['al_site:3']).site_name_obs"), "广州")
        self.run_js(r"""
            S.sw = {}; S.loaded.popular = true; renderSwStatus = __noop;
            api = async () => ({ site_lat: 39.9, site_lon: 116.4, site_bortle: 8, site_name_obs: '默认' });
            loadSettings().then(() => { outcome = true; }).catch(e => { failure = String(e); });
        """)
        self.assertEqual(self.ctx.eval("$('#sLat').value"), 23.1)
        self.assertEqual(self.ctx.eval("$('#sSiteName').value"), "广州")

    def start_running_job(self):
        self.run_js(r"""
            var advance, finished = false;
            setTimeout = resolve => { advance = resolve; return 1; };
            api = async path => {
              requests.push(path);
              if (path.startsWith('/api/job/')) return {
                id: 21, image_id: 5, state: finished ? 'done' : 'running',
                stage: finished ? 6 : 2, has_result: finished
              };
              if (path.startsWith('/api/result/')) return { ready: true, job_id: 21 };
              throw Error(path);
            };
            watchJob(5, 21).then(() => { outcome = true; }).catch(e => { failure = String(e); });
        """)

    def test_real_progress_does_not_advance_with_elapsed_time(self):
        self.start_running_job()
        self.assertEqual(self.ctx.eval("$('#pBar').style.width"), "52%")
        self.run_js("Date.now = () => 9999999999999; advance();")
        self.assertEqual(self.ctx.eval("$('#pBar').style.width"), "52%")
        self.assertIn("板解算", self.ctx.eval("$('#pTitle').textContent"))
        self.run_js("finished = true; advance();")
        self.assertEqual(self.ctx.eval("rendered.job_id"), 21)
        self.assertIsNone(self.ctx.eval("localStorage.getItem('al_job:3')"))
        self.assertTrue(self.ctx.eval("requests.includes('/api/result/5?job_id=21')"))

    def test_refresh_recovers_same_job_without_resubmitting(self):
        self.start_running_job()
        saved = self.ctx.eval("localStorage.getItem('al_job:3')")
        self.setUp()  # a fresh page with only persisted browser storage
        self.ctx.eval("storage['al_job:3'] = " + json.dumps(saved) + ";")
        self.run_js(r"""
            api = async path => {
              requests.push(path);
              if (path.startsWith('/api/job/')) return { id: 21, state: 'done', stage: 6, has_result: true };
              if (path.startsWith('/api/result/')) return { ready: true, job_id: 21 };
              throw Error(path);
            };
            resumeJob().then(() => { outcome = true; }).catch(e => { failure = String(e); });
        """)
        self.assertEqual(self.ctx.eval("rendered.image_id"), 5)
        self.assertEqual(self.ctx.eval("nodes.view"), "decode")
        self.assertFalse(self.ctx.eval("requests.some(p => p.startsWith('/api/process/'))"))

    def test_interrupted_or_superseded_task_offers_retry(self):
        for state, message in (("error", "服务重启，处理已中断"), ("done", "结果已更新")):
            with self.subTest(state=state):
                self.ctx.eval("var response = " + json.dumps({
                    "id": 21, "state": state, "has_result": False,
                    "error": message,
                }) + "; api = async () => response;")
                self.run_js("watchJob(5, 21).then(() => { outcome = true; }).catch(e => { failure = String(e); });")
                self.assertIn(message, self.ctx.eval("$('#pSteps').innerHTML"))
                self.assertEqual(self.ctx.eval("$('#btnRetryJob').style.display"), "")
                self.assertFalse(self.ctx.eval("$('#btnGo').disabled"))
                self.assertIsNone(self.ctx.eval("localStorage.getItem('al_job:3')"))

    def test_late_response_cannot_replace_another_task(self):
        self.run_js(r"""
            var deliver;
            api = () => new Promise(resolve => { deliver = resolve; });
            S.jobWatch = 1;
            showResult(5, 21, 1).then(() => { outcome = true; }).catch(e => { failure = String(e); });
            S.jobWatch = 2;
            deliver({ ready: true, job_id: 21 });
        """)
        self.assertIsNone(self.ctx.eval("rendered"))

    def test_weather_ui_uses_server_night_and_unknown_score(self):
        self.run_js(r"""
            api = async () => ({ ok: true, timezone: 'Asia/Shanghai', hours: [
              {time: '2026-10-26T01:00', score: 100}
            ], night: {date: '2026-10-26', avg_score: null, best_hour: null, hours: [
              {time: '2026-10-27T02:00', score: null, cloud: null, label: '未知'}
            ]} });
            loadWeather().then(() => { outcome = true; }).catch(e => { failure = String(e); });
        """)
        html = self.ctx.eval("$('#weatherArea').innerHTML")
        self.assertIn("10-27 02:00", html)
        self.assertNotIn("10-26 01:00", html)
        self.assertIn("未知", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
