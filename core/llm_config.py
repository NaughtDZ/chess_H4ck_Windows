"""Persistent LLM settings stored in ``.config.ini`` next to the app."""
from __future__ import annotations

import configparser
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional


CONFIG_FILENAME = ".config.ini"
SECTION = "llm"
CONTEXT_STEPS_MIN = 0
CONTEXT_STEPS_MAX = 30
CONTEXT_STEPS_DEFAULT = 6

DEFAULTS: Dict[str, Any] = {
    "base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "proxy": "",
    "disable_thinking": False,
    "auto": True,
    # Number of plies sent to the AI.  Before applies to live/sandbox recent
    # moves and to the moves before a selected review step; after applies to
    # the moves following a selected review step.
    "context_before": CONTEXT_STEPS_DEFAULT,
    "context_after": CONTEXT_STEPS_DEFAULT,
}


def get_llm_config_path(app_dir: Optional[os.PathLike | str] = None) -> Path:
    """Return ``<program directory>/.config.ini``.

    For a frozen PyInstaller build the program directory is the folder that
    contains the executable; when running from source it is the repository
    root (the parent of ``core``).
    """
    if app_dir is not None:
        return Path(app_dir) / CONFIG_FILENAME
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / CONFIG_FILENAME
    return Path(__file__).resolve().parent.parent / CONFIG_FILENAME


def _as_bool(value: str, default: bool) -> bool:
    try:
        return configparser.ConfigParser().BOOLEAN_STATES[value.strip().lower()]
    except Exception:
        return default


def _as_step_count(value: Any, default: int) -> int:
    try:
        number = int(str(value).strip())
    except Exception:
        return default
    return max(CONTEXT_STEPS_MIN, min(CONTEXT_STEPS_MAX, number))


def load_llm_config(path: os.PathLike | str) -> Dict[str, Any]:
    """Load settings, falling back to defaults for missing/invalid entries."""
    result = dict(DEFAULTS)
    path = Path(path)
    if not path.exists():
        return result
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except Exception:
        return result
    if not parser.has_section(SECTION):
        return result
    for key in ("base_url", "api_key", "model", "proxy"):
        if parser.has_option(SECTION, key):
            result[key] = parser.get(SECTION, key, fallback="")
    for key in ("disable_thinking", "auto"):
        if parser.has_option(SECTION, key):
            result[key] = _as_bool(
                parser.get(SECTION, key, fallback=""),
                bool(DEFAULTS[key]),
            )
    for key in ("context_before", "context_after"):
        if parser.has_option(SECTION, key):
            result[key] = _as_step_count(
                parser.get(SECTION, key, fallback=""),
                int(DEFAULTS[key]),
            )
    return result


def save_llm_config(path: os.PathLike | str, settings: Dict[str, Any]) -> None:
    """Atomically write settings to the INI file as UTF-8."""
    path = Path(path)
    parser = configparser.ConfigParser(interpolation=None)
    parser[SECTION] = {
        "base_url": str(settings.get("base_url", DEFAULTS["base_url"])),
        "api_key": str(settings.get("api_key", DEFAULTS["api_key"])),
        "model": str(settings.get("model", DEFAULTS["model"])),
        "proxy": str(settings.get("proxy", DEFAULTS["proxy"])),
        "disable_thinking": "true"
        if bool(settings.get("disable_thinking", DEFAULTS["disable_thinking"]))
        else "false",
        "auto": "true" if bool(settings.get("auto", DEFAULTS["auto"])) else "false",
        "context_before": str(
            _as_step_count(
                settings.get("context_before", DEFAULTS["context_before"]),
                int(DEFAULTS["context_before"]),
            )
        ),
        "context_after": str(
            _as_step_count(
                settings.get("context_after", DEFAULTS["context_after"]),
                int(DEFAULTS["context_after"]),
            )
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            parser.write(handle)
        os.replace(tmp_path, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
