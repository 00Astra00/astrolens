"""Confirm the /api/sky/chart payload shape used by skymap.js."""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx  # noqa: E402

B = "http://127.0.0.1:8765"
with httpx.Client(trust_env=False, base_url=B, timeout=180) as c:
    st = c.get("/api/state").json()
    if not st.get("logged_in"):
        c.post("/api/login", json={"username": "admin", "password": "astrolens123"})
    for ra, dec, fov, mag in [(83.8, -5.4, 40, 6.5), (10.68, 41.27, 3, 9.0)]:
        d = c.get("/api/sky/chart", params={"ra": ra, "dec": dec, "fov": fov, "mag": mag}).json()
        print("=" * 70)
        print(f"ra={ra} dec={dec} fov={fov} mag={mag} radius={d['radius']:.2f}")
        s = d["stars"]
        print("stars keys:", sorted(s.keys()))
        print("stars n =", s.get("n"), "| array lens:",
              {k: len(v) for k, v in s.items() if isinstance(v, list)})
        print("first star:", json.dumps({k: (v[0] if isinstance(v, list) else v)
                                         for k, v in s.items()}, ensure_ascii=False)[:300])
        print("label_i[:8]:", s.get("label_i", [])[:8])
        print("label[:4]:", s.get("label", [])[:4])
        print("label_zh[:4]:", s.get("label_zh", [])[:4])
        print("cls[:12]:", s.get("cls", [])[:12])
        print("dsos:", len(d["dsos"]))
        if d["dsos"]:
            print("  first dso:", json.dumps(d["dsos"][0], ensure_ascii=False)[:260])
        print("constellations:", json.dumps(d["constellations"][:3], ensure_ascii=False)[:260])
        print("figures:", len(d["figures"]))
        if d["figures"]:
            f = d["figures"][0]
            print("  figure keys:", list(f.keys()),
                  "| paths:", len(f["paths"]), "| first seg pts:", len(f["paths"][0]))
        print("solar keys:", list(d.get("solar", {}).keys()))
        sb = d.get("solar", {}).get("bodies", [])
        print("  bodies:", len(sb))
        if sb:
            print("  first body:", json.dumps(sb[0], ensure_ascii=False)[:320])
    head = c.get("/api/sky/static").json()
    print("=" * 70)
    print("static keys:", list(head.keys()))
    for k, v in head.items():
        print(f"  {k}: {type(v).__name__} len={len(v) if isinstance(v, (list, dict)) else v}")
    if head.get("milkyway"):
        print("  mw poly first pts:", len(head["milkyway"][0]))
    if head.get("figures"):
        print("  static figure keys:", list(head["figures"][0].keys()))
    if head.get("names"):
        print("  names[0]:", json.dumps(head["names"][0], ensure_ascii=False))
