"""AstroLens configuration.

Settings live in data/config.json and can be overridden by environment variables.
"""
from __future__ import annotations

import json
import os
import secrets
from typing import Any, Dict

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(APP_DIR)
DATA_DIR = os.path.join(ROOT_DIR, "data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
OUTPUT_DIR = os.path.join(DATA_DIR, "outputs")
CATALOG_DIR = os.path.join(DATA_DIR, "catalogs")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
DB_PATH = os.path.join(DATA_DIR, "astrolens.db")

for _d in (DATA_DIR, UPLOAD_DIR, OUTPUT_DIR, CATALOG_DIR):
    os.makedirs(_d, exist_ok=True)

DEFAULTS: Dict[str, Any] = {
    # ---- server ----
    "host": "0.0.0.0",
    "port": 8765,
    "site_name": "星镜 AstroLens",

    # ---- accounts ----
    "secret_key": "",            # generated on first run
    "allow_open_registration": False,
    "invite_code": "",           # required to register when open registration is off
    "max_users": 20,

    # ---- astrometry.net (optional but recommended) ----
    "astrometry_api_key": "",
    "astrometry_api_url": "https://nova.astrometry.net/api",

    # ---- LLM explanation layer (optional) ----
    "llm_enabled": False,
    "llm_base_url": "https://api.deepseek.com/v1",
    "llm_api_key": "",
    "llm_model": "deepseek-chat",

    # ---- StarWhisper skill pack (optional) ----
    # Path to a StarWhisper checkout. Empty means "auto-detect a sibling
    # StarWhisper-main directory"; when it cannot be found the night-plan
    # budget falls back to the built-in port of the same model.
    "starwhisper_root": "",

    # ---- observing site ----
    "site_lat": 39.9042,
    "site_lon": 116.4074,
    "site_name_obs": "北京",
    "site_bortle": 8,

    # ---- behaviour ----
    "allow_online_catalog": True,     # query VizieR/Gaia for faint stars when solving
    "keep_originals": True,
    "max_upload_mb": 200,
}


def _load() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:  # noqa: BLE001
            pass
    # environment overrides
    for key in list(DEFAULTS.keys()):
        env = os.environ.get("ASTROLENS_" + key.upper())
        if env not in (None, ""):
            default = DEFAULTS[key]
            if isinstance(default, bool):
                cfg[key] = env.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(default, int):
                try:
                    cfg[key] = int(env)
                except ValueError:
                    pass
            elif isinstance(default, float):
                try:
                    cfg[key] = float(env)
                except ValueError:
                    pass
            else:
                cfg[key] = env

    changed = False
    if not cfg.get("secret_key"):
        cfg["secret_key"] = secrets.token_hex(32)
        changed = True
    if not cfg.get("invite_code"):
        cfg["invite_code"] = secrets.token_urlsafe(8)
        changed = True
    if changed:
        save(cfg)
    return cfg


def save(cfg: Dict[str, Any]) -> None:
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


class Settings:
    """Mutable settings holder, shared process-wide."""

    def __init__(self) -> None:
        self._cfg = _load()

    def __getitem__(self, key: str) -> Any:
        return self._cfg.get(key, DEFAULTS.get(key))

    def get(self, key: str, default: Any = None) -> Any:
        return self._cfg.get(key, default)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        for k, v in patch.items():
            if k in DEFAULTS:
                self._cfg[k] = v
        self._cfg["secret_key"] = self._cfg.get("secret_key") or secrets.token_hex(32)
        save(self._cfg)
        return self._cfg

    def as_dict(self, redact: bool = True) -> Dict[str, Any]:
        """Serialise the settings for the API.

        Secret values are never sent to the browser. Instead each secret gets a
        companion ``<name>_set`` flag and a ``<name>_hint`` masked preview
        (e.g. ``llnj…exa``), so the UI can show that a value is stored without
        exposing it. The invite code is only revealed to administrators, and
        only because it has to be shareable.
        """
        out = dict(self._cfg)
        if redact:
            for k in ("secret_key", "llm_api_key", "astrometry_api_key", "invite_code"):
                val = str(out.get(k) or "")
                if val:
                    out[k + "_set"] = True
                    out[k + "_hint"] = _mask(val)
                else:
                    out[k + "_set"] = False
                    out[k + "_hint"] = ""
                out[k] = ""
        return out


def _mask(value: str) -> str:
    """Show only enough of a secret to confirm which one is stored."""
    v = str(value)
    if len(v) <= 8:
        return v[:2] + "…" + v[-2:] if len(v) > 4 else "…"
    return v[:4] + "…" + v[-4:]


settings = Settings()
