"""Print the exact JSON shape of every endpoint the new front end consumes."""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

B = "http://127.0.0.1:8765"


def shape(o, depth=0, maxd=3):
    pad = "  " * depth
    if isinstance(o, dict):
        out = []
        for k, v in o.items():
            if isinstance(v, (dict, list)) and depth < maxd:
                out.append(f"{pad}{k}:")
                out.append(shape(v, depth + 1, maxd))
            else:
                out.append(f"{pad}{k} = {json.dumps(v, ensure_ascii=False)[:110]}")
        return "\n".join(out)
    if isinstance(o, list):
        if not o:
            return f"{pad}[] (empty)"
        return f"{pad}[{len(o)} items] first:\n" + shape(o[0], depth + 1, maxd)
    return f"{pad}{json.dumps(o, ensure_ascii=False)[:110]}"


with httpx.Client(trust_env=False, base_url=B, timeout=120) as c:
    st = c.get("/api/state").json()
    if st.get("needs_setup") or not st.get("user"):
        r = c.post("/api/login", json={"username": "admin", "password": "astrolens123"})
        if r.status_code >= 400:
            print("LOGIN FAILED", r.status_code, r.text[:200])
            sys.exit(1)
    probes = [
        ("GET", "/api/state", None),
        ("GET", "/api/nightplan/equipment", None),
        ("GET", "/api/tools/fov?equipment=seestar_s50&target=M42", None),
        ("GET", "/api/nightplan/x", None),
        ("GET", "/api/sky/search?q=M42", None),
        ("GET", "/api/sky/search?q=M31&limit=3", None),
        ("GET", "/api/events", None),
        ("GET", "/api/weather", None),
        ("GET", "/api/satellites?hours=24", None),
        ("GET", "/api/plan", None),
        ("GET", "/api/messier", None),
    ]
    for method, path, body in probes:
        if path == "/api/nightplan/x":
            continue
        try:
            r = c.request(method, path, json=body)
            print("=" * 74)
            print(method, path, "->", r.status_code)
            if r.status_code < 400:
                print(shape(r.json()))
            else:
                print(r.text[:300])
        except Exception as e:  # noqa: BLE001
            print("=" * 74)
            print(method, path, "EXC", e)

    # POSTs
    eq = c.get("/api/nightplan/equipment").json()
    cfg = dict(eq["default_config"])
    cfg.setdefault("filters", ["L", "R", "G", "B"])
    cfg.setdefault("count", 20)
    cfg.setdefault("exposure", 30)
    cfg.setdefault("wait", 2)
    cfg.setdefault("total_hours", 6)
    for path, body in [
        ("/api/nightplan/budget", {"config": cfg, "slew_seconds": 60}),
        ("/api/nightplan/lint", {"targets": [{"name": "M42", "ra": 83.82, "dec": -5.39},
                                             {"name": "bad", "ra": 900, "dec": 20}],
                                 "config": cfg, "slew_seconds": 60}),
    ]:
        r = c.post(path, json=body)
        print("=" * 74)
        print("POST", path, "->", r.status_code)
        print(shape(r.json()) if r.status_code < 400 else r.text[:300])
