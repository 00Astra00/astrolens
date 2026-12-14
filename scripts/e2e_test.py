"""End-to-end HTTP test against a running AstroLens server."""
from __future__ import annotations

import json
import os
import sys
import time

import httpx

BASE = os.environ.get("ASTROLENS_URL", "http://127.0.0.1:8765")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG = os.path.join(ROOT, "data", "test", "synthetic.png")


def jprint(title, obj):
    print("\n--- %s ---" % title)
    print(json.dumps(obj, ensure_ascii=False, indent=1)[:2600])


def main() -> int:
    if not os.path.exists(IMG):
        print("missing test image:", IMG)
        return 2

    cli = httpx.Client(base_url=BASE, timeout=120.0, trust_env=False)
    st = cli.get("/api/state").json()
    print("site:", st["site_name"], "| needs_setup:", st["needs_setup"],
          "| users:", st["users"], "| catalog:", st["catalog_ready"])

    user, pw = "admin", "astrolens123"
    if st["needs_setup"]:
        r = cli.post("/api/setup", json={"username": user, "password": pw,
                                         "display_name": "站长"})
        print("setup:", r.status_code, r.text[:200])
    else:
        r = cli.post("/api/login", json={"username": user, "password": pw})
        print("login:", r.status_code, r.text[:200])
    st = cli.get("/api/state").json()
    print("logged in as:", st["user"])

    print("\n--- upload ---")
    t0 = time.time()
    with open(IMG, "rb") as f:
        files = {"file": (os.path.basename(IMG), f, "image/png")}
        data = {"target": os.environ.get("ASTROLENS_TARGET", "M42"),
                "ra": "", "dec": "", "fov": "", "fov_mode": "auto",
                "autostart": "1"}
        up = cli.post("/api/upload", files=files, data=data).json()
    jprint("upload", up)
    iid = up["image_id"]

    print("\n--- polling ---")
    state = None
    for _ in range(120):
        time.sleep(3)
        state = cli.get(f"/api/job/{iid}").json()
        print("  state=%s has_result=%s  (%.0fs)" % (state.get("state"),
                                                     state.get("has_result"),
                                                     time.time() - t0))
        if state.get("state") in ("done", "error") or state.get("has_result"):
            break
    jprint("job", state or {})

    res = cli.get(f"/api/result/{iid}").json()
    print("\n--- result ---")
    print("ok:", res.get("ok"), "| method:", res.get("method"))
    print("message:", res.get("message"))
    print("rms:", res.get("rms_arcsec"), "| matched:", res.get("n_matched"))
    print("elapsed:", res.get("elapsed_s"), "s")
    if res.get("wcs"):
        print("center:", res["wcs"].get("center"), "scale:", res["wcs"].get("scale_arcsec"))
    print("fov:", res.get("fov"))
    objs = res.get("objects") or []
    print("objects:", len(objs))
    for o in objs[:12]:
        print("   %-10s %-8s mag=%s  %s" % (o.get("label"), o.get("type_zh"),
                                            o.get("mag"), o.get("name_zh") or o.get("common", "")[:24]))
    rep = res.get("report") or {}
    print("quality score:", rep.get("score"), rep.get("grade"),
          "| findings:", len(rep.get("findings") or []))
    for f in (rep.get("findings") or [])[:6]:
        print("   [%s] %s - %s" % (f["severity"], f["title"], (f["detail"] or "")[:70]))
    ex = res.get("explanation") or {}
    print("headline:", (ex.get("headline") or "")[:220])

    print("\n--- media ---")
    for kind in ("thumb", "annotated", "original"):
        try:
            r = cli.get(f"/media/{kind}/{iid}")
            print("  %-10s %s  %d bytes  %s" % (kind, r.status_code, len(r.content),
                                                r.headers.get("content-type")))
            if kind == "annotated" and r.status_code == 200:
                out = os.path.join(ROOT, "data", "test", "annotated_out.jpg")
                with open(out, "wb") as f:
                    f.write(r.content)
                print("   saved ->", out)
        except Exception as e:  # noqa: BLE001
            print("  %-10s FAILED %s" % (kind, e))

    print("\n--- plan ---")
    try:
        p = cli.get("/api/plan?lat=39.9042&lon=116.4074&bortle=8").json()
        print("moon:", p["moon"]["phase"], p["moon"]["illum"], "%")
        print("night:", p["night"], "dark:", p["dark_window"])
        print("candidates:", p["total_candidates"])
        for t in p["targets"][:8]:
            print("   %-9s %-8s alt=%5.1f best=%s  moon_sep=%5.1f score=%s" %
                  (t["label"], t["type_zh"], t["max_alt"], t["best_time"],
                   t["moon_sep"], t["score"]))
    except Exception as e:  # noqa: BLE001
        print("plan FAILED:", e)

    print("\n--- messier ---")
    try:
        m = cli.get("/api/messier").json()
        print("captured:", m["captured"], "/", m["total"])
    except Exception as e:  # noqa: BLE001
        print("messier FAILED:", e)

    print("\n--- gallery ---")
    g = cli.get("/api/gallery").json()
    print("images:", len(g["images"]))
    for i in g["images"][:3]:
        print("   #%s %s ok=%s targets=%s" % (i["id"], i["basename"], i["ok"], i["targets"]))

    print("\n--- nightplan / StarWhisper ---")
    sw_status = cli.get("/api/starwhisper/status").json()
    print("skill pack:", "found" if sw_status.get("available") else "not found",
          "| engine:", sw_status.get("engine"), "|", sw_status.get("root", ""))
    cfg = {"inherit": False, "time_windows": {"night": 6.0},
           "constraints": {"d_moon": 30.0}, "filters": ["L"],
           "exposure": {"count": 20, "time": 30.0, "wait": 0.0}}
    nb = cli.post("/api/nightplan/budget",
                  json={"config": cfg, "slew_seconds": 60}).json()
    bud = nb.get("budget") or {}
    print("budget engine:", nb.get("engine"), "|", nb.get("engine_note"))
    print("  per target: %s min | fits: %s | window: %s h | problems: %s"
          % (bud.get("minutes_per_target"), bud.get("targets_that_fit"),
             bud.get("total_window_hours"), len(nb.get("problems") or [])))
    lint = cli.post("/api/nightplan/lint", json={
        "targets": [{"name": "M42", "ra": 83.82, "dec": -5.39},
                    {"name": "M42", "ra": 83.82, "dec": -5.39},
                    {"name": "bad", "ra": 999.0, "dec": 12.0}],
        "config": cfg, "slew_seconds": 60}).json()
    n_err = len(lint.get("errors") or [])
    print("lint engine:", lint.get("engine"), "| errors:", n_err, "|", lint.get("verdict"))
    for e in (lint.get("errors") or []):
        print("   [%s] %s" % (e.get("row"), e.get("message")))
    # both engines must reach the same verdict: the duplicate and the
    # out-of-range RA are errors whichever one ran
    plan_ok = (nb.get("engine") in ("starwhisper", "builtin")
               and 30 <= float(bud.get("targets_that_fit") or 0) <= 34
               and n_err == 2)

    print("\n--- observations ---")
    r = cli.post("/api/observations", json={
        "title": "自检记录", "object_label": "M42", "observed_at": "2026-09-10",
        "location": "测试地点", "instrument": "合成图像", "notes": "e2e test"}).json()
    print("add:", r)
    obs = cli.get("/api/observations").json()
    print("count:", len(obs["items"]))
    if r.get("id"):                       # clean up after ourselves
        cli.delete(f"/api/observations/{r['id']}")
        print("removed the test entry; count now:",
              len(cli.get("/api/observations").json()["items"]))

    print("\n--- place lookup (for the site picker) ---")
    geo = cli.get("/api/geo/search", params={"q": "广州", "limit": 3}).json()
    print("source:", geo.get("source"), "| ok:", geo.get("ok"),
          "| items:", len(geo.get("items") or []))
    for it in (geo.get("items") or [])[:3]:
        print("   %-28s %s, %s  %s" % (it["label"], it["lat"], it["lon"], it["timezone"]))
    geo_ok = bool(geo.get("ok") and geo.get("items"))
    if geo_ok:
        g0 = geo["items"][0]
        geo_ok = 20 <= g0["lat"] <= 26 and 110 <= g0["lon"] <= 116
    empty = cli.get("/api/geo/search", params={"q": ""}).json()
    print("empty query ->", len(empty.get("items") or []), "items,",
          len(empty.get("popular") or []), "quick picks")

    print("\n--- gallery card fields ---")
    gl = cli.get("/api/gallery").json()["images"]
    cards_ok = bool(gl) and all(
        k in gl[0] for k in ("uploaded_at", "shot_at", "score", "targets", "thumb"))
    print("images:", len(gl), "| card fields present:", cards_ok)
    if gl:
        g0 = gl[0]
        print("   newest: #%s %s uploaded=%s shot=%s score=%s"
              % (g0["id"], g0["basename"], g0["uploaded_at"], g0["shot_at"], g0["score"]))

    # Deleting is a user-facing feature now, so it gets exercised - on the image
    # this run uploaded, never on anything older. Leaves the library as it found
    # it instead of accumulating one test frame per run.
    print("\n--- delete round trip ---")
    before = len(gl)
    d = cli.delete(f"/api/image/{iid}")
    after = cli.get("/api/gallery").json()["images"]
    gone = all(x["id"] != iid for x in after)
    print("delete #%s -> %s | library %d -> %d | gone: %s"
          % (iid, d.status_code, before, len(after), gone))
    media_after = cli.get(f"/media/original/{iid}")
    print("media after delete ->", media_after.status_code)
    del_ok = d.status_code == 200 and gone and len(after) == before - 1 \
        and media_after.status_code in (403, 404)

    print("\nE2E DONE")
    return 0 if (res.get("ok") and plan_ok and geo_ok and cards_ok and del_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
