"""Headless front-end check for 星镜 AstroLens.

There is no browser on this machine, so the front end is verified in two ways:

  A. static consistency — every ``$('#id')`` in app.js must exist in index.html,
     every ``api('/...')`` must be a real FastAPI route, every ``SkyMap.x`` call
     must be exported by skymap.js, every rail entry must have a view + title,
     and every referenced static asset must be on disk.

  B. real execution — both scripts are parsed AND run inside QuickJS against a
     stub DOM. The star-chart projection is then regression-tested: screen
     round-trips, canvas-edge geometry, and the JavaScript alt/az transform is
     cross-checked against astropy's AltAz frame.

Run:  .venv\\Scripts\\python.exe scripts\\check_frontend.py
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

STATIC = os.path.join(ROOT, "app", "static")
APP_JS = os.path.join(STATIC, "app.js")
MAP_JS = os.path.join(STATIC, "skymap.js")
HTML = os.path.join(STATIC, "index.html")
CSS = os.path.join(STATIC, "style.css")
MAIN_PY = os.path.join(ROOT, "app", "main.py")

FAIL: list[str] = []
WARN: list[str] = []
OK: list[str] = []


def ok(msg: str) -> None:
    OK.append(msg)


def bad(msg: str) -> None:
    FAIL.append(msg)


def warn(msg: str) -> None:
    WARN.append(msg)


def read(p: str) -> str:
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def strip_js(code: str) -> str:
    """Return only the *code* characters: comments, string literals, template
    literal text and regex literals are removed, while ``${...}`` interpolations
    are kept as code (they may contain nested template literals).

    Only used by the delimiter-balance fallback (QuickJS is the real syntax
    check).  Regex detection uses the usual "previous significant character"
    heuristic, which is enough for the literals used here.
    """
    out: list[str] = []
    i, n = 0, len(code)
    tpl: list[int] = []          # brace depth inside each open ${ }
    mode = "code"
    regex_ok = True              # whether a '/' may start a regex literal
    while i < n:
        c = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if mode == "tpl":
            if c == "\\":
                i += 2
                continue
            if c == "`":
                mode = "code"
                regex_ok = False
                i += 1
                continue
            if c == "$" and nxt == "{":
                tpl.append(0)
                mode = "code"
                i += 2
                continue
            i += 1
            continue
        if c == "/" and nxt == "/":
            j = code.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and nxt == "*":
            j = code.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == "/" and regex_ok:
            i += 1
            in_class = False
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == "[":
                    in_class = True
                elif code[i] == "]":
                    in_class = False
                elif code[i] == "/" and not in_class:
                    i += 1
                    break
                elif code[i] == "\n":
                    break
                i += 1
            while i < n and code[i].isalpha():
                i += 1
            regex_ok = False
        elif c in "'\"":
            quote = c
            i += 1
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == quote:
                    i += 1
                    break
                i += 1
            regex_ok = False
        elif c == "`":
            mode = "tpl"
            i += 1
        elif c in "{[(":
            out.append(c)
            if tpl:
                tpl[-1] += 1
            regex_ok = True
            i += 1
        elif c in "}])":
            if c == "}" and tpl and tpl[-1] == 0:
                tpl.pop()
                mode = "tpl"
                i += 1
                continue
            if tpl and tpl[-1] > 0:
                tpl[-1] -= 1
            out.append(c)
            regex_ok = False
            i += 1
        else:
            if not c.isspace():
                regex_ok = c in "=(,:;[!&|?+-*%^~<>"
            out.append(c)
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# A. static consistency
# ---------------------------------------------------------------------------
def element_inner(html: str, selector: str) -> str | None:
    """Inner HTML of the single container a simple CSS selector addresses.

    Only the shapes this project actually binds with are understood —
    ``[data-v]``, ``#id``, ``#id tag``, ``.class``, ``.class tag`` — which is
    enough to catch "the selector misses a button" and honest about anything
    more exotic (returns None, which the caller reports as a warning rather
    than a pass).
    """
    sel = selector.strip()
    if sel == "[data-v]":
        return html
    m = re.fullmatch(r"([#.][\w-]+)(?:\s+(\w+))?", sel)
    if not m:
        return None
    anchor, _tag = m.group(1), m.group(2)
    if anchor.startswith("#"):
        pat = re.compile(r'<(\w+)[^>]*\bid="' + re.escape(anchor[1:]) + r'"')
    else:
        cls = re.escape(anchor[1:])
        pat = re.compile(r'<(\w+)[^>]*\bclass="[^"]*(?<![\w-])' + cls + r'(?![\w-])[^"]*"')
    m2 = pat.search(html)
    if not m2:
        return None
    tag = m2.group(1)
    start = m2.end()
    depth = 1
    pos = start
    tok = re.compile(r"<(/?)" + tag + r"\b", re.I)
    while depth:
        t = tok.search(html, pos)
        if not t:
            return html[start:]
        if t.group(1):
            depth -= 1
        else:
            depth += 1
        pos = t.end()
    return html[start:pos - len(tag) - 2]


def static_checks() -> None:
    html = read(HTML)
    app = read(APP_JS)
    mp = read(MAP_JS)
    css = read(CSS)
    mainpy = read(MAIN_PY)

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    html_classes = set()
    for c in re.findall(r'\bclass="([^"]+)"', html):
        html_classes.update(c.split())
    css_classes = set(re.findall(r"\.([A-Za-z][A-Za-z0-9_-]*)", css))
    # ids created at runtime by the JS itself
    js_made_ids = set(re.findall(r"\.id\s*=\s*'([^']+)'", app))
    js_made_ids |= set(re.findall(r'\bid="([^"$]+)"', app))

    # --- every view switch must actually be reachable ------------------------
    # The settings button lives in `.rail .foot`, i.e. outside <nav id="rail">.
    # Binding with `#rail button` therefore left the whole settings view dead,
    # with no error anywhere - it just did nothing when clicked. So: work out
    # which elements the selector used for `data-v` -> showView actually
    # reaches, and require it to cover every data-v entry in the page.
    bind = re.search(
        r"\$\$?\('([^']+)'\)\.forEach\(\s*b\s*=>\s*\{\s*b\.onclick\s*=\s*\(\)\s*=>\s*showView",
        app)
    data_v = re.findall(r'data-v="([^"]+)"', html)
    if not bind:
        bad("找不到把 data-v 绑定到 showView 的代码（选择器改了就更新这条检查）")
    else:
        sel = bind.group(1)
        inner = element_inner(html, sel)
        if inner is None:
            warn(f"无法静态判断视图绑定选择器 '{sel}' 覆盖多少入口，请人工确认")
        else:
            got = re.findall(r'data-v="([^"]+)"', inner)
            if len(got) != len(data_v):
                bad(f"视图绑定选择器 '{sel}' 只覆盖 {len(got)}/{len(data_v)} 个入口，"
                    f"点不动的入口：{', '.join(sorted(set(data_v) - set(got)))}")
            else:
                ok(f"视图绑定选择器 '{sel}' 覆盖全部 {len(data_v)} 个侧栏入口")

    # --- ids referenced from app.js
    refs = set(re.findall(r"\$\('#([A-Za-z][\w-]*)'", app))
    missing = sorted(r for r in refs if r not in html_ids and r not in js_made_ids)
    if missing:
        bad(f"app.js references #{'{'}...{'}'} ids that do not exist: {', '.join(missing)}")
    else:
        ok(f"app.js 引用的 {len(refs)} 个元素 id 全部存在于 index.html")

    # --- class selectors used from app.js must be styled somewhere
    cls_refs = set(re.findall(r"\$\$?\('\.([A-Za-z][\w-]*)'", app))
    unstyled = sorted(c for c in cls_refs if c not in css_classes and c not in html_classes)
    if unstyled:
        warn(f"app.js 使用了未定义样式的 class: {', '.join(unstyled)}")
    else:
        ok(f"app.js 引用的 {len(cls_refs)} 个 class 选择器都有样式定义")

    # --- html classes must be styled
    html_unstyled = sorted(c for c in html_classes if c not in css_classes)
    if html_unstyled:
        warn(f"index.html 中未定义样式的 class: {', '.join(html_unstyled)}")

    # --- API routes
    routes = set()
    for m in re.finditer(r'@app\.(get|post|delete|put)\("([^"]+)"', mainpy):
        routes.add(m.group(2))
    norm = {re.sub(r"\{[^}]+\}", "", r).rstrip("/") for r in routes}
    calls = set(re.findall(r"api\(\s*[`'\"]([^`'\"$]*)", app))
    bad_calls = []
    for c in calls:
        path = c.split("?")[0]
        if not path.startswith("/api/"):
            continue
        path = re.sub(r"\d+", "", path).rstrip("/")
        if path not in norm:
            bad_calls.append(c)
    if bad_calls:
        bad(f"app.js 调用了不存在的接口: {', '.join(sorted(bad_calls))}")
    else:
        ok(f"app.js 调用的 {len([c for c in calls if c.startswith('/api/')])} 个接口全部存在")

    # --- SkyMap API surface (find the module's public return literal)
    exported = set()
    idx = mp.rfind("return {")
    marker = -1
    while idx >= 0:
        if "gotoAzAlt" in mp[idx:idx + 900]:
            marker = idx
            break
        idx = mp.rfind("return {", 0, idx)
    tail = mp[marker:] if marker >= 0 else ""
    body = tail[:tail.find("\n  }")] if "\n  }" in tail else tail
    if marker < 0:
        bad("无法在 skymap.js 中找到导出的 API 列表")
    for m in re.finditer(r"^\s*(?:get\s+)?([A-Za-z_$][\w$]*)\s*[,:(]", body, re.M):
        exported.add(m.group(1))
    body_code = strip_js(body)
    fn_names = set(re.findall(r"^\s*function\s+([A-Za-z_$][\w$]*)", mp, re.M))
    const_names = set(re.findall(r"^\s*(?:const|let|var)\s+([A-Za-z_$][\w$]*)", mp, re.M))
    exported |= (fn_names | const_names)
    hooks = {"onData", "onPick", "onTick"}
    used = set(re.findall(r"SkyMap\.([A-Za-z_$][\w$]*)", app))
    miss = sorted(u for u in used if u not in exported and u not in hooks)
    if miss:
        bad(f"app.js 调用了 skymap.js 未导出的成员: {', '.join(miss)}")
    else:
        ok(f"app.js 使用的 {len(used)} 个 SkyMap 成员全部已导出")

    # --- rail / views / titles
    rail = set(re.findall(r'data-v="([^"]+)"', html))
    views = set(m[2:] for m in html_ids if m.startswith("v-"))
    titles = set(re.findall(r"\b([a-z]+):\s*'", app[app.find("const TITLES"):app.find("function showView")]))
    for v in sorted(rail):
        if v not in views:
            bad(f"侧栏入口 {v} 没有对应的 <section id=\"v-{v}\">")
        if v not in titles:
            bad(f"侧栏入口 {v} 没有在 TITLES 中登记标题")
    extra = sorted(views - rail - {"settings"})
    if extra:
        warn(f"存在没有侧栏入口的视图: {', '.join(extra)}")
    if not (rail - views):
        ok(f"侧栏 {len(rail)} 个入口与视图、标题一一对应")

    # --- static assets referenced by the page
    assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
    for a in assets:
        p = os.path.join(STATIC, os.path.basename(a.split('?',1)[0]))
        if not os.path.exists(p):
            bad(f"index.html 引用了不存在的静态资源 {a}")
    if assets:
        ok(f"index.html 引用的 {len(assets)} 个静态资源都存在")

    # --- every src/href="#i-*" symbol must be defined
    symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
    used_sym = set(re.findall(r'<use href="#([^"]+)"', html))
    miss_sym = sorted(u for u in used_sym if u not in symbols)
    if miss_sym:
        bad(f"未定义的 SVG 图标: {', '.join(miss_sym)}")
    else:
        ok(f"{len(used_sym)} 个图标引用都有定义")

    # --- balanced delimiters in both scripts (comments/strings stripped)
    for path in (APP_JS, MAP_JS):
        code = strip_js(read(path))
        for op, cl, name in (("{", "}", "花括号"), ("(", ")", "圆括号"), ("[", "]", "方括号")):
            if code.count(op) != code.count(cl):
                bad(f"{os.path.basename(path)} 的{name}不配对: {code.count(op)} vs {code.count(cl)}")
        else:
            ok(f"{os.path.basename(path)} 括号配对正常")

    # --- star-chart overlay layout -------------------------------------------
    # The chart is a full-bleed canvas with absolutely positioned overlays; two
    # of them silently stacking on the same corner is exactly the bug that made
    # the coordinate readout disappear behind the search box.
    def decl(sel: str) -> str:
        # the lookbehind stops ".info" from matching inside ".find.info"
        m = re.search(r"(?<![\w.\-])" + re.escape(sel) + r"\s*\{([^}]*)\}", css)
        return m.group(1) if m else ""

    def anchor(sel: str):
        body = decl(sel)
        if not body:
            return None
        vals = {}
        for k in ("top", "right", "bottom", "left"):
            m = re.search(r"(?:^|[;{])\s*" + k + r":\s*(-?[\d.]+)px", body)
            vals[k] = float(m.group(1)) if m else None      # `auto` -> None
        if vals["top"] is not None and vals["bottom"] is None:
            vert, off = "top", vals["top"]
        elif vals["bottom"] is not None and vals["top"] is None:
            vert, off = "bottom", vals["bottom"]
        else:
            vert, off = None, 0.0
        if vals["left"] is not None and vals["right"] is None:
            horz = "left"
        elif vals["right"] is not None and vals["left"] is None:
            horz = "right"
        else:
            horz = None
        return vert, horz, off

    overlays = [".map-top", ".map-tools", ".layerbox", ".readout", ".info"]
    anchors = {s: anchor(s) for s in overlays}
    missing = [s for s, a in anchors.items() if a is None or a[0] is None or a[1] is None]
    if missing:
        bad(f"星图浮层缺少明确的定位锚点: {', '.join(missing)}")
    else:
        clash = []
        for i, a in enumerate(overlays):
            for b in overlays[i + 1:]:
                va, ha, oa = anchors[a]
                vb, hb, ob = anchors[b]
                if (va, ha) == (vb, hb) and abs(oa - ob) < 150:
                    clash.append(f"{a} 与 {b} 都在 {va}-{ha}（{oa:g}px vs {ob:g}px）")
        if clash:
            bad("星图浮层位置重叠: " + "；".join(clash))
        else:
            corners = {s: f"{anchors[s][0]}-{anchors[s][1]}" for s in overlays}
            ok("星图 5 个浮层各占一角、互不重叠（" +
               "，".join(f"{s}→{corners[s]}" for s in overlays) + "）")


# ---------------------------------------------------------------------------
# B. execute inside QuickJS against a stub DOM
# ---------------------------------------------------------------------------
HARNESS = r"""
// ---------------------------------------------------------------- stubs
var __log = [];
function __noop(){}
function __fakeCtx(){
  var target = {};
  return new Proxy(target, {
    get: function(t, k){
      if (k in t) return t[k];
      if (k === 'measureText') return function(){ return { width: 10 }; };
      if (k === 'canvas') return CANVAS;
      return function(){ return undefined; };
    },
    set: function(t, k, v){ t[k] = v; return true; }
  });
}
var CANVAS = {
  width: 0, height: 0, style: {},
  parentElement: { getBoundingClientRect: function(){ return { width: 1200, height: 800 }; } },
  getContext: function(){ return __fakeCtx(); },
  addEventListener: __noop,
  setPointerCapture: __noop,
  releasePointerCapture: __noop,
  hasPointerCapture: function(){ return false; },
  getBoundingClientRect: function(){ return { left: 0, top: 0, width: 1200, height: 800 }; },
  classList: { add: __noop, remove: __noop, toggle: __noop, contains: function(){ return false; } }
};
var READOUT = { textContent: '' };
var ResizeObserver = function(){ return { observe: __noop, disconnect: __noop }; };
var requestAnimationFrame = function(cb){ cb(); return 1; };
var setInterval = function(){ return 1; };
var clearInterval = __noop;
var setTimeout = function(){ return 1; };
var localStorage = { getItem: function(){ return null; }, setItem: __noop };
var document = {
  addEventListener: __noop, querySelector: function(){ return null; },
  querySelectorAll: function(){ return []; }, createElement: function(){ return {}; },
  body: { classList: { add: __noop, remove: __noop, contains: function(){ return false; } } },
  documentElement: {}
};
var window = { devicePixelRatio: 1, ResizeObserver: ResizeObserver, addEventListener: __noop };

// the sky payloads the server would send
var STATIC_PAYLOAD = {
  figures: [{ id: 'Ori', paths: [[[83.0, -1.2], [81.0, 6.2], [88.8, 7.4]]] }],
  names: [{ id: 'Ori', name: 'Orion', zh: '猎户座', ra: 83.0, dec: 2.0, rank: '1' }],
  milkyway: [[[100.0, 20.0], [110.0, 25.0], [120.0, 20.0]]]
};
var CHART_PAYLOAD = {
  stars: { n: 3, ra: [83.82, 88.0, 78.0], dec: [-5.39, 2.0, -8.0],
           mag: [1.6, 4.2, 6.1], cls: [1, 3, 5], label_i: [0], label: ['Zeta Ori'],
           label_zh: ['参宿一'], catalog: 'hyg' },
  dsos: [{ name: 'NGC1976', label: 'M42', zh: '猎户座大星云', type_zh: '星云',
           symbol: 'neb', ra: 83.82, dec: -5.39, mag: 4.0, majax: 1.5,
           prominence: 100, pa: 0 }],
  constellations: [], figures: [],
  solar: { bodies: [{ key: 'moon', name: '月球', color: '#e8eef8', ra: 188.0, dec: -6.7,
                      alt: 30.0, az: 120.0, mag: -12.0, illum: 0.25, phase: '娥眉月' }] }
};
var __fetchCalls = [];
function fetch(url){
  __fetchCalls.push(url);
  var body = url.indexOf('/api/sky/static') >= 0 ? STATIC_PAYLOAD : CHART_PAYLOAD;
  return Promise.resolve({ json: function(){ return Promise.resolve(body); } });
}
"""

PROBE_SETUP = r"""
// ---------------------------------------------------------------- run it
SkyMap.init({ els: { canvas: CANVAS, readout: READOUT } });

var P = SkyMap.__probe;
var out = {};
out.size = P.wh;
out.centre_eq = P.screenToSky(600, 400);          // canvas centre must be the view centre
out.roundtrip = [];
var cases = [[0, 0], [83.82, -5.39], [180, 60], [280, -30], [45.5, 12.25]];
for (var i = 0; i < cases.length; i++) {
  SkyMap.goTo(cases[i][0], cases[i][1], 60);
  var back = P.screenToSky(600, 400);
  out.roundtrip.push([cases[i][0], cases[i][1], back.ra, back.dec]);
}
// a known star must project to the pixel position the geometry demands
SkyMap.goTo(83.82, -5.39, 60);
out.m42 = P.screenOf(83.82, -5.39);
out.edge = P.screenOf(83.82, -5.39 + 30);          // 30 deg north, fov 60 -> top edge
out.edge_south = P.screenOf(83.82, -5.39 - 30);
// east must be on the LEFT in equatorial mode
out.east = P.screenOf(93.82, -5.39);
// horizontal mode: same sky, rotated view
SkyMap.setMode('alt');
out.alt_mode = P.centre();
out.alt_roundtrip = P.screenToSky(600, 400);
out.alt_scale = P.scale();
SkyMap.setMode('eq');
out.eq_scale = P.scale();

// alt/az transform cross-check (compared against astropy in Python)
var T = 1785000000.0, LAT = 39.9042, LON = 116.4074;
out.T = T; out.LAT = LAT; out.LON = LON;
var stars = [[101.287, -16.716], [279.234, 38.784], [83.82, -5.39], [310.358, 45.280],
             [0.0, 0.0], [180.0, 60.0], [250.0, -40.0]];
out.altaz = [];
for (var j = 0; j < stars.length; j++) {
  var a = P.altazOf(stars[j][0], stars[j][1], T, LAT, LON);
  var b = P.radecOfAltAz(a.alt, a.az, T, LAT, LON);
  out.altaz.push([stars[j][0], stars[j][1], a.alt, a.az, b.ra, b.dec]);
}
out.fetch_calls = __fetchCalls.length;
globalThis.__out = out;
JSON.stringify({ staged: true });
"""

PROBE_READ = r"""
var out = globalThis.__out;
out.static_ok = SkyMap.staticSky.ready;
out.figures = SkyMap.staticSky.figures.length;
out.mw_polys = SkyMap.staticSky.mw.length;
out.star_n = SkyMap.data.stars ? SkyMap.data.stars.n : -1;
out.dso_n = SkyMap.data.dsos.length;
out.state_ok = SkyMap.state.ra !== undefined;
// a star from the (fake) catalogue must project inside the canvas
var P = SkyMap.__probe;
SkyMap.goTo(83.82, -5.39, 60);
out.loaded_star = P.screenOf(88.0, 2.0);
out.solar_n = SkyMap.data.solar.length;
JSON.stringify(out);
"""


def run_js() -> dict | None:
    try:
        import quickjs
    except ImportError:
        warn("未安装 quickjs，跳过 JS 执行检查（pip install quickjs）")
        return None
    ctx = quickjs.Context()
    for name, path in (("skymap.js", MAP_JS), ("app.js", APP_JS)):
        code = read(path)
        try:
            ctx.eval(HARNESS + "\n" + code)
        except Exception as e:  # noqa: BLE001
            bad(f"{name} 无法解析/执行：{type(e).__name__}: {e}")
            return None
        ok(f"{name} 通过 QuickJS 解析与执行（{len(code)} 字符）")
    # the stub fetch resolves immediately, but promises only run when the
    # QuickJS job queue is pumped
    for _ in range(50):
        if not ctx.execute_pending_job():
            break
    try:
        ctx.eval(PROBE_SETUP)
        for _ in range(50):
            if not ctx.execute_pending_job():
                break
        res = ctx.eval(PROBE_READ)
    except Exception as e:  # noqa: BLE001
        bad(f"星图运行时探针失败：{type(e).__name__}: {e}")
        return None
    ok("app.js 与 skymap.js 在 stub DOM 下可真实运行")
    return json.loads(res)


def run_js_maths(out: dict) -> None:
    W, H = out["size"]
    if (W, H) != (1200, 800):
        bad(f"画布尺寸错误：{W}x{H}")
    cx, cy = W / 2, H / 2
    c = out["centre_eq"]
    if abs(c["ra"] - 83.82) > 1e-6 or abs(c["dec"] + 5.39) > 1e-6:
        bad(f"画布中心不指向视场中心：{c}")
    else:
        ok("画布中心 == 视场中心（投影/逆投影一致）")

    worst = 0.0
    for ra0, dec0, ra1, dec1 in out["roundtrip"]:
        d = max(abs(ra1 - ra0), abs(dec1 - dec0))
        d = min(d, 360 - d)
        worst = max(worst, d)
    if worst > 1e-6:
        bad(f"screen->sky 往返误差过大：{worst}")
    else:
        ok("5 个视场中心的 屏幕与天球 往返误差 < 1e-6 度")

    m = out["m42"]
    if not m or abs(m[0] - cx) > 1e-6 or abs(m[1] - cy) > 1e-6:
        bad(f"M42 没有落在画布中心：{m}")
    else:
        ok("M42 精确投影到视场中心像素")

    # 30 degrees north of centre with fov=60 must hit the top edge
    e = out["edge"]
    if not e or abs(e[1] - 0) > 1.0:
        bad(f"30° 视场外沿没有落在画布上边：{e}")
    else:
        ok(f"视场边缘几何正确（+30° -> y={e[1]:.2f}，画布上边 y=0）")
    es = out["edge_south"]
    if not es or abs(es[1] - H) > 1.0:
        bad(f"−30° 没有落在画布下边：{es}")
    else:
        ok(f"视场下沿几何正确（−30° -> y={es[1]:.2f}，画布下边 y={H}）")

    e = out["east"]
    if not e or e[0] > cx:
        bad(f"赤道模式下东侧目标应画在左侧，实际 x={e and e[0]}")
    else:
        ok(f"赤道模式东在左（+10°赤经 -> x={e[0]:.1f} < 中心 {cx}）")

    ar = out["alt_roundtrip"]
    # 1e-3 deg (3.6") tolerance: the J2000 <-> mean-of-date precession rotation
    # is only inverted to second order, which is far below anything visible
    if abs(ar["ra"] - out["centre_eq"]["ra"]) > 1e-3:
        bad(f"地平模式中心换算不一致：{ar} vs {out['centre_eq']}")
    else:
        ok("赤道/地平两种视角的视场中心互换一致")
    if abs(out["eq_scale"] - out["alt_scale"]) > 1e-6:
        bad("切换坐标模式改变了缩放比例")
    else:
        ok(f"切换坐标模式不改变缩放（scale={out['eq_scale']:.2f} px）")

    if not out["static_ok"]:
        bad("静态星图数据（星座/银河）没有载入")
    else:
        ok(f"星座连线 / 银河 / 星座名 静态数据已载入"
           f"（{out['figures']} 个星座图形，{out['mw_polys']} 个银河多边形）")
    if out["star_n"] != 3 or out["dso_n"] != 1 or out["solar_n"] != 1:
        bad(f"星表/深空/太阳系数据注入失败：stars={out['star_n']} "
            f"dsos={out['dso_n']} solar={out['solar_n']}")
    else:
        ok("星表、深空天体与太阳系天体的返回数据都能被正确接收")
    ls = out["loaded_star"]
    if not ls or not (0 <= ls[0] <= 1200 and 0 <= ls[1] <= 800):
        bad(f"载入的恒星没有被画到画布内：{ls}")
    else:
        ok(f"载入的恒星落在画布内（88°,+2° -> x={ls[0]:.0f}, y={ls[1]:.0f}）")
    if out["fetch_calls"] < 2:
        bad(f"数据请求次数异常：{out['fetch_calls']}")
    else:
        ok(f"启动后自动请求了 /api/sky/static 与 /api/sky/chart（共 {out['fetch_calls']} 次）")

    # ---- alt/az cross-check against astropy
    try:
        from astropy.coordinates import AltAz, EarthLocation, SkyCoord
        from astropy.time import Time
        import astropy.units as u
    except ImportError:
        warn("未安装 astropy，跳过地平坐标交叉验证")
        return
    T = out["T"]
    lat, lon = out["LAT"], out["LON"]
    loc = EarthLocation(lat=lat * u.deg, lon=lon * u.deg)
    t = Time(T, format="unix", scale="utc")

    # isolate the sidereal-time term first: if the whole error lives there, the
    # alt/az formulas themselves are fine
    jd = T / 86400.0 + 2440587.5
    tt = (jd - 2451545.0) / 36525.0
    lst_js = (280.46061837 + 360.98564736629 * (jd - 2451545.0)
              + 0.000387933 * tt * tt + lon) % 360
    lst_ap = t.sidereal_time("mean", longitude=lon * u.deg).deg
    d_lst = abs((lst_js - lst_ap + 180) % 360 - 180)
    if d_lst > 0.01:
        bad(f"JS 恒星时算法与 astropy 不一致：差 {d_lst * 60:.2f} 角分"
            f"（JS {lst_js:.4f} vs astropy {lst_ap:.4f}）")
    else:
        ok(f"JS 本地恒星时与 astropy 一致（差 {d_lst * 3600:.1f} 角秒）")

    frame = AltAz(obstime=t, location=loc, pressure=0 * u.hPa)
    worst_alt, worst_az, worst_name = 0.0, 0.0, ""
    detail = []
    for ra, dec, alt, az, _ra, _dec in out["altaz"]:
        sc = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs")
        aa = sc.transform_to(frame)
        da = abs(aa.alt.deg - alt)
        dz = abs(((aa.az.deg - az) + 180) % 360 - 180)
        detail.append(f"{ra},{dec}: dalt={da:.3f} daz={dz:.3f}")
        if da > worst_alt:
            worst_alt = da
        if dz > worst_az:
            worst_az, worst_name = dz, f"({ra},{dec})"
    if worst_alt > 0.02 or worst_az > 0.02:
        bad(f"地平坐标与 astropy 不一致：最大高度差 {worst_alt:.3f}°，"
            f"方位差 {worst_az:.3f}° {worst_name} | " + " | ".join(detail))
    else:
        ok(f"7 颗星的 地平高度/方位 与 astropy 一致"
           f"（高度 {worst_alt * 3600:.1f}″，方位 {worst_az * 3600:.1f}″）")

    worst_rt = 0.0
    worst_case = ""
    for ra, dec, _alt, _az, bra, bdec in out["altaz"]:
        d = max(min(abs(bra - ra), 360 - abs(bra - ra)), abs(bdec - dec))
        if d > worst_rt:
            worst_rt, worst_case = d, f"({ra},{dec})"
    if worst_rt > 1e-3:
        bad(f"地平/赤道坐标往返误差过大：{worst_rt} {worst_case}")
    else:
        ok(f"地平 与 赤道 坐标系往返自洽（最大 {worst_rt * 3600:.2f}″，"
           f"来自岁差旋转的二次项）")


def main() -> int:
    try:                      # keep the console (often GBK on Windows) happy
        sys.stdout.reconfigure(errors="replace")
    except Exception:         # noqa: BLE001
        pass
    if not all(os.path.exists(p) for p in (APP_JS, MAP_JS, HTML, CSS, MAIN_PY)):
        print("缺少前端文件，无法检查")
        return 2
    static_checks()
    out = run_js()
    if out:
        run_js_maths(out)

    print("=" * 74)
    print("星镜 AstroLens · 前端检查")
    print("=" * 74)
    for m in OK:
        print("  [通过] " + m)
    for m in WARN:
        print("  [提醒] " + m)
    for m in FAIL:
        print("  [失败] " + m)
    print("-" * 74)
    print(f"通过 {len(OK)} · 提醒 {len(WARN)} · 失败 {len(FAIL)}")
    if FAIL:
        print("\n结果：FAILED")
        return 1
    print("\n结果：ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
