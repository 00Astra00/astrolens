"""Offline phase-three regressions: spherical framing, survey fallback and evidence."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0,ROOT)

import numpy as np
from PIL import Image
from astropy.coordinates import SkyCoord
import astropy.units as u

import check_phase1 as phase1
import check_phase2 as phase2
from app import db, framing, evidence, surveys, workspace, main
from app.detect import Detection


class GeometryChecks(unittest.TestCase):
    def test_camera_width_height_and_position_angle_on_sphere(self):
        for ra,dec in ((83.82,-5.39),(359.99,80),(0.01,-89.8)):
            with self.subTest(ra=ra,dec=dec):
                frame = framing.build({"ra":ra,"dec":dec,"rotation_deg":37},{"fov_w_deg":2,"fov_h_deg":1})
                panel = frame["panels"][0]
                boundary = [SkyCoord(a*u.deg,d*u.deg) for a,d in panel["boundary"]]
                self.assertAlmostEqual(boundary[12].separation(boundary[28]).deg,2,places=8)
                self.assertAlmostEqual(boundary[4].separation(boundary[20]).deg,1,places=8)
                c = SkyCoord(ra*u.deg,dec*u.deg)
                self.assertAlmostEqual(c.position_angle(boundary[4]).deg,37,places=7)

    def test_mosaic_wrap_poles_and_panel_angles_remain_finite(self):
        frame = framing.build({"ra":359.99,"dec":89.8,"rows":4,"cols":4,"rotation_deg":90,"overlap":.2},
                              {"fov_w_deg":1.2,"fov_h_deg":.7})
        self.assertEqual(len(frame["panels"]),16)
        for p in frame["panels"]:
            self.assertTrue(0 <= p["ra"] < 360)
            self.assertTrue(-90 <= p["dec"] <= 90)
            self.assertTrue(all(np.isfinite(pair).all() for pair in p["corners"]))
        self.assertGreater(len({round(p["rotation_deg"],2) for p in frame["panels"]}),1)

    def test_invalid_geometry_is_rejected(self):
        for change in ({"rows":1.2},{"cols":5},{"overlap":.8},{"ra":float('nan')},{"dec":91}):
            with self.assertRaises(ValueError):
                framing.build({"ra":10,"dec":20,**change},{"fov_w_deg":1,"fov_h_deg":1})
        with self.assertRaises(ValueError):
            framing.build({"ra":10,"dec":20,"rows":4,"cols":4},{"fov_w_deg":15,"fov_h_deg":10})


class WorkflowChecks(unittest.TestCase):
    setUp = phase1.TaskChecks.setUp
    tearDown = phase1.TaskChecks.tearDown
    request = phase1.TaskChecks.request
    site = phase2.WorkflowChecks.site
    rig = phase2.WorkflowChecks.rig
    target = phase2.WorkflowChecks.target
    save_plan = phase2.WorkflowChecks.save_plan

    def test_save_restore_export_and_choose_mosaic_panel(self):
        rig = self.rig()
        saved = self.save_plan(context={"equipment_id":rig["id"]})
        payload = {"ra":359.9,"dec":80,"rotation_deg":45,"rows":2,"cols":3,"overlap":.2,"view_fov":8,"survey":"dss2_red"}
        response = self.request(f"/api/plans/{saved['id']}","PUT",json={"framing":payload})
        self.assertEqual(response.status_code,200,response.text)
        restored = response.json()
        self.assertEqual(len(restored["context"]["framing"]["panels"]),6)
        self.assertEqual(restored["context"]["mosaic_minutes"],66)
        with self.assertRaises(ValueError):
            workspace.capture_context(self.uid,{"plan_id":saved["id"]})
        context = workspace.capture_context(self.uid,{"plan_id":saved["id"],"panel_index":2})
        self.assertEqual(context["panel"]["index"],2)
        response = self.request(f"/api/plans/{saved['id']}/panels")
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.text.strip().splitlines()),7)
        self.assertIn("相机位置角",response.text)
        preview = self.request("/api/framing/preview","POST",json={"context":{"plan_id":saved["id"]},"framing":payload})
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertEqual(preview.json()["panels"],restored["context"]["framing"]["panels"])

    def test_framing_ownership_and_missing_equipment(self):
        saved = self.save_plan()
        response = self.request("/api/framing/preview","POST",json={"framing":{"ra":1,"dec":2}})
        self.assertEqual(response.status_code,422)
        self.uid = db.create_user("other","hash","salt")
        self.assertEqual(self.request(f"/api/plans/{saved['id']}/panels").status_code,404)
        self.assertEqual(self.request("/api/framing/preview","POST",json={"context":{"plan_id":saved["id"]},"framing":{"ra":1,"dec":2}}).status_code,404)

    def test_survey_cache_survives_network_failure_and_offline_misses_do_not_fetch(self):
        stream = io.BytesIO(); Image.new('RGB',(512,512),'#172f45').save(stream,format='JPEG')
        with patch.object(surveys,"CACHE_DIR",os.path.join(self.tmp.name,"cache")), \
                patch.object(surveys,"_download",return_value=stream.getvalue()) as download:
            first = self.request("/api/surveys/cutout?survey=dss2_color&ra=83.82&dec=-5.39&fov=4").json()
            self.assertTrue(first["ok"])
            self.assertFalse(first["cached"])
            self.assertEqual(download.call_args.args[0]["projection"],"STG")
            from astropy.wcs import WCS
            wcs = WCS(json.loads(download.call_args.args[0]["wcs"]))
            centre = wcs.pixel_to_world(255.5,255.5)
            top = wcs.pixel_to_world(255.5,511.5)
            east = wcs.pixel_to_world(-.5,255.5)
            self.assertAlmostEqual(centre.ra.deg,83.82,places=7)
            self.assertAlmostEqual(centre.separation(top).deg,2,places=7)
            self.assertAlmostEqual(centre.position_angle(east).deg,90,places=7)
            download.side_effect = AssertionError("must use cached images")
            second = self.request("/api/surveys/cutout?survey=dss2_color&ra=83.82&dec=-5.39&fov=3&cache_only=true").json()
            self.assertTrue(second["cached"])
            self.assertEqual(second["fov"],4)
            self.assertEqual(self.request(second["url"]).status_code,200)
            missing = self.request("/api/surveys/cutout?survey=dss2_color&ra=80&dec=-5&fov=3&cache_only=true").json()
            self.assertFalse(missing["ok"])

    def test_survey_failure_and_whitelist(self):
        with patch.object(surveys,"CACHE_DIR",os.path.join(self.tmp.name,"cache")), \
                patch.object(surveys,"_download",side_effect=ValueError("offline")):
            response = self.request("/api/surveys/cutout?survey=dss2_color&ra=80&dec=-5&fov=3")
            self.assertFalse(response.json()["ok"])
        self.assertEqual(self.request("/api/surveys/cutout?survey=unknown&ra=80&dec=-5&fov=3").status_code,422)
        self.assertEqual(self.request("/api/surveys/image/not-a-cache-key").status_code,404)

    def test_survey_full_cache_keeps_existing_files_and_skips_download(self):
        cache = os.path.join(self.tmp.name,"cache")
        os.makedirs(cache)
        for i in range(128):
            with open(os.path.join(cache,f"fixture{i}.jpg"),"wb") as stream:
                stream.write(b"fixture")
        with patch.object(surveys,"CACHE_DIR",cache), patch.object(surveys,"_download") as download:
            response = self.request("/api/surveys/cutout?survey=dss2_red&ra=1&dec=2&fov=3").json()
            self.assertFalse(response["ok"])
            download.assert_not_called()
        self.assertEqual(len(os.listdir(cache)),128)

    def test_comparison_rejects_foreign_missing_or_active_images(self):
        other = db.add_image(self.uid+1,"unused.png","other.png",1,1,1,"png","",{},{})
        self.assertEqual(self.request(f"/api/compare?left={self.iid}&right={other}").status_code,404)
        second = db.add_image(self.uid,"unused2.png","other.png",1,1,1,"png","",{},{})
        self.assertEqual(self.request(f"/api/compare?left={self.iid}&right={second}").status_code,422)
        db.create_job(self.iid)
        self.assertEqual(self.request(f"/api/compare?left={self.iid}&right={second}").status_code,409)

    def test_comparison_returns_evidence_and_preserves_old_result_after_failure(self):
        second = db.add_image(self.uid,"unused2.png","second.png",100,80,1,"png","",{},{})
        stats = {"n_stars":40,"evidence":evidence.measure([],np.zeros((80,100)),100,80)}
        db.save_result(self.iid,ok=True,method="fixture",stats_json=stats,report_json={"metrics":{"fwhm_px":2.5}})
        db.save_result(second,ok=True,method="legacy",stats_json={"n_stars":40})
        job = db.create_job(self.iid)
        db.update_job(job["id"],state="error",error="fixture failure")
        response = self.request(f"/api/compare?left={self.iid}&right={second}")
        self.assertEqual(response.status_code,200,response.text)
        a,b = response.json()["items"]
        self.assertEqual(a["report"]["metrics"]["fwhm_px"],2.5)
        self.assertTrue(a["previous_result"])
        self.assertEqual(a["evidence"]["width"],100)
        self.assertNotIn("evidence",a["stats"])
        self.assertIsNone(b["evidence"])
        self.assertFalse(response.json()["comparison"]["comparable"])

    def test_upload_uses_canonical_panel_and_rejects_missing_selection_before_writes(self):
        saved = self.save_plan(context={"equipment_id":self.rig()["id"]})
        frame = {"ra":83.82,"dec":-5.39,"rows":2,"cols":2,"rotation_deg":25}
        saved = self.request(f"/api/plans/{saved['id']}","PUT",json={"framing":frame}).json()
        image = io.BytesIO(); Image.new("RGB",(32,32)).save(image,format="PNG")
        before = len(db.q("SELECT id FROM images"))
        with patch.object(main,"UPLOAD_DIR",self.tmp.name), patch.object(main,"_job",return_value=99) as launch:
            response = self.request("/api/upload","POST",files={"file":("sky.png",image.getvalue(),"image/png")},
                                    data={"context":json.dumps({"plan_id":saved["id"]})})
            self.assertEqual(response.status_code,422)
            self.assertEqual(len(db.q("SELECT id FROM images")),before)
            response = self.request("/api/upload","POST",files={"file":("sky.png",image.getvalue(),"image/png")},
                                    data={"context":json.dumps({"plan_id":saved["id"],"panel_index":3}),"ra":"1","dec":"2"})
        self.assertEqual(response.status_code,200,response.text)
        selected = saved["context"]["framing"]["panels"][2]
        hint = launch.call_args.kwargs["hint"]
        self.assertEqual((hint["ra"],hint["dec"]),(selected["ra"],selected["dec"]))
        snapshot = json.loads(db.image_row(response.json()["image_id"])["context_json"])
        self.assertEqual(snapshot["panel"],selected)

    def test_survey_download_rejects_invalid_images_and_uses_mirror(self):
        import httpx
        jpeg = io.BytesIO(); Image.new("RGB",(512,512)).save(jpeg,format="JPEG")
        class Stream:
            def __init__(self,body): self.body = body
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def raise_for_status(self): pass
            def iter_bytes(self): return iter([self.body])
        with patch.object(httpx.Client,"stream",side_effect=[Stream(b"not an image"),Stream(jpeg.getvalue())]) as request:
            self.assertEqual(surveys._download({}),jpeg.getvalue())
            self.assertEqual(request.call_count,2)
        with patch.object(httpx.Client,"stream",side_effect=lambda *a,**k:Stream(b"invalid")):
            with self.assertRaises(ValueError): surveys._download({})
        with patch.object(surveys,"MAX_BYTES",10), patch.object(httpx.Client,"stream",side_effect=lambda *a,**k:Stream(jpeg.getvalue())):
            with self.assertRaises(ValueError): surveys._download({})


class FrontendChecks(unittest.TestCase):
    setUp = phase1.FrontendChecks.setUp
    run_js = phase1.FrontendChecks.run_js

    def sky(self):
        with open(os.path.join(ROOT,"app","static","skymap.js"),encoding="utf-8") as file:
            self.ctx.eval(file.read())
        self.ctx.eval("SkyMap.init({els:{canvas:CANVAS,readout:READOUT}}); requestAnimationFrame = cb => { cb(); return 0; };")

    def test_restore_framing_and_upload_panel_selection(self):
        self.sky()
        frame = framing.build({"ra":83.82,"dec":-5.39,"rows":2,"cols":2,"rotation_deg":32,"view_fov":4},
                              {"fov_w_deg":1.2,"fov_h_deg":.8})
        self.ctx.eval("var frame = "+json.dumps(frame)+"; S.activeCapture = {plan_id:9,framing:frame}; showSavedFraming(frame);")
        self.assertEqual(self.ctx.eval("SkyMap.state.framing.panels.length"),4)
        self.assertEqual(self.ctx.eval("SkyMap.state.fov"),4)
        self.assertEqual(self.ctx.eval("$('#frmAngle').value"),32)
        self.ctx.eval("$('#capturePanel').value = '3'; selectCapturePanel();")
        self.assertEqual(self.ctx.eval("S.activeCapture.panel.index"),3)
        self.assertEqual(self.ctx.eval("capturePayload().panel_index"),3)
        self.assertAlmostEqual(float(self.ctx.eval("$('#fRa').value")),frame["panels"][2]["ra"],places=5)
        self.ctx.eval("$('#capturePanel').value = ''; selectCapturePanel();")
        self.assertIsNone(self.ctx.eval("S.activeCapture.panel || null"))
        for dec in (89.8,90,-90):
            frame = framing.build({"ra":0,"dec":dec},{"fov_w_deg":.05,"fov_h_deg":.03})
            self.ctx.eval("showSavedFraming("+json.dumps(frame)+");")
            self.assertEqual(self.ctx.eval("SkyMap.state.dec"),dec)
            self.assertGreaterEqual(self.ctx.eval("SkyMap.state.fov"),.2)

    def test_late_framing_preview_cannot_replace_edited_parameters(self):
        self.run_js("""
            var deliver;
            api = () => new Promise(resolve => {deliver = resolve;});
            previewFraming().then(value => {outcome = value;}).catch(e => {failure = String(e);});
            ++S.frameRequest;
            deliver({});
        """)
        self.assertIsNone(self.ctx.eval("S.framingPreview"))

    def test_save_updates_plan_picker_without_restoring_an_old_frame(self):
        frame = framing.build({"ra":83.82,"dec":-5.39,"rotation_deg":40},{"fov_w_deg":1,"fov_h_deg":.7})
        self.ctx.eval("var frame = "+json.dumps(frame)+";")
        self.run_js("""
            S.framingPreview=frame; S.frameDirty=false;
            S.framingPlans=[{id:7,context:{}}]; $('#frmPlan').value='7';
            var SkyMap={state:{fov:4}};
            showSavedFraming=__noop; loadSavedPlans=async () => {};
            api=async () => ({id:7,context:{framing:frame}});
            saveFraming().catch(e => {failure=String(e);});
        """)
        self.assertEqual(self.ctx.eval("S.framingPlans[0].context.framing.rotation_deg"),40)

    def test_survey_projection_matches_astropy_and_falls_back_without_hiding_chart(self):
        from astropy.wcs import WCS
        self.sky()
        self.ctx.eval("SkyMap.goTo(359.8,80,4); SkyMap.setSurvey('dss2_red',true);")
        self.run_js("")
        view = json.loads(self.ctx.eval("JSON.stringify(SkyMap.__probe.surveyView())"))
        rect = json.loads(self.ctx.eval("JSON.stringify(SkyMap.__probe.surveyPlacement({fov:"+str(view["fov"])+"}))"))
        self.assertAlmostEqual(rect[2],1200,places=7)
        extent = 4*np.tan(np.radians(view["fov"])/4)*180/np.pi
        wcs = WCS({"NAXIS1":512,"NAXIS2":512,"CRPIX1":256.5,"CRPIX2":256.5,"CRVAL1":359.8,"CRVAL2":80,
                   "CDELT1":-extent/512,"CDELT2":extent/512,"CTYPE1":"RA---STG","CTYPE2":"DEC--STG"})
        for x,y in ((-.5,-.5),(255.5,511.5),(511.5,100)):
            world = wcs.pixel_to_world(x,y)
            point = json.loads(self.ctx.eval(f"JSON.stringify(SkyMap.__probe.screenOf({world.ra.deg},{world.dec.deg}))"))
            self.assertAlmostEqual(point[0],rect[0]+(x+.5)*rect[2]/512,places=6)
            self.assertAlmostEqual(point[1],rect[1]+(511.5-y)*rect[3]/512,places=6)
        self.run_js("""
            var notices = [];
            SkyMap.onSurvey = text => notices.push(text);
            fetch = async url => {requests.push(url); return {ok:true,json:async () => ({ok:false,message:'无缓存，保留本地星图'})};};
            SkyMap.__probe.loadSurvey().then(() => {outcome = true;}).catch(e => {failure = String(e);});
        """)
        self.assertIn("保留本地星图",self.ctx.eval("notices[notices.length-1]"))
        self.assertTrue(self.ctx.eval("requests.some(r => r.includes('cache_only=true'))"))
        self.assertTrue(self.ctx.eval("SkyMap.data.stars.n > 0"))

    def test_comparison_displays_missing_evidence_and_ignores_late_response(self):
        self.ctx.eval("$('#compareArea').scrollIntoView = __noop; S.compareIds = [1,2];")
        response = {"comparison":{"comparable":False,"notes":["设备参数不同"]},"items":[
            {"basename":"A <sky>","context":{},"report":{"metrics":{"fwhm_px":2.5}},"thumb_url":"/media/thumb/1"},
            {"basename":"B","context":{},"report":{},"thumb_url":"/media/thumb/2"}]}
        self.ctx.eval("var response = "+json.dumps(response)+"; api = async () => response;")
        self.run_js("comparePhotos().catch(e => {failure=String(e);});")
        html = self.ctx.eval("$('#compareArea').innerHTML")
        self.assertIn("2.50 px",html)
        self.assertIn("旧结果尚未保存采样证据",html)
        self.assertIn("A &lt;sky&gt;",html)
        self.run_js("""
            var deliver;
            api = () => new Promise(resolve => {deliver = resolve;});
            comparePhotos().catch(e => {failure=String(e);});
            ++S.compareRequest; $('#compareArea').innerHTML='cleared'; deliver(response);
        """)
        self.assertEqual(self.ctx.eval("$('#compareArea').innerHTML"),"cleared")


class EvidenceChecks(unittest.TestCase):
    def test_sample_positions_cell_counts_and_histogram(self):
        dets = [Detection(10,10,10,1,20,2,1.1,30,1),Detection(90,90,8,1,20,4,1.2,40,1)]
        bg = np.tile(np.linspace(0,1,100),(100,1))
        result = evidence.measure(dets,bg,100,100,.5)
        self.assertEqual(result["measured_stars"],2)
        self.assertEqual(result["samples"][0]["x"],10)
        self.assertEqual(sum(c["n"] for c in result["cells"]),2)
        self.assertEqual(sum(result["histogram"]["counts"]),2)
        self.assertLess(result["cells"][0]["background"],result["cells"][2]["background"])
        self.assertEqual(result["detection_scale"],.5)

    def test_invalid_measurements_and_empty_image(self):
        bad = Detection(10,10,1,1,10,float('nan'),1,0,1)
        result = evidence.measure([bad],np.zeros((10,10)),100,100)
        self.assertEqual(result["samples"],[])
        self.assertEqual(result["histogram"]["counts"],[])
        json.dumps(result,allow_nan=False)

    def test_comparison_requires_physical_device_and_sampling_information(self):
        image = {"context":{"equipment":{"focal":250,"sensor":[5.6,3.2],"pixel":2.9,"aperture":50}},
                 "wcs":{"scale_arcsec":2.4},"stats":{"n_stars":40},
                 "evidence":{"width":100,"height":80,"detection_scale":1}}
        self.assertTrue(evidence.comparison([image,image])["comparable"])
        other = {**image,"wcs":{"scale_arcsec":4}}
        self.assertFalse(evidence.comparison([image,other])["comparable"])
        other = {**image,"context":{"equipment":{"label":"same name"}}}
        self.assertFalse(evidence.comparison([image,other])["same_device"])


if __name__ == '__main__':
    unittest.main(verbosity=2)
