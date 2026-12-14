"""Run every regression check in one go and print a single verdict.

Starts the web server if it is not already listening, because the HTTP checks
need it, and leaves it running afterwards so you can open the site.

Usage:  .venv\\Scripts\\python.exe scripts\\run_all_checks.py
        .venv\\Scripts\\python.exe scripts\\run_all_checks.py --full
        .venv\\Scripts\\python.exe scripts\\run_all_checks.py --stop
        .venv\\Scripts\\python.exe scripts\\run_all_checks.py --full e2e
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
DATA = os.path.join(ROOT, "data")

# (label, script, args) — ordered cheapest-first
SUITE = [
    ("数据与任务：第一阶段回归", "check_phase1.py", []),
    ("观测流程：第二阶段回归", "check_phase2.py", []),
    ("构图与诊断：第三阶段回归", "check_phase3.py", []),
    ("太阳系：IERS 过期离线回归", "check_solar_offline.py", []),
    ("自检：合成星图解算", "selftest.py", []),
    ("一致性：星表与解算", "check.py", []),
    ("StarWhisper 接入", "check_starwhisper.py", []),
    ("端到端：HTTP 接口", "e2e_test.py", []),
    ("设置界面：密钥三态", "check_settings_ui.py", []),
    ("星图后端：星座/银河/太阳系", "check_skychart.py", []),
    ("前端：静态一致性 + QuickJS 实跑", "check_frontend.py", []),
    ("回归：全量校验", "verify.py", []),
]


def host_port() -> tuple[str, int]:
    sys.path.insert(0, ROOT)
    try:
        from app.config import settings
        return str(settings["host"]), int(settings["port"])
    except Exception:  # noqa: BLE001
        return "127.0.0.1", 8765


def listening(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass

    _, port = host_port()
    started = None
    if not listening(port):
        print(f"服务未运行，先在端口 {port} 启动它…", flush=True)
        log = open(os.path.join(DATA, "check_server.log"), "w", encoding="utf-8")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        started = subprocess.Popen(
            [PY, "-u", "-B", os.path.join(ROOT, "run.py")],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env)
        for _ in range(90):
            if listening(port) or started.poll() is not None:
                break
            time.sleep(1)
        if not listening(port):
            print("服务启动失败，请看 data/check_server.log")
            return 2
        print(f"服务已就绪：http://127.0.0.1:{port}\n", flush=True)

    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    full = "--full" in sys.argv
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    suite = [s for s in SUITE if not only or any(o in s[1] for o in only)]
    results = []
    for label, script, args in suite:
        path = os.path.join(ROOT, "scripts", script)
        if not os.path.exists(path):
            results.append((label, script, "SKIP", "脚本不存在"))
            continue
        print("=" * 74)
        print(f"运行 {label}  ({script})")
        print("=" * 74, flush=True)
        r = subprocess.run([PY, "-u", "-B", path, *args], cwd=ROOT,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           encoding="utf-8", errors="replace", timeout=3600, env=env)
        text = (r.stdout or "").strip()
        if r.returncode == 0 and not full:
            print("\n".join(text.splitlines()[-20:]), flush=True)
        else:
            print(text, flush=True)          # failures / --full: show everything
        status = "PASS" if r.returncode == 0 else "FAIL"
        results.append((label, script, status, f"exit={r.returncode}"))
        print()

    print("=" * 74)
    print("汇总")
    print("=" * 74)
    for label, script, status, note in results:
        flag = {"PASS": "[通过]", "FAIL": "[失败]", "SKIP": "[跳过]"}[status]
        print(f"  {flag} {label:34s} {script:22s} {note}")
    failed = [r for r in results if r[2] == "FAIL"]
    print("-" * 74)
    print(f"共 {len(results)} 项，失败 {len(failed)} 项")

    stop = "--stop" in sys.argv
    if started is not None:
        if stop:
            started.terminate()
            print("服务已停止（--stop）")
        else:
            print(f"服务仍在运行：http://127.0.0.1:{port}   （用 --stop 让它结束后退出）")

    print("\n结果：" + ("ALL PASSED" if not failed else "FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
