"""AstroLens launcher.

Reads data/config.json for host/port and starts the web server.
Run with:  python run.py       (or double-click start.bat)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    try:
        import uvicorn
    except ImportError:
        print("缺少依赖。请先运行：  .venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        return 1

    from app.config import settings

    host = str(settings["host"])
    port = int(settings["port"])

    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:  # noqa: BLE001
        lan_ip = "127.0.0.1"

    print("=" * 62)
    print(f"  星镜 AstroLens  ·  {settings['site_name']}")
    print("=" * 62)
    print(f"  本机访问 : http://127.0.0.1:{port}")
    print(f"  局域网   : http://{lan_ip}:{port}")
    print(f"  邀请码   : {settings['invite_code']}")
    print(f"  数据目录 : {os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')}")
    print("=" * 62)
    print("  按 Ctrl+C 停止服务")
    print()

    uvicorn.run("app.main:app", host=host, port=port, log_level="info",
                access_log=False, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
