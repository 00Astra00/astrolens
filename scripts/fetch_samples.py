"""Download a small set of real astronomy photographs for testing.

Reachable archives from this network: NOIRLab (noirlab.edu) and ESA/Hubble
(cdn.esahubble.org).  Both publish under CC BY 4.0.  Wikimedia is blocked here.

Run:  python scripts/fetch_samples.py
"""
from __future__ import annotations

import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "samples")
UA = {"User-Agent": "AstroLens-test/1.0 (local testing)"}

SAMPLES = [
    # ---------------- NOIRLab (CC BY 4.0), ground-based, wide fields ----------
    dict(name="01_rosette_noirlab",
         urls=["https://noirlab.edu/public/media/archives/images/large/noao-rosette.jpg"],
         credit="T. A. Rector (University of Alaska Anchorage) / NOIRLab / NSF / AURA",
         licence="CC BY 4.0", target="NGC 2237",
         content="玫瑰星云 NGC 2237", fov="约 1.5°",
         why="中等视场发射星云，验证 1–2° 量级的本地解算"),
    dict(name="02_m31_noirlab",
         urls=["https://noirlab.edu/public/media/archives/images/large/noao-m31.jpg"],
         credit="NOIRLab / NSF / AURA",
         licence="CC BY 4.0", target="M31",
         content="仙女座星系 M31", fov="约 3°",
         why="大视场星系，检验大量背景星点下的匹配稳定性"),
    dict(name="03_m45_noirlab",
         urls=["https://noirlab.edu/public/media/archives/images/large/noao-m45.jpg"],
         credit="NOIRLab / NSF / AURA",
         licence="CC BY 4.0", target="M45",
         content="昴星团 M45", fov="约 2°",
         why="亮星密集 + 反射星云，检验亮星过曝对检测的影响"),
    dict(name="04_m57_noirlab",
         urls=["https://noirlab.edu/public/media/archives/images/large/noao-m57.jpg"],
         credit="NOIRLab / NSF / AURA",
         licence="CC BY 4.0", target="M57",
         content="环状星云 M57（地面摄）", fov="约 0.3°",
         why="小视场行星状星云，测试本地解算的下限"),

    # ---------------- ESA/Hubble (CC BY 4.0), narrow fields -------------------
    dict(name="05_m57_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0601a.jpg"],
         credit="NASA/ESA and The Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="M57",
         content="环状星云 M57（哈勃特写）", fov="约 0.05°",
         why="极小视场 → 本地解算预期失败，验证回退提示是否清晰"),
    dict(name="06_m51_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0506a.jpg"],
         credit="NASA, ESA, S. Beckwith (STScI) and the Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="M51",
         content="涡状星系 M51（哈勃）", fov="约 0.1°",
         why="极小视场星系 → 同上"),
    dict(name="07_orion_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0601b.jpg"],
         credit="NASA, ESA, M. Robberto (STScI/ESA) and the HST Orion Treasury Project Team",
         licence="CC BY 4.0", target="M42",
         content="猎户座大星云特写（哈勃）", fov="约 0.05°",
         why="极小视场 → 同上"),
    dict(name="08_carina_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0910e.jpg"],
         credit="NASA, ESA, and the Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="NGC 3324",
         content="船底座星云 NGC 3324 局部（哈勃）", fov="约 0.05°",
         why="极小视场 → 检验 astrometry.net 盲解算与本地校验"),
    dict(name="09_helix_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0604a.jpg"],
         credit="NASA, ESA, and the Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="M82",
         content="雪茄星系 M82（哈勃）", fov="约 0.15°",
         why="中等视场的星系，检验本地与在线解算的衔接"),
    dict(name="10_crab_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0515a.jpg"],
         credit="NASA, ESA, J. Hester and A. Loll (Arizona State University)",
         licence="CC BY 4.0", target="M1",
         content="蟹状星云 M1（哈勃）", fov="约 0.1°",
         why="极小视场 → 同上"),
    dict(name="11_m13_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic0817a.jpg"],
         credit="NASA, ESA, and the Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="M13",
         content="武仙座球状星团 M13", fov="约 0.1°",
         why="极密星场 → 拥挤区检测"),

    # ---------------- wide-field amateur-style -------------------------------
    dict(name="12_antares_hubble",
         urls=["https://cdn.esahubble.org/archives/images/screen/heic1501a.jpg"],
         credit="NASA, ESA, and the Hubble Heritage Team (STScI/AURA)",
         licence="CC BY 4.0", target="",
         content="哈勃深空场 / 星系团（无显著前景亮星）", fov="约 0.1°",
         why="星点极少 → 检验『可用恒星不足』的失败提示"),
]


def fetch(url, dest, min_bytes=15000, timeout=180):
    print("   GET", url[:118])
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        ctype = r.headers.get("Content-Type", "")
        data = r.read()
    if len(data) < min_bytes:
        raise ValueError("too small: %d bytes" % len(data))
    if "image" not in ctype and "octet" not in ctype:
        raise ValueError("not an image: %s" % ctype)
    with open(dest, "wb") as f:
        f.write(data)
    print("     saved %.1f MB (%s)" % (len(data) / 1e6, ctype))
    return len(data)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    from PIL import Image
    rows, ok = [], 0
    for s in SAMPLES:
        dest = os.path.join(OUT, s["name"] + ".jpg")
        size = None
        if os.path.exists(dest) and os.path.getsize(dest) > 15000:
            try:
                with Image.open(dest) as im:
                    im.verify()
                with Image.open(dest) as im:
                    size = im.size
                print("[cached] %s %s" % (s["name"], size))
                ok += 1
                rows.append((s, "已缓存", size))
                continue
            except Exception:  # noqa: BLE001
                try:
                    os.remove(dest)
                except OSError:
                    pass
        print("[%s] %s" % (s["name"], s["content"]))
        got = None
        for url in s["urls"]:
            try:
                fetch(url, dest)
                got = url
                break
            except Exception as e:  # noqa: BLE001
                print("     failed:", type(e).__name__, str(e)[:100])
                time.sleep(0.4)
        if got:
            ok += 1
            try:
                with Image.open(dest) as im:
                    size = im.size
            except Exception:  # noqa: BLE001
                size = (0, 0)
            rows.append((s, got, size))
        else:
            rows.append((s, None, (0, 0)))
            print("     !! all mirrors failed")

    lines = [
        "# 真实测试样例 · 来源与许可",
        "",
        "本目录下的图片仅用于本地测试「星镜」的解析能力，来自公开的天文科普影像库。",
        "版权归各机构所有，**除测试外请勿再分发**；如需使用请遵循下方许可并注明出处。",
        "",
        "> 说明：本次下载时 Wikimedia Commons 在当前网络环境下不可达，",
        "> 因此改用 NOIRLab 与 ESA/Hubble 两个影像库，二者均为 CC BY 4.0。",
        "",
        "| 文件 | 尺寸 | 内容 | 视场 | 测试目的 | 来源 / 作者 | 许可 |",
        "|---|---|---|---|---|---|---|",
    ]
    for s, url, size in rows:
        dim = f"{size[0]}×{size[1]}" if size[0] else "—"
        lines.append(f"| `{s['name']}.jpg` | {dim} | {s['content']} | {s['fov']} | "
                     f"{s['why']} | {s['credit']} | {s['licence']} |")
    lines += [
        "",
        "## 重新下载",
        "",
        "```bat",
        ".venv\\Scripts\\python.exe scripts\\fetch_samples.py",
        "```",
        "",
        "## 跑测试",
        "",
        "```bat",
        ".venv\\Scripts\\python.exe scripts\\test_samples.py",
        "```",
    ]
    with open(os.path.join(OUT, "SOURCES.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"\n{ok}/{len(SAMPLES)} downloaded -> {OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
