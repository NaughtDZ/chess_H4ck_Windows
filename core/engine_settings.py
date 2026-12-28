"""Persistent engine strength and search-budget settings in ``.engine.ini``.

``config.py`` remains the single source of built-in defaults.  At runtime the
settings panel edits the values below, saves them atomically and mirrors the
engine budgets back onto the ``config`` module so every analysis worker picks
them up without restarting the application.
"""

from __future__ import annotations

import configparser
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

import config


SETTINGS_FILENAME = ".engine.ini"
SECTION = "engine"


@dataclass(frozen=True)
class SettingSpec:
    """One editable engine/strength setting and its UI metadata."""

    key: str
    config_attr: Optional[str]
    label: str
    group: str
    column: str
    default: Any
    minimum: Optional[int]
    maximum: Optional[int]
    unit: str
    help: str
    kind: str = "int"

    @property
    def tooltip(self) -> str:
        if self.kind == "bool":
            return self.help
        if self.key == "ai_elo":
            return (
                f"{self.help}\n"
                f"界面范围：{self.minimum}–{self.maximum}；默认：{self.default}。"
            )
        return (
            f"{self.help}\n"
            f"范围：{self.minimum}–{self.maximum}{self.unit}；"
            f"默认：{self.default}{self.unit}。"
        )


SETTINGS: Tuple[SettingSpec, ...] = (
    SettingSpec(
        key="ai_unlimited",
        config_attr=None,
        label="无限制（全强度）",
        group="棋力",
        column="left",
        default=bool(config.DEFAULT_AI_UNLIMITED),
        minimum=None,
        maximum=None,
        unit="",
        help=(
            "勾选后关闭 Stockfish 的 UCI_LimitStrength，不使用 ELO 限力，"
            "按引擎全强度运行；此时使用“主动分析”和“落点评分”中的"
            "“全强度”一档深度/时间预算。默认不勾选。"
        ),
        kind="bool",
    ),
    SettingSpec(
        key="ai_elo",
        config_attr=None,
        label="ELO 棋力",
        group="棋力",
        column="left",
        default=int(config.DEFAULT_AI_ELO),
        minimum=int(config.AI_ELO_MIN),
        maximum=int(config.AI_ELO_MAX),
        unit="",
        help=(
            "未勾选“无限制”时启用 UCI_LimitStrength，并把这个 ELO 作为 "
            "UCI_Elo 交给 Stockfish。界面允许 1320–3500；若超过当前引擎"
            "实际支持的上限（Stockfish 18 为 3190），会按引擎上限应用并在"
            "状态栏标注“上限”。"
        ),
    ),
    SettingSpec(
        key="engine_default_depth",
        config_attr="ENGINE_DEFAULT_DEPTH",
        label="有限档深度",
        group="主动分析",
        column="left",
        default=int(config.ENGINE_DEFAULT_DEPTH),
        minimum=1,
        maximum=80,
        unit=" 层",
        help=(
            "未勾选“无限制”时，每次局面变化后 Stockfish 主分析（AI 推荐与"
            "推荐箭头）的最大搜索深度。深度越大越准确；与时间上限同时生效，"
            "先到者停止。"
        ),
    ),
    SettingSpec(
        key="engine_time_limit_ms",
        config_attr="ENGINE_TIME_LIMIT_MS",
        label="有限档时间",
        group="主动分析",
        column="left",
        default=int(config.ENGINE_TIME_LIMIT_MS),
        minimum=50,
        maximum=60000,
        unit=" ms",
        help=(
            "未勾选“无限制”时，主分析每次最多思考的毫秒数。时间越长越强，"
            "但会推迟推荐更新和后续落点评分；与深度上限同时生效。"
        ),
    ),
    SettingSpec(
        key="engine_unlimited_depth",
        config_attr="ENGINE_UNLIMITED_DEPTH",
        label="全强度深度",
        group="主动分析",
        column="left",
        default=int(config.ENGINE_UNLIMITED_DEPTH),
        minimum=1,
        maximum=100,
        unit=" 层",
        help=(
            "勾选“无限制（全强度）”后的主分析深度上限。全强度通常使用更深"
            "预算，响应也会相应变慢。"
        ),
    ),
    SettingSpec(
        key="engine_unlimited_time_limit_ms",
        config_attr="ENGINE_UNLIMITED_TIME_LIMIT_MS",
        label="全强度时间",
        group="主动分析",
        column="left",
        default=int(config.ENGINE_UNLIMITED_TIME_LIMIT_MS),
        minimum=50,
        maximum=120000,
        unit=" ms",
        help=(
            "勾选“无限制（全强度）”后主分析的时间上限（毫秒）。"
            "与深度上限同时生效，先到者停止。"
        ),
    ),
    SettingSpec(
        key="engine_move_eval_depth",
        config_attr="ENGINE_MOVE_EVAL_DEPTH",
        label="有限档深度",
        group="落点评分",
        column="left",
        default=int(config.ENGINE_MOVE_EVAL_DEPTH),
        minimum=1,
        maximum=80,
        unit=" 层",
        help=(
            "选中棋子后，对每个合法落点做 MultiPV 评分的常规档深度上限。"
            "一次搜索覆盖所选棋子的所有候选落点；深度越高，落点评分"
            "与战术标签越可靠。"
        ),
    ),
    SettingSpec(
        key="engine_move_eval_time_limit_ms",
        config_attr="ENGINE_MOVE_EVAL_TIME_LIMIT_MS",
        label="有限档时间",
        group="落点评分",
        column="left",
        default=int(config.ENGINE_MOVE_EVAL_TIME_LIMIT_MS),
        minimum=50,
        maximum=60000,
        unit=" ms",
        help=(
            "常规档落点评分的最长思考时间（毫秒）。所有候选落点共用一次"
            "搜索；时间到后返回已经算出的结果。"
        ),
    ),
    SettingSpec(
        key="engine_unlimited_move_eval_depth",
        config_attr="ENGINE_UNLIMITED_MOVE_EVAL_DEPTH",
        label="全强度深度",
        group="落点评分",
        column="left",
        default=int(config.ENGINE_UNLIMITED_MOVE_EVAL_DEPTH),
        minimum=1,
        maximum=100,
        unit=" 层",
        help=(
            "勾选“无限制（全强度）”后，落点评分的深度上限。"
            "越大越准确，但选中棋子后的等待时间可能变长。"
        ),
    ),
    SettingSpec(
        key="engine_unlimited_move_eval_time_limit_ms",
        config_attr="ENGINE_UNLIMITED_MOVE_EVAL_TIME_LIMIT_MS",
        label="全强度时间",
        group="落点评分",
        column="left",
        default=int(config.ENGINE_UNLIMITED_MOVE_EVAL_TIME_LIMIT_MS),
        minimum=50,
        maximum=120000,
        unit=" ms",
        help=(
            "勾选“无限制（全强度）”后，落点评分的最长时间（毫秒）。与深度上限同时生效。"
        ),
    ),
    SettingSpec(
        key="engine_threads",
        config_attr="ENGINE_THREADS",
        label="线程数",
        group="引擎资源",
        column="right",
        default=int(config.ENGINE_THREADS),
        minimum=1,
        maximum=64,
        unit=" 线程",
        help=(
            "主引擎（实时推荐与落点评分共用）使用的 CPU 线程数。线程越多"
            "搜索越快，但会占用更多 CPU，可能影响底层棋盘或悬浮窗的流畅度。"
        ),
    ),
    SettingSpec(
        key="engine_hash_mb",
        config_attr="ENGINE_HASH_MB",
        label="置换表大小",
        group="引擎资源",
        column="right",
        default=int(config.ENGINE_HASH_MB),
        minimum=16,
        maximum=4096,
        unit=" MB",
        help=(
            "主引擎的置换表大小（MB）。增大能减少重复搜索、改善中后盘分析，"
            "但会占用更多内存。"
        ),
    ),
    SettingSpec(
        key="deep_analysis_depth",
        config_attr="DEEP_ANALYSIS_DEPTH",
        label="最大深度",
        group="深度分析",
        column="right",
        default=int(config.DEEP_ANALYSIS_DEPTH),
        minimum=1,
        maximum=120,
        unit=" 层",
        help=("点击“深度分析”后独立全强度引擎的最大搜索深度。找到强制将杀会提前结束。"),
    ),
    SettingSpec(
        key="deep_analysis_time_limit_ms",
        config_attr="DEEP_ANALYSIS_TIME_LIMIT_MS",
        label="时间上限",
        group="深度分析",
        column="right",
        default=int(config.DEEP_ANALYSIS_TIME_LIMIT_MS),
        minimum=1000,
        maximum=600000,
        unit=" ms",
        help=(
            "手动“深度分析”的最长思考时间（毫秒）。时间到或达到深度上限"
            "即停止；再次点击“停止深度”可手动终止。"
        ),
    ),
    SettingSpec(
        key="deep_analysis_threads",
        config_attr="DEEP_ANALYSIS_THREADS",
        label="线程数",
        group="深度分析",
        column="right",
        default=int(config.DEEP_ANALYSIS_THREADS),
        minimum=1,
        maximum=64,
        unit=" 线程",
        help=("“深度分析”独立 Stockfish 进程使用的 CPU 线程数；与主分析线程分开计算。"),
    ),
    SettingSpec(
        key="deep_analysis_hash_mb",
        config_attr="DEEP_ANALYSIS_HASH_MB",
        label="置换表大小",
        group="深度分析",
        column="right",
        default=int(config.DEEP_ANALYSIS_HASH_MB),
        minimum=16,
        maximum=4096,
        unit=" MB",
        help="“深度分析”独立 Stockfish 进程的置换表大小（MB）。",
    ),
    SettingSpec(
        key="review_analysis_depth",
        config_attr="REVIEW_ANALYSIS_DEPTH",
        label="每步深度",
        group="复盘预分析",
        column="right",
        default=int(config.REVIEW_ANALYSIS_DEPTH),
        minimum=1,
        maximum=80,
        unit=" 层",
        help=(
            "复盘“全流程预分析”中每一步棋的搜索深度上限。它使用单独的 "
            "Stockfish 进程，不会阻塞实时落点评分。"
        ),
    ),
    SettingSpec(
        key="review_analysis_time_limit_ms",
        config_attr="REVIEW_ANALYSIS_TIME_LIMIT_MS",
        label="每步时间",
        group="复盘预分析",
        column="right",
        default=int(config.REVIEW_ANALYSIS_TIME_LIMIT_MS),
        minimum=50,
        maximum=60000,
        unit=" ms",
        help=(
            "复盘全流程预分析中每一步棋的最长思考时间（毫秒）。步数较多的"
            "对局会按“每步时间 × 步数”累积耗时。"
        ),
    ),
    SettingSpec(
        key="review_analysis_threads",
        config_attr="REVIEW_ANALYSIS_THREADS",
        label="线程数",
        group="复盘预分析",
        column="right",
        default=int(config.REVIEW_ANALYSIS_THREADS),
        minimum=1,
        maximum=64,
        unit=" 线程",
        help="复盘全流程预分析进程使用的 CPU 线程数。",
    ),
    SettingSpec(
        key="review_analysis_hash_mb",
        config_attr="REVIEW_ANALYSIS_HASH_MB",
        label="置换表大小",
        group="复盘预分析",
        column="right",
        default=int(config.REVIEW_ANALYSIS_HASH_MB),
        minimum=16,
        maximum=4096,
        unit=" MB",
        help="复盘全流程预分析进程的置换表大小（MB）。",
    ),
)

DEFAULTS: Dict[str, Any] = {spec.key: spec.default for spec in SETTINGS}
SPEC_BY_KEY: Dict[str, SettingSpec] = {spec.key: spec for spec in SETTINGS}

AI_KEYS = frozenset({"ai_unlimited", "ai_elo"})
MAIN_KEYS = AI_KEYS | frozenset(
    {
        "engine_default_depth",
        "engine_time_limit_ms",
        "engine_unlimited_depth",
        "engine_unlimited_time_limit_ms",
        "engine_move_eval_depth",
        "engine_move_eval_time_limit_ms",
        "engine_unlimited_move_eval_depth",
        "engine_unlimited_move_eval_time_limit_ms",
        "engine_threads",
        "engine_hash_mb",
    }
)
DEEP_KEYS = frozenset(
    {
        "deep_analysis_depth",
        "deep_analysis_time_limit_ms",
        "deep_analysis_threads",
        "deep_analysis_hash_mb",
    }
)
REVIEW_KEYS = frozenset(
    {
        "review_analysis_depth",
        "review_analysis_time_limit_ms",
        "review_analysis_threads",
        "review_analysis_hash_mb",
    }
)


def get_engine_settings_path(
    app_dir: Optional[os.PathLike | str] = None,
) -> Path:
    """Return ``<program directory>/.engine.ini``."""
    if app_dir is not None:
        return Path(app_dir) / SETTINGS_FILENAME
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / SETTINGS_FILENAME
    return Path(__file__).resolve().parent.parent / SETTINGS_FILENAME


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    try:
        states = configparser.ConfigParser.BOOLEAN_STATES
        return bool(states[str(value).strip().lower()])
    except Exception:
        return default


def _as_int(value: Any, spec: SettingSpec) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return int(spec.default)
    if spec.minimum is not None:
        number = max(int(spec.minimum), number)
    if spec.maximum is not None:
        number = min(int(spec.maximum), number)
    return number


def normalize_engine_settings(
    settings: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Merge with defaults, coerce types and clamp every numeric setting."""
    source: Mapping[str, Any] = settings or {}
    result: Dict[str, Any] = {}
    for spec in SETTINGS:
        if spec.key not in source:
            result[spec.key] = spec.default
        elif spec.kind == "bool":
            result[spec.key] = _as_bool(source[spec.key], bool(spec.default))
        else:
            result[spec.key] = _as_int(source[spec.key], spec)
    return result


def load_engine_settings(
    path: Optional[os.PathLike | str] = None,
) -> Dict[str, Any]:
    """Load ``.engine.ini``; missing/invalid entries fall back to defaults."""
    config_path = Path(path) if path is not None else get_engine_settings_path()
    if not config_path.exists():
        return dict(DEFAULTS)
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(config_path, encoding="utf-8")
    except Exception:
        return dict(DEFAULTS)
    if not parser.has_section(SECTION):
        return dict(DEFAULTS)
    loaded: Dict[str, Any] = {}
    for spec in SETTINGS:
        if parser.has_option(SECTION, spec.key):
            loaded[spec.key] = parser.get(SECTION, spec.key, fallback="")
    return normalize_engine_settings(loaded)


def save_engine_settings(
    settings: Mapping[str, Any],
    path: Optional[os.PathLike | str] = None,
) -> Dict[str, Any]:
    """Atomically write normalized settings and return the written values."""
    config_path = Path(path) if path is not None else get_engine_settings_path()
    normalized = normalize_engine_settings(settings)
    parser = configparser.ConfigParser(interpolation=None)
    section: Dict[str, str] = {}
    for spec in SETTINGS:
        value = normalized[spec.key]
        if spec.kind == "bool":
            section[spec.key] = "true" if value else "false"
        else:
            section[spec.key] = str(int(value))
    parser[SECTION] = section
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_name(config_path.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            parser.write(handle)
        os.replace(tmp_path, config_path)
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
    return normalized


def apply_engine_settings(
    settings: Optional[Mapping[str, Any]],
    config_module: Any = config,
) -> Dict[str, Any]:
    """Mirror normalized settings onto the runtime ``config`` attributes."""
    normalized = normalize_engine_settings(settings)
    for spec in SETTINGS:
        if spec.config_attr:
            setattr(config_module, spec.config_attr, normalized[spec.key])
    return normalized
