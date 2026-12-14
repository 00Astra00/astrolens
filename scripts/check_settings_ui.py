"""Verify the settings UI assets and the masked-secret behaviour over HTTP."""
from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:8765"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30, trust_env=False) as c:
        for path in ("/", "/static/style.css", "/static/app.js"):
            r = c.get(path)
            print(f"  {path:20s} -> {r.status_code}  {len(r.content)} bytes")

        html = c.get("/").text
        js = c.get("/static/app.js").text
        css = c.get("/static/style.css").text

        checks = [
            ("HTML 有 anetStatus 容器", 'id="anetStatus"' in html),
            ("HTML 有 llmStatus 容器", 'id="llmStatus"' in html),
            ("JS 有 setSecret()", "function setSecret" in js),
            ("JS 有 clearSecret()", "function clearSecret" in js),
            ("JS 读取 _hint 字段", "_api_key_hint" in js),
            ("JS 保存后回显状态", "setSecret('anet'" in js),
            ("CSS 有 .keyrow 样式", ".keyrow" in css),
        ]

        c.post("/api/login", json={"username": "admin", "password": "astrolens123"})
        s = c.get("/api/settings").json()
        checks += [
            ("密钥不下发明文", s.get("astrometry_api_key") == ""),
            ("提供掩码提示", "…" in (s.get("astrometry_api_key_hint") or "")),
            ("提供已配置标志", s.get("astrometry_api_key_set") is True),
            ("secret_key 已剔除", "secret_key" not in s),
        ]

        print()
        bad = 0
        for name, ok in checks:
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")
            if not ok:
                bad += 1
        print()
        print("ALL PASSED" if not bad else f"{bad} FAILED")
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
