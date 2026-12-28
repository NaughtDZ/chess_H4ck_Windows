"""Engine/strength settings: persistence, budgets, panel and status-bar gear."""

import configparser
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock

import config
from core import engine_settings
from core.engine import EngineWorker, analysis_limit, move_eval_limit
from ui.app_window import ChessOverlayApp
from ui.settings_panel import SettingsPanel
from ui.status_bar import StatusBar


def _config_attrs():
    return [spec.config_attr for spec in engine_settings.SETTINGS if spec.config_attr]


class ConfigSnapshotMixin:
    def setUp(self):
        self.snapshot_config()

    def snapshot_config(self):
        snapshot = {attr: getattr(config, attr) for attr in _config_attrs()}

        def restore():
            for attr, value in snapshot.items():
                setattr(config, attr, value)

        self.addCleanup(restore)


class TestEngineSettingsCore(ConfigSnapshotMixin, unittest.TestCase):
    def test_specs_and_defaults_match_config(self):
        self.assertEqual(len(engine_settings.SETTINGS), 20)
        self.assertEqual(
            set(engine_settings.DEFAULTS),
            {spec.key for spec in engine_settings.SETTINGS},
        )
        for spec in engine_settings.SETTINGS:
            self.assertTrue(spec.label)
            self.assertTrue(spec.help)
            self.assertTrue(spec.tooltip)
            if spec.config_attr:
                self.assertEqual(spec.default, getattr(config, spec.config_attr))
        depth = engine_settings.SPEC_BY_KEY["engine_default_depth"]
        self.assertIn("默认：15 层", depth.tooltip)
        self.assertIn("范围：1–80 层", depth.tooltip)

    def test_missing_file_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            self.assertEqual(
                engine_settings.load_engine_settings(path),
                engine_settings.DEFAULTS,
            )

    def test_save_load_roundtrip_with_all_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            custom = dict(engine_settings.DEFAULTS)
            custom.update(
                {
                    "ai_unlimited": True,
                    "ai_elo": 2500,
                    "engine_default_depth": 22,
                    "engine_time_limit_ms": 750,
                    "engine_threads": 4,
                    "engine_hash_mb": 128,
                    "deep_analysis_depth": 33,
                    "review_analysis_time_limit_ms": 450,
                }
            )
            written = engine_settings.save_engine_settings(custom, path)
            loaded = engine_settings.load_engine_settings(path)
            self.assertEqual(loaded, written)
            self.assertTrue(loaded["ai_unlimited"])
            self.assertEqual(loaded["ai_elo"], 2500)
            self.assertEqual(loaded["engine_default_depth"], 22)
            self.assertEqual(loaded["engine_hash_mb"], 128)
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(path, encoding="utf-8")
            self.assertEqual(
                set(parser[engine_settings.SECTION].keys()),
                set(engine_settings.DEFAULTS.keys()),
            )

    def test_unknown_keys_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            path.write_text(
                "[engine]\nengine_default_depth = 20\nfuture_option = 1\n",
                encoding="utf-8",
            )
            loaded = engine_settings.load_engine_settings(path)
            self.assertEqual(loaded["engine_default_depth"], 20)
            self.assertEqual(loaded["engine_threads"], 2)
            self.assertEqual(set(loaded), set(engine_settings.DEFAULTS))

    def test_invalid_values_fall_back_or_clamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            path.write_text(
                "\n".join(
                    [
                        "[engine]",
                        "ai_unlimited = yes",
                        "ai_elo = 99999",
                        "engine_default_depth = abc",
                        "engine_time_limit_ms = 1",
                        "engine_unlimited_depth = 9999",
                        "engine_threads = 0",
                        "engine_hash_mb = 99999",
                        "deep_analysis_depth = -5",
                        "review_analysis_time_limit_ms = nope",
                    ]
                ),
                encoding="utf-8",
            )
            loaded = engine_settings.load_engine_settings(path)
            self.assertTrue(loaded["ai_unlimited"])
            self.assertEqual(loaded["ai_elo"], config.AI_ELO_MAX)
            self.assertEqual(loaded["engine_default_depth"], 15)
            self.assertEqual(loaded["engine_time_limit_ms"], 50)
            self.assertEqual(loaded["engine_unlimited_depth"], 100)
            self.assertEqual(loaded["engine_threads"], 1)
            self.assertEqual(loaded["engine_hash_mb"], 4096)
            self.assertEqual(loaded["deep_analysis_depth"], 1)
            self.assertEqual(loaded["review_analysis_time_limit_ms"], 300)

    def test_apply_updates_config_and_search_budgets(self):
        custom = dict(engine_settings.DEFAULTS)
        custom.update(
            {
                "engine_default_depth": 4,
                "engine_time_limit_ms": 200,
                "engine_unlimited_depth": 7,
                "engine_unlimited_time_limit_ms": 800,
                "engine_move_eval_depth": 5,
                "engine_move_eval_time_limit_ms": 700,
                "engine_unlimited_move_eval_depth": 9,
                "engine_unlimited_move_eval_time_limit_ms": 900,
                "engine_threads": 3,
                "engine_hash_mb": 128,
                "deep_analysis_depth": 20,
                "deep_analysis_time_limit_ms": 9000,
                "deep_analysis_threads": 4,
                "deep_analysis_hash_mb": 256,
                "review_analysis_depth": 21,
                "review_analysis_time_limit_ms": 400,
                "review_analysis_threads": 5,
                "review_analysis_hash_mb": 512,
            }
        )
        applied = engine_settings.apply_engine_settings(custom)
        self.assertEqual(applied["engine_default_depth"], 4)
        limited = analysis_limit(False)
        self.assertEqual((limited.depth, limited.time), (4, 0.2))
        unlimited = analysis_limit(True)
        self.assertEqual((unlimited.depth, unlimited.time), (7, 0.8))
        limited_eval = move_eval_limit(False)
        self.assertEqual((limited_eval.depth, limited_eval.time), (5, 0.7))
        unlimited_eval = move_eval_limit(True)
        self.assertEqual((unlimited_eval.depth, unlimited_eval.time), (9, 0.9))
        self.assertEqual(config.ENGINE_THREADS, 3)
        self.assertEqual(config.ENGINE_HASH_MB, 128)
        self.assertEqual(config.DEEP_ANALYSIS_DEPTH, 20)
        self.assertEqual(config.DEEP_ANALYSIS_TIME_LIMIT_MS, 9000)
        self.assertEqual(config.DEEP_ANALYSIS_THREADS, 4)
        self.assertEqual(config.DEEP_ANALYSIS_HASH_MB, 256)
        self.assertEqual(config.REVIEW_ANALYSIS_DEPTH, 21)
        self.assertEqual(config.REVIEW_ANALYSIS_TIME_LIMIT_MS, 400)
        self.assertEqual(config.REVIEW_ANALYSIS_THREADS, 5)
        self.assertEqual(config.REVIEW_ANALYSIS_HASH_MB, 512)

    def test_worker_resource_task_order(self):
        worker = EngineWorker()
        worker.set_strength(True, 3000)
        worker.set_resources(4, 128)
        worker.request_analysis("fen-1", True)
        tasks = list(worker._queue.queue)
        self.assertEqual(
            [task[0] for task in tasks],
            ["set_strength", "set_resources", "analysis"],
        )
        self.assertEqual(worker.ai_elo, 3000)
        self.assertTrue(worker.ai_unlimited)
        self.assertEqual(worker.engine_threads, 4)
        self.assertEqual(worker.engine_hash_mb, 128)


class TestEngineSettingsAppCallback(ConfigSnapshotMixin, unittest.TestCase):
    def make_app(self, path):
        app = object.__new__(ChessOverlayApp)
        app.engine_settings = dict(engine_settings.DEFAULTS)
        app.engine_settings_path = path
        app.engine_worker = Mock()
        app.status_bar = Mock()
        app.canvas = Mock()
        app.canvas.selected_square = None
        app._analysis_cache = ("old",)
        app._trigger_analysis = Mock()
        app._on_selection_change = Mock()
        app._deep_analysis_running = False
        return app

    def test_apply_restarts_main_analysis_and_saves_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            app = self.make_app(path)
            custom = dict(engine_settings.DEFAULTS)
            custom.update(
                {
                    "ai_unlimited": True,
                    "ai_elo": 2000,
                    "engine_default_depth": 25,
                    "engine_threads": 4,
                    "engine_hash_mb": 128,
                }
            )
            ok, message = app._apply_engine_settings_from_panel(custom)
            self.assertTrue(ok)
            self.assertIn("重新分析", message)
            app.engine_worker.set_strength.assert_called_once_with(True, 2000)
            app.engine_worker.set_resources.assert_called_once_with(4, 128)
            app.status_bar.set_ai_strength_state.assert_called_once_with(True, 2000)
            app._trigger_analysis.assert_called_once()
            app._on_selection_change.assert_called_once()
            self.assertTrue(path.exists())
            saved = engine_settings.load_engine_settings(path)
            self.assertEqual(saved["engine_default_depth"], 25)
            self.assertEqual(saved["engine_threads"], 4)
            self.assertEqual(config.ENGINE_DEFAULT_DEPTH, 25)

    def test_deep_only_change_waits_for_next_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".engine.ini"
            app = self.make_app(path)
            first = dict(engine_settings.DEFAULTS)
            ok, _ = app._apply_engine_settings_from_panel(first)
            self.assertTrue(ok)
            app._trigger_analysis.reset_mock()
            app._on_selection_change.reset_mock()
            app.engine_worker.reset_mock()
            app.status_bar.reset_mock()

            custom = dict(app.engine_settings)
            custom["deep_analysis_depth"] = 80
            ok, message = app._apply_engine_settings_from_panel(custom)
            self.assertTrue(ok)
            self.assertIn("深度分析", message)
            self.assertIn("下次", message)
            app._trigger_analysis.assert_not_called()
            app._on_selection_change.assert_not_called()
            app.engine_worker.set_strength.assert_not_called()
            app.engine_worker.set_resources.assert_not_called()
            self.assertEqual(
                engine_settings.load_engine_settings(path)["deep_analysis_depth"],
                80,
            )


class TestSettingsPanelUi(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - headless environments
            raise unittest.SkipTest(f"Tk not available: {exc}")
        self.root.withdraw()
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.geometry("420x420+20000+20000")
        self.addCleanup(self.root.destroy)
        self.applied = []

        def on_apply(values):
            self.applied.append(values)
            return True, "已应用并保存"

        self.panel = SettingsPanel(
            self.root,
            current=engine_settings.DEFAULTS,
            on_apply=on_apply,
            elo_bounds=(1320, 3190),
        )
        self.panel.show(engine_settings.DEFAULTS)
        self.root.update()

    def test_defaults_entries_and_help_tooltips(self):
        numeric = [spec for spec in engine_settings.SETTINGS if spec.kind != "bool"]
        self.assertEqual(len(self.panel.entries), len(numeric))
        self.assertEqual(self.panel.vars["engine_default_depth"].get(), "15")
        self.assertEqual(self.panel.vars["engine_time_limit_ms"].get(), "500")
        self.assertEqual(self.panel.vars["ai_elo"].get(), "3500")
        self.assertEqual(self.panel.vars["deep_analysis_depth"].get(), "60")
        self.assertFalse(self.panel.var_unlimited.get())
        self.assertEqual(
            set(self.panel.help_labels),
            {spec.key for spec in engine_settings.SETTINGS},
        )
        for label in self.panel.help_labels.values():
            self.assertEqual(label.cget("text"), "?")
        depth_tip = self.panel.tooltip_for("engine_default_depth")
        self.assertIn("最大搜索深度", depth_tip)
        self.assertIn("默认：15 层", depth_tip)
        elo_tip = self.panel.tooltip_for("ai_elo")
        self.assertIn("1320–3190", elo_tip)
        self.panel._show_help("engine_default_depth")
        self.root.update()
        self.assertIsNotNone(self.panel._tooltip_window)
        self.assertIn("最大搜索深度", self.panel._tooltip_text)
        self.panel._hide_tooltip()
        self.assertIsNone(self.panel._tooltip_window)

    def test_apply_validation_unlimited_and_reset(self):
        self.panel.vars["engine_default_depth"].set("22")
        self.panel.var_unlimited.set(True)
        self.panel._on_unlimited_toggle()
        self.assertEqual(self.panel.entries["ai_elo"].cget("state"), "disabled")
        self.assertEqual(self.panel._on_apply(), "break")
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(self.applied[0]["engine_default_depth"], 22)
        self.assertTrue(self.applied[0]["ai_unlimited"])
        self.assertEqual(self.panel.lbl_status.cget("text"), "已应用并保存")

        self.panel.vars["engine_default_depth"].set("0")
        self.panel._on_apply()
        self.assertEqual(len(self.applied), 1)
        self.assertIn("1–80", self.panel.lbl_status.cget("text"))

        self.panel.vars["engine_default_depth"].set("")
        self.panel._on_apply()
        self.assertEqual(len(self.applied), 1)
        self.assertIn("必须是整数", self.panel.lbl_status.cget("text"))

        self.panel._on_reset()
        self.assertEqual(self.panel.vars["engine_default_depth"].get(), "15")
        self.assertFalse(self.panel.var_unlimited.get())
        self.assertEqual(self.panel.entries["ai_elo"].cget("state"), "normal")
        self.assertIn("默认值", self.panel.lbl_status.cget("text"))

    def test_show_hide_and_escape(self):
        self.assertTrue(self.panel.is_visible())
        self.assertEqual(self.panel._on_escape(), "break")
        self.assertFalse(self.panel.is_visible())
        self.panel.show(engine_settings.DEFAULTS)
        self.assertTrue(self.panel.is_visible())


class TestStatusBarGear(unittest.TestCase):
    def test_gear_button_and_strength_status(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - headless environments
            self.skipTest(str(exc))
        root.withdraw()
        try:
            root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.addCleanup(root.destroy)
        clicks = []
        bar = StatusBar(
            root,
            lambda *_: None,
            lambda *_: None,
            on_settings=lambda: clicks.append("settings"),
        )
        bar.pack(fill=tk.X)
        root.geometry("560x166+20000+20000")
        root.deiconify()
        root.update()
        self.assertTrue(bar.btn_settings.winfo_ismapped())
        bar.btn_settings.invoke()
        self.assertEqual(clicks, ["settings"])
        bar.set_ai_engine_bounds(1320, 3190)
        bar.set_ai_strength_state(True, 3500)
        self.assertEqual(bar.var_ai_strength_status.get(), "全强度")
        bar.set_ai_strength_state(False, 3500)
        self.assertEqual(bar.var_ai_strength_status.get(), "限力 3190·上限")
        bar.set_ai_strength_state(False, 2000)
        self.assertEqual(bar.var_ai_strength_status.get(), "限力 2000")


if __name__ == "__main__":
    unittest.main()
