"""Adapter for the upstream **StarWhisper night-plan** skill.

StarWhisper ships its night-planning logic as an installable skill
(`skills/starwhisper-night-plan/scripts/plan_night.py`, Apache-2.0, stdlib only).
Rather than only re-implementing its arithmetic in `nightplan.py`, AstroLens
*calls the real script* when a checkout is present and uses that output as the
authoritative answer, falling back to the built-in port when it is not. Every
response says which engine produced the numbers.

Reference: https://doi.org/10.1038/s44172-025-00520-4

Safety
------
The skill's own rules are enforced structurally here, not just documented:

* only ``check-config``, ``budget`` and ``lint-targets`` may ever be executed —
  the sub-command is checked against an allow-list before anything is spawned;
* ``endpoints`` is a pure read of ``references/api.json`` performed in-process,
  so the routes that mutates state or reaches hardware
  (``/ftp_transfer``, ``/manipulate_nina/{action}``) are *described* but never
  called, and this module opens no socket at all;
* inputs are passed as files, never through a shell, so a target name cannot
  turn into a command.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_REL = Path("skills") / "starwhisper-night-plan"
SCRIPT_REL = SKILL_REL / "scripts" / "plan_night.py"
API_REL = SKILL_REL / "references" / "api.json"

#: the only sub-commands of plan_night.py that AstroLens will ever run
ALLOWED_COMMANDS = ("check-config", "budget", "lint-targets")

_SUBPROCESS_TIMEOUT = 45.0
_TMP_DIRNAME = "tmp"

_cache: Dict[str, object] = {}


# --------------------------------------------------------------------- locate
def candidate_roots() -> List[Path]:
    """Places a StarWhisper checkout may live, most specific first.

    Siblings of the project *and of each ancestor directory*, because these
    folders move: this checkout started life in the same directory as the
    project and was later moved one level up, which silently turned the
    integration off. Walking up a few levels costs nothing and survives that.
    """
    out: List[Path] = []

    def add(p: Path) -> None:
        p = p.expanduser()
        if str(p) not in [str(x) for x in out]:
            out.append(p)

    env = os.environ.get("STARWHISPER_ROOT")
    if env:
        add(Path(env))
    try:
        from .config import settings
        configured = str(settings.get("starwhisper_root") or "").strip()
        if configured:
            add(Path(configured))
    except Exception:  # noqa: BLE001 - config may not be importable in tests
        pass

    names = ("StarWhisper-main", "StarWhisper", "starwhisper")
    base = PROJECT_ROOT
    for _ in range(4):                      # astrolens/, parent/, grandparent/ …
        for name in names:
            add(base / name)
        if base.parent == base:
            break
        base = base.parent
    add(PROJECT_ROOT / "vendor" / "StarWhisper")
    return out


def locate(use_cache: bool = True) -> Optional[Path]:
    """Return the StarWhisper root, or None when there is no usable checkout."""
    if use_cache and "root" in _cache:
        return _cache["root"]  # type: ignore[return-value]
    found: Optional[Path] = None
    for root in candidate_roots():
        if (root / SCRIPT_REL).is_file():
            found = root
            break
    if use_cache:
        _cache["root"] = found
    return found


def script_path() -> Optional[Path]:
    root = locate()
    return (root / SCRIPT_REL) if root else None


def available() -> bool:
    return script_path() is not None


def status() -> Dict:
    """What the UI needs to label the numbers honestly."""
    root = locate()
    if root is None:
        return {"available": False, "engine": "builtin",
                "searched": [str(p) for p in candidate_roots()],
                "hint": "设置 STARWHISPER_ROOT 环境变量或在「设置」里填 StarWhisper 路径，"
                        "即可改用官方脚本计算"}
    sp = root / SCRIPT_REL
    return {
        "available": True, "engine": "starwhisper",
        "root": str(root), "script": str(sp),
        "skill": "starwhisper-night-plan",
        "license": "Apache-2.0",
        "commands": list(ALLOWED_COMMANDS),
        "size_bytes": sp.stat().st_size,
    }


# ------------------------------------------------------------------- execute
def _tmp_dir() -> Path:
    d = PROJECT_ROOT / "data" / _TMP_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def run(command: str, global_opts: Sequence[str] = (), sub_opts: Sequence[str] = (),
        timeout: float = _SUBPROCESS_TIMEOUT) -> Dict:
    """Run one allowed sub-command and parse its ``--json`` payload.

    Argument order matters and is not what the skill's own SKILL.md shows:

    * ``--config`` / ``--slew-seconds`` / ``--json`` live on the *parent* parser,
      so they must precede the sub-command;
    * ``--targets`` belongs to the ``lint-targets`` *sub*-parser, so it must
      follow it.

    The working shape is therefore::

        plan_night.py --config c.json --json budget
        plan_night.py --config c.json --json lint-targets --targets t.csv

    SKILL.md instead writes ``budget --slew-seconds 90`` and
    ``check-config --config x.json --json``, which argparse rejects with
    "unrecognized arguments". Verified against the real script, and pinned by
    ``scripts/check_starwhisper.py``.

    Returns ``{"ok": bool, "payload": dict|None, "error": str|None, "cmd": [...]}``.
    """
    if command not in ALLOWED_COMMANDS:
        raise ValueError(
            f"refusing to run {command!r}: AstroLens only ever calls "
            f"{', '.join(ALLOWED_COMMANDS)} (the skill forbids touching NINA/FTP)")
    sp = script_path()
    if sp is None:
        return {"ok": False, "payload": None, "cmd": [],
                "error": "找不到 StarWhisper 技能包（plan_night.py）"}
    gopts = [o for o in global_opts if o != "--json"]      # we always add our own
    cmd = [sys.executable, "-B", str(sp), *gopts, "--json", command, *sub_opts]
    try:
        p = subprocess.run(cmd, cwd=str(sp.parents[3]), capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "payload": None, "cmd": cmd,
                "error": f"StarWhisper 脚本超时（>{timeout:g}s）"}
    except OSError as e:
        return {"ok": False, "payload": None, "cmd": cmd, "error": f"无法执行：{e}"}
    # exit code 1 is a *finding*, not a crash: lint-targets/check-config use it
    # to signal "there are errors", so the payload still matters.
    if p.returncode not in (0, 1):
        detail = (p.stderr or "").strip().splitlines()
        return {"ok": False, "payload": None, "cmd": cmd, "returncode": p.returncode,
                "error": "StarWhisper 脚本失败：" + (detail[-1] if detail else "未知错误")}
    try:
        payload = json.loads(p.stdout)
    except (ValueError, TypeError):
        return {"ok": False, "payload": None, "cmd": cmd,
                "error": "StarWhisper 脚本没有返回 JSON"}
    return {"ok": True, "payload": payload, "cmd": cmd, "returncode": p.returncode,
            "error": None}


def _write_config(config: Dict) -> str:
    fd, path = tempfile.mkstemp(prefix="observe_config_", suffix=".json",
                                dir=str(_tmp_dir()))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=1)
    return path


def _write_targets(rows: Sequence[Dict]) -> str:
    fd, path = tempfile.mkstemp(prefix="targets_", suffix=".csv", dir=str(_tmp_dir()))
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write("name,ra,dec\n")
        for r in rows:
            name = str(r.get("name") or r.get("target") or r.get("objname")
                       or r.get("source_name") or "").replace(",", " ").strip()
            f.write(f"{name},{r.get('ra', '')},{r.get('dec', '')}\n")
    return path


def _cleanup(*paths: str) -> None:
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass


# --------------------------------------------------------------------- budget
def budget(config: Dict, slew_seconds: float = 60.0) -> Dict:
    """Upstream ``budget`` + ``check-config`` for the same configuration."""
    cfg_path = _write_config(config)
    try:
        b = run("budget", ["--config", cfg_path, "--slew-seconds", f"{slew_seconds:g}"])
        c = run("check-config", ["--config", cfg_path])
    finally:
        _cleanup(cfg_path)
    if not b["ok"]:
        return {"ok": False, "error": b["error"], "engine": "starwhisper"}

    payload = dict(b["payload"])
    # Derived display fields the upstream JSON does not carry, computed from the
    # same inputs it reported (never from its rounded values, so the exactness
    # of the ceiling is preserved).
    n_filters = len(payload.get("filters") or []) or 1
    count = float(payload.get("exposures_per_filter") or 0)
    exp_time = float(payload.get("exposure_seconds") or 0)
    wait_min = float(payload.get("wait_minutes_between_exposures") or 0)
    slew = float(payload.get("slew_overhead_seconds") or 0)
    per_filter = count * exp_time + max(count - 1, 0) * wait_min * 60.0
    per_target = n_filters * per_filter + slew
    total_seconds = float(payload.get("total_window_hours") or 0) * 3600.0
    payload["capacity_exact"] = (round(total_seconds / per_target, 2)
                                 if per_target > 0 else 0.0)
    payload["per_filter_seconds"] = round(per_filter, 1)
    payload["integration_minutes"] = round(n_filters * count * exp_time / 60.0, 1)
    problems = ((c.get("payload") or {}).get("findings") or []) if c["ok"] else []
    return {
        "ok": True, "engine": "starwhisper",
        "budget": payload, "problems": problems,
        "source": (b["payload"] or {}).get("source"),
        "config_source": (c.get("payload") or {}).get("source") if c["ok"] else None,
    }


# ---------------------------------------------------------------- target lint
def _row_of(finding: Dict) -> Optional[int]:
    m = re.search(r"line\s+(\d+)", str(finding.get("where") or ""))
    return int(m.group(1)) if m else None


def _target_of(finding: Dict) -> str:
    m = re.search(r"duplicate target '([^']*)'", str(finding.get("message") or ""))
    return m.group(1) if m else ""


def lint_targets(rows: Sequence[Dict], config: Dict,
                 slew_seconds: float = 60.0) -> Dict:
    """Upstream ``lint-targets`` over the caller's rows.

    The upstream payload is normalised into the shape the web UI already uses
    (``errors``/``warnings`` with a row number), and the raw findings are kept
    under ``findings`` so nothing is lost.
    """
    cfg_path = _write_config(config)
    csv_path = _write_targets(rows)
    try:
        r = run("lint-targets",
                ["--config", cfg_path, "--slew-seconds", f"{slew_seconds:g}"],
                ["--targets", csv_path])
    finally:
        _cleanup(cfg_path, csv_path)
    if not r["ok"]:
        return {"ok": False, "error": r["error"], "engine": "starwhisper"}

    payload = r["payload"] or {}
    findings = payload.get("findings") or []
    errors = [{"row": _row_of(f), "target": _target_of(f),
               "message": f.get("message") or ""}
              for f in findings if f.get("level") == "error"]
    warns = [{"row": _row_of(f), "target": _target_of(f),
              "message": f.get("message") or ""}
             for f in findings if f.get("level") == "warn"]
    n_rows = int(payload.get("n_targets") or len(rows))
    return {
        "ok": True, "engine": "starwhisper",
        "rows": n_rows,
        "valid": n_rows - len({e["row"] for e in errors if e["row"]}),
        "capacity": payload.get("capacity"),
        "errors": errors, "warnings": warns, "findings": findings,
        "verdict": "可提交" if not errors else "存在错误，先修正",
        "csv_columns": payload.get("columns"),
    }


# ------------------------------------------------------------------ endpoints
def endpoints() -> Dict:
    """The NGSS route contract, read from ``references/api.json`` in-process."""
    root = locate()
    if root is None:
        return {"available": False, "routes": [], "hardware": []}
    api_path = root / API_REL
    try:
        api = json.loads(api_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"available": False, "error": str(e), "routes": [], "hardware": []}
    routes = api.get("routes") or []
    return {
        "available": True,
        "start": api.get("start"), "cwd": api.get("cwd"), "source": api.get("source"),
        "routes": routes,
        "hardware": [r["path"] for r in routes if r.get("class") == "hardware"],
        "note": "本模块只描述这些路由；任何情况下都不会调用会落到硬件的接口",
    }
