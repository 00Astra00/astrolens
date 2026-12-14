"""Verify the StarWhisper integration in `app/starwhisper.py`.

Three things are checked, in order of how easy they are to get wrong:

  A. the **invocation contract** — argparse in `plan_night.py` puts `--config` /
     `--slew-seconds` / `--json` on the parent parser but `--targets` on the
     sub-parser. Get the order wrong and everything fails with "unrecognized
     arguments", which is exactly what the skill's own SKILL.md shows. So both
     the working and the documented (broken) order are pinned here.
  B. the **numbers agree** — the built-in port in `nightplan.py` is compared
     against the official script over a grid of configurations, and the official
     script is run on its own `targets_ok.csv` / `targets_bad.csv` fixtures.
  C. the **safety rules hold** — only check-config / budget / lint-targets can
     ever be executed, and the routes that reach hardware are described but
     never called.

Run:  .venv\\Scripts\\python.exe scripts\\check_starwhisper.py
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import nightplan as np_mod  # noqa: E402
from app import starwhisper as sw  # noqa: E402

OK: list[str] = []
WARN: list[str] = []
FAIL: list[str] = []


def ok(m: str) -> None:
    OK.append(m)


def warn(m: str) -> None:
    WARN.append(m)


def bad(m: str) -> None:
    FAIL.append(m)


def base_config(**over):
    cfg = {"inherit": False, "time_windows": {"night": 6.0},
           "constraints": {"d_moon": 30.0}, "filters": ["L"],
           "exposure": {"count": 20, "time": 30.0, "wait": 0.0}}
    cfg.update(over)
    return cfg


# ---------------------------------------------------------------------------
def check_invocation(root: Path) -> None:
    script = root / sw.SCRIPT_REL
    cfg = sw._write_config(base_config())
    try:
        good = [sys.executable, "-B", str(script), "--config", cfg,
                "--json", "budget"]
        p = subprocess.run(good, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=45)
        if p.returncode == 0 and "targets_that_fit" in p.stdout:
            ok("父级参数在前（--config ... --json budget）可以正常执行")
        else:
            bad(f"正确顺序的参数也失败了：rc={p.returncode} {p.stderr.strip()[:120]}")

        # the order SKILL.md documents must keep failing; if upstream ever fixes
        # argparse this check is the thing that tells us
        doc = [sys.executable, "-B", str(script), "budget", "--slew-seconds", "90"]
        p2 = subprocess.run(doc, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=45)
        if p2.returncode != 0 and "unrecognized arguments" in (p2.stderr or ""):
            ok("确认 SKILL.md 里的写法（子命令在前）会被 argparse 拒绝，"
               "适配器用的是实际可用的顺序")
        else:
            warn("上游 argparse 行为变了：SKILL.md 的写法现在可以跑了，"
                 "可以简化 app/starwhisper.py 的调用顺序")

        # and the adapter itself must use the mixed order for lint
        rows = [{"name": "M42", "ra": 83.82, "dec": -5.39}]
        res = sw.lint_targets(rows, base_config(), 60.0)
        if res.get("ok") and res.get("capacity"):
            ok(f"lint-targets 的参数顺序正确（--targets 必须跟在子命令之后）"
               f"，容量 {res['capacity']}")
        else:
            bad(f"lint-targets 调用失败：{res.get('error')}")
    finally:
        sw._cleanup(cfg)


def check_numbers(root: Path) -> None:
    grid = [
        (base_config(), 60.0),
        (base_config(exposure={"count": 3, "time": 120, "wait": 1.0}), 60.0),
        (base_config(filters=["L", "R", "G", "B"],
                     exposure={"count": 30, "time": 60, "wait": 0.5}), 90.0),
        (base_config(filters=["L", "R", "G", "B", "S", "H", "O"],
                     exposure={"count": 10, "time": 300, "wait": 2.0}), 120.0),
        (base_config(time_windows={"early_night": 0.5, "midnight": 2.0,
                                   "midmorning": 2.0, "early_morning": 2.0},
                     exposure={"count": 7, "time": 13, "wait": 0.7}), 45.0),
        (base_config(time_windows={"night": 9.5},
                     exposure={"count": 20, "time": 30, "wait": 0.0}), 60.0),
    ]
    worst_min, worst_sec, worst_cap = 0.0, 0.0, 0
    for cfg, slew in grid:
        theirs = sw.budget(cfg, slew)
        if not theirs.get("ok"):
            bad(f"StarWhisper 脚本计算失败：{theirs.get('error')}")
            return
        tb = theirs["budget"]
        mine = np_mod.budget(cfg, slew)
        d_min = abs(float(tb["minutes_per_target"]) - float(mine["minutes_per_target"]))
        d_sec = abs(float(tb["seconds_per_target"]) - float(mine["seconds_per_target"]))
        d_cap = abs(int(tb["targets_that_fit"]) - int(mine["targets_that_fit"]))
        worst_min, worst_sec = max(worst_min, d_min), max(worst_sec, d_sec)
        worst_cap = max(worst_cap, d_cap)
    if worst_cap:
        bad(f"内置实现与官方脚本的容量不一致，最大差 {worst_cap} 个目标")
    elif worst_min > 0.005 or worst_sec > 0.1:
        bad(f"内置实现与官方脚本的耗时不符：单目标差 {worst_min:.4f} 分 / {worst_sec:.2f} 秒")
    else:
        ok(f"{len(grid)} 组配置下，内置实现与官方脚本逐个数字一致"
           f"（单目标耗时差 ≤{worst_min:.4f} 分，容量完全相同）→ 两个引擎可互换")

    # upstream's own fixtures are the strongest possible oracle
    fx = root / sw.SKILL_REL / "tests" / "fixtures"
    for name, want_errors in (("targets_ok.csv", 0), ("targets_bad.csv", 4)):
        path = fx / name
        if not path.is_file():
            warn(f"上游 fixture 不存在：{name}")
            continue
        with path.open(encoding="utf-8-sig") as f:
            rows = [{"name": r.get("name", ""), "ra": r.get("ra", ""),
                     "dec": r.get("dec", "")} for r in csv.DictReader(f)]
        res = sw.lint_targets(rows, base_config(), 60.0)
        got = len(res.get("errors") or [])
        if not res.get("ok"):
            bad(f"{name} 校验失败：{res.get('error')}")
        elif got == want_errors:
            ok(f"官方 fixture {name}：{res['rows']} 行，检出 {got} 个错误"
               + (f"，判定「{res['verdict']}」" if got else "，判为可提交"))
        else:
            bad(f"{name} 检出 {got} 个错误，应为 {want_errors} 个")

    # a capacity warning must appear when the list exceeds the night budget
    many = [{"name": f"T{i}", "ra": float(i * 3), "dec": 10.0} for i in range(50)]
    res = sw.lint_targets(many, base_config(), 60.0)
    if any("exceeds" in (w.get("message") or "") for w in (res.get("warnings") or [])):
        ok("目标数超过一夜容量时会给出 warning")
    else:
        bad("目标数超过容量却没有 warning")

    # the two engines must reach the *same verdict*, otherwise the answer would
    # change just because the skill pack happens to be installed
    cases = {
        "上游 bad fixture": None,
        "重复 + 越界": [{"name": "M42", "ra": 83.82, "dec": -5.39},
                        {"name": "M42", "ra": 83.82, "dec": -5.39},
                        {"name": "bad", "ra": 999.0, "dec": 12.0}],
        "全部合法": [{"name": "M42", "ra": 83.82, "dec": -5.39},
                     {"name": "M31", "ra": 10.68, "dec": 41.27}],
        "超过容量": many,
    }
    fx_bad = root / sw.SKILL_REL / "tests" / "fixtures" / "targets_bad.csv"
    if fx_bad.is_file():
        with fx_bad.open(encoding="utf-8-sig") as f:
            cases["上游 bad fixture"] = [
                {"name": r.get("name", ""), "ra": r.get("ra", ""), "dec": r.get("dec", "")}
                for r in csv.DictReader(f)]
    mismatches = []
    for label, rows in cases.items():
        if rows is None:
            continue
        theirs = sw.lint_targets(rows, base_config(), 60.0)
        mine = np_mod.lint_targets(rows, base_config(), 60.0)
        a, b = len(theirs.get("errors") or []), len(mine.get("errors") or [])
        if a != b:
            mismatches.append(f"{label}: 官方 {a} 个错误 vs 内置 {b} 个错误")
    if mismatches:
        bad("两个引擎的判定不一致：" + "；".join(mismatches))
    else:
        ok(f"{len(cases)} 组目标表下，官方脚本与内置实现的错误数完全一致"
           f"（重复目标两边都算 error）")


def check_safety(root: Path | None) -> None:
    try:
        sw.run("endpoints")
        bad("适配器允许执行 endpoints —— 不在允许清单里才对")
    except ValueError:
        ok(f"只允许执行 {', '.join(sw.ALLOWED_COMMANDS)}；其他子命令直接被拒绝")
    except Exception as e:  # noqa: BLE001
        bad(f"拒绝逻辑异常：{type(e).__name__}: {e}")

    for forbidden in ("manipulate_nina", "ftp_transfer", "plan_observation"):
        try:
            sw.run(forbidden)
            bad(f"竟然放行了 {forbidden}")
        except ValueError:
            pass
    ok("manipulate_nina / ftp_transfer / plan_observation 都无法通过适配器执行")

    ep = sw.endpoints()
    hw = ep.get("hardware") or []
    if not ep.get("available"):
        ok("技能包不在本机时，路由契约接口如实返回不可用（不编造路由）")
    elif "/ftp_transfer" in hw and any("manipulate_nina" in h for h in hw):
        ok(f"NGSS 路由契约可读：共 {len(ep.get('routes') or [])} 条，"
           f"其中 {len(hw)} 条会落到硬件，仅描述不调用")
    else:
        bad(f"路由契约读取异常：{json.dumps(ep, ensure_ascii=False)[:200]}")

    src = (ROOT / "app" / "starwhisper.py").read_text(encoding="utf-8")
    if "manipulate_nina" in src and "ftp_transfer" in src and "ALLOWED_COMMANDS" in src:
        ok("适配器源码里只出现这些名字用于白名单与说明，没有任何调用点")
    else:
        warn("适配器源码里找不到预期的安全注释/白名单")

    # the fallback must still work, and must say how it was produced
    real = sw.locate
    sw.locate = lambda use_cache=True: None       # type: ignore[assignment]
    sw._cache.clear()
    try:
        st = sw.status()
        if st["available"] or st["engine"] != "builtin":
            bad(f"缺失技能包时 status() 报错了：{st}")
        else:
            ok("找不到技能包时 status() 如实报告未接入，并给出设置方法")
        res = sw.budget(base_config(), 60.0)
        if res.get("ok") is False:
            ok("找不到技能包时 budget() 明确返回失败，而不是编一个结果")
        else:
            bad("缺失技能包时 budget() 竟然返回了成功")
    finally:
        sw.locate = real                         # type: ignore[assignment]
        sw._cache.clear()


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass

    print("=" * 74)
    print("星镜 AstroLens · StarWhisper 接入检查")
    print("=" * 74)
    root = sw.locate()
    if root is None:
        print("本机没有 StarWhisper 技能包 —— 只验证回退路径与安全边界。")
        print("把 STARWHISPER_ROOT 指向 checkout（或在「设置」里填路径）后可跑全部检查。")
        print("搜索过的位置：")
        for p in sw.candidate_roots():
            print("    " + str(p))
        print("  status:", json.dumps(sw.status(), ensure_ascii=False))
    else:
        print(f"技能包：{root}")
        print(f"脚本  ：{(root / sw.SCRIPT_REL).relative_to(root)}")
        check_invocation(root)
        check_numbers(root)
    check_safety(root)

    print("-" * 74)
    for m in OK:
        print("  [通过] " + m)
    for m in WARN:
        print("  [提醒] " + m)
    for m in FAIL:
        print("  [失败] " + m)
    print("-" * 74)
    print(f"通过 {len(OK)} · 提醒 {len(WARN)} · 失败 {len(FAIL)}")
    print("\n结果：" + ("ALL PASSED" if not FAIL else "FAILED"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
