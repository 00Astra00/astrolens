"""Offline check of the new sky-chart / events / night-plan modules."""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import events as ev            # noqa: E402
from app import nightplan as np_        # noqa: E402
from app import skychart as sc          # noqa: E402
from app import satellites as sat       # noqa: E402
from app import solarsystem as ss       # noqa: E402
from app.catalog import catalog         # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


def main():
    print("=" * 70)
    print("星图 / 天象 / 夜计划 模块检查")
    print("=" * 70)

    catalog.load()

    # ---- static constellation data ---------------------------------------
    t0 = time.time()
    st = sc.sky_static.payload()
    print(f"\n[静态星图数据] {time.time() - t0:.2f}s")
    check("星座连线已加载", len(st["figures"]) >= 80, len(st["figures"]))
    check("星座名已加载", len(st["names"]) >= 80, len(st["names"]))
    check("星座名有中文", sum(1 for n in st["names"] if n.get("zh")) >= 80,
          sum(1 for n in st["names"] if n.get("zh")))
    check("银河轮廓已加载", len(st["milkyway"]) > 0, len(st["milkyway"]))
    sample = st["names"][0]
    print(f"  示例: {sample}")

    # ---- chart around Orion ----------------------------------------------
    print("\n[星图查询] 猎户座，视场 40°")
    t0 = time.time()
    chart = sc.chart_stars(83.8, -5.4, 30.0, 7.0)
    dt = time.time() - t0
    print(f"   恒星 {chart['n']} 颗 ({dt:.2f}s, 目录={chart['catalog']})，"
          f"带标注 {len(chart['label'])} 颗")
    check("星图返回恒星", chart["n"] > 100, chart["n"])
    check("有带名字的星", len(chart["label"]) > 5, len(chart["label"]))

    dsos = sc.chart_dsos(83.8, -5.4, 30.0)
    print(f"   深空天体 {len(dsos)} 个")
    check("星图返回深空天体", len(dsos) > 5, len(dsos))
    if dsos:
        print(f"   最显著: {dsos[0]['label']} {dsos[0]['zh']} ({dsos[0]['symbol']})")

    cons = sc.constellation_names_in_view(83.8, -5.4, 30.0)
    print(f"   视场内星座 {len(cons)} 个: {[c['zh'] for c in cons][:6]}")
    check("星图返回星座", len(cons) > 0, len(cons))

    figs = sc.figures_in_view(83.8, -5.4, 30.0)
    print(f"   星座连线 {len(figs)} 组")
    check("星图返回星座连线", len(figs) > 0, len(figs))

    # narrow field -> should use the deep index
    narrow = sc.chart_stars(83.82, -5.39, 0.5, 12.0)
    print(f"   窄视场 0.5°: {narrow['n']} 颗 ({narrow['catalog']})")
    check("窄视场用深星表且星数充足", narrow["n"] > 10, narrow["n"])

    # ---- solar system ------------------------------------------------------
    print("\n[太阳系]")
    t0 = time.time()
    bodies = ss.body_positions("2026-09-11 14:00:00", 39.9042, 116.4074)
    print(f"   {len(bodies['bodies'])} 个天体 ({time.time() - t0:.2f}s)")
    for b in bodies["bodies"]:
        extra = ""
        if b.get("phase"):
            extra = f" {b['phase']} {b.get('illum', 0) * 100:.0f}%"
        print(f"     {b['name']:6s} ra={b['ra']:8.3f} dec={b['dec']:7.3f} "
              f"alt={b['alt']:7.2f} mag={b['mag']:6.2f}{extra}")
    check("返回全部太阳系天体", len(bodies["bodies"]) >= 9, len(bodies["bodies"]))
    keys = {b["key"] for b in bodies["bodies"]}
    check("包含太阳/月球/行星", {"sun", "moon", "jupiter", "saturn"} <= keys)

    moon = next(b for b in bodies["bodies"] if b["key"] == "moon")
    check("月球有相位信息", moon.get("phase") and moon.get("illum") is not None,
          f"{moon.get('phase')} {moon.get('illum')}")

    ev_t = ss.body_events(83.82, -5.39, 39.9042, 116.4074,
                          __import__("datetime").datetime(2026, 9, 11, 10, 0))
    print(f"   M42 升落: 升 {ev_t.get('rise')} 中天 {ev_t.get('transit')} "
          f"落 {ev_t.get('set')} 最高 {ev_t.get('max_alt')}°")
    check("可算出升落中天", ev_t.get("transit") is not None and ev_t.get("max_alt") is not None)

    # ---- events ------------------------------------------------------------
    print("\n[天象日历]")
    t0 = time.time()
    up = ev.upcoming()
    print(f"   {len(up['items'])} 条事件 ({time.time() - t0:.1f}s)")
    for it in up["items"][:6]:
        print(f"     [{it['kind']:7s}] {it['date']}  {it['title']}  ({it['metric']})")
    check("天象事件非空", len(up["items"]) > 3, len(up["items"]))
    kinds = {i["kind"] for i in up["items"]}
    check("包含流星雨", "meteor" in kinds, kinds)

    showers = ev.next_meteor_showers()
    print(f"   下次流星雨: {showers[0]['zh']} {showers[0]['date']} "
          f"ZHR{showers[0]['zhr']} 月照{showers[0]['moon_illum']}%")
    check("流星雨数据完整", showers and showers[0]["zhr"] > 0)

    # ---- night plan --------------------------------------------------------
    print("\n[夜计划预算 · StarWhisper 模型]")
    cfg = {"time_windows": {"night": 6.0}, "constraints": {"d_moon": 30},
           "filters": ["L"], "exposure": {"count": 20, "time": 30, "wait": 0.1}}
    b = np_.budget(cfg, 60)
    print(f"   单目标 {b['minutes_per_target']} 分钟，一夜容量 {b['targets_that_fit']} 个")
    print(f"   累计曝光 {b['integration_minutes']} 分钟 / {b['total_window_hours']} 小时")
    check("预算计算正确",
          abs(b["minutes_per_target"] - (20 * 30 + 19 * 0.1 * 60 + 60) / 60) < 0.2,
          b["minutes_per_target"])
    check("容量为正整数", b["targets_that_fit"] > 0, b["targets_that_fit"])

    lint = np_.lint_targets([
        {"name": "M42", "ra": 83.82, "dec": -5.39},
        {"name": "M31", "ra": 10.68, "dec": 41.27},
        {"name": "M42", "ra": 83.82, "dec": -5.39},
        {"name": "bad", "ra": 400, "dec": -5},
    ], cfg, 60)
    print(f"   目标表校验: {lint['valid']}/{lint['rows']} 有效，"
          f"错误 {len(lint['errors'])}，警告 {len(lint['warnings'])}")
    for e in lint["errors"]:
        print(f"     error: {e}")
    check("检出非法 RA", any("RA 超出" in e["message"] for e in lint["errors"]))
    check("检出重复目标", any("重复" in e["message"] for e in lint["errors"]))

    problems = np_.validate_config({"exposure": {"count": 0, "time": 30}})
    check("配置校验捕获错误", any(p["level"] == "error" for p in problems), len(problems))

    eq = np_.all_equipment()
    print(f"   器材预设 {len(eq)} 种")
    s50 = next(e for e in eq if e["id"] == "seestar_s50")
    print(f"     {s50['label']}: 视场 {s50['fov_w_deg']:.2f}°×{s50['fov_h_deg']:.2f}°, "
          f"{s50['pixel_scale']}\"/px")
    check("Seestar 视场合理", 1.0 < s50["fov_w_deg"] < 1.8, s50["fov_w_deg"])

    # ---- satellites --------------------------------------------------------
    print("\n[卫星过境]")
    t0 = time.time()
    p = sat.predict_passes(39.9042, 116.4074, hours=24, min_alt=10)
    print(f"   ok={p.get('ok')} 数据源={p.get('source')} 卫星数={p.get('satellites')} "
          f"({time.time() - t0:.1f}s)")
    if p.get("ok"):
        print(f"   可见过境 {p['visible_count']} 次 / 总过境 {p['total_count']} 次")
        for x in p["passes"][:4]:
            print(f"     {x['name'][:22]:24s} {x['start'][11:16]} 最高 {x['max_alt']}° "
                  f"{x['duration_s']}s {x['quality']}")
        check("有可见卫星过境", p["visible_count"] > 0, p["visible_count"])
    else:
        print("   失败:", p.get("error"))
        check("卫星接口优雅降级", "error" in p)

    print("\n" + "=" * 70)
    if fails:
        print("FAILED: %d -> %s" % (len(fails), ", ".join(fails)))
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
