import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MODS = [
    "app", "app.config", "app.astro", "app.catalog", "app.detect", "app.solve",
    "app.annotate", "app.diagnose", "app.explain", "app.planner", "app.db",
    "app.auth", "app.pipeline", "app.main",
]

fails = 0
for m in MODS:
    try:
        __import__(m)
        print("OK   %s" % m, flush=True)
    except Exception as e:  # noqa: BLE001
        fails += 1
        print("FAIL %s -> %s: %s" % (m, type(e).__name__, e), flush=True)
        traceback.print_exc()

print("----")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
