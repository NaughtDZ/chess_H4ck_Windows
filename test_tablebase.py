"""Syzygy settings, probe result formatting and UI integration."""

import queue
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

import chess

from core.tablebase import (
    SyzygyTablebase,
    TablebaseResult,
    engine_tablebase_options,
    load_tablebase_path,
    save_tablebase_path,
    scan_tablebase_directory,
)
from ui.app_window import ChessOverlayApp
from ui.status_bar import StatusBar


class TestTablebaseCore(unittest.TestCase):
    def test_scan_and_engine_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(scan_tablebase_directory(str(folder)))
            (folder / "KRvK.rtbw").write_bytes(b"dummy")
            (folder / "KRPvKR.rtbz").write_bytes(b"dummy")
            info = scan_tablebase_directory(str(folder))
            self.assertIsNotNone(info)
            self.assertEqual(info.max_pieces, 5)
            self.assertEqual((info.wdl_files, info.dtz_files), (1, 1))
            options = engine_tablebase_options(str(folder))
            self.assertEqual(options["SyzygyPath"], str(folder.resolve()))
            self.assertTrue(options["Syzygy50MoveRule"])
            self.assertEqual(engine_tablebase_options(None)["SyzygyPath"], "<empty>")

    def test_path_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_tablebase_path(tmp), "")
            save_tablebase_path("/tmp/syzygy", tmp)
            self.assertEqual(load_tablebase_path(tmp), "/tmp/syzygy")
            save_tablebase_path("", tmp)
            self.assertEqual(load_tablebase_path(tmp), "")

    def test_result_texts(self):
        wb = chess.Board("8/8/8/3k4/8/8/8/4K2R w - - 0 1")
        result = SyzygyTablebase._make_result(wb, 2, 27, 3, 5, False)
        self.assertEqual(result.text, "TB 白胜 · DTZ 27")
        self.assertEqual(result.outcome, "白胜")
        self.assertIn("白方必胜", result.detail)
        bb = chess.Board("8/8/8/3k4/8/8/8/4K2R b - - 0 1")
        result = SyzygyTablebase._make_result(bb, -2, -28, 3, 5, False)
        self.assertEqual(result.text, "TB 白胜 · DTZ 28")
        draw = SyzygyTablebase._make_result(
            chess.Board("8/8/8/3k4/8/8/8/4K3 w - - 0 1"), 0, 0, 2, 5, False
        )
        self.assertEqual(draw.text, "TB 和棋")
        cursed = SyzygyTablebase._make_result(wb, 1, 105, 3, 5, False)
        self.assertIn("*", cursed.text)
        self.assertTrue(cursed.cursed)
        self.assertIn("50 步规则", cursed.detail)
        fallback = SyzygyTablebase._make_result(wb, 2, None, 3, 5, True)
        self.assertIn("清除易位权", fallback.detail)

    def test_real_probe_when_fixture_available(self):
        import os

        folder = os.environ.get("CHESS_SYZYGY_TEST_DIR", "")
        if not folder:
            self.skipTest("set CHESS_SYZYGY_TEST_DIR to run real Syzygy probe")
        tb = SyzygyTablebase()
        try:
            info = tb.load(folder)
            self.assertIsNotNone(info)
            result = tb.probe("8/8/8/3k4/8/8/8/4K2R w - - 0 1")
            self.assertIsNotNone(result)
            self.assertEqual(result.outcome, "白胜")
            self.assertGreater(result.dtz, 0)
        finally:
            tb.close()


class TestTablebaseUi(unittest.TestCase):
    def test_status_button(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        clicked = []
        bar = StatusBar(
            root,
            lambda *_: None,
            lambda *_: None,
            on_tablebase=lambda: clicked.append(True),
        )
        bar.pack(fill=tk.X)
        root.geometry("560x166+5000+5000")
        root.deiconify()
        root.update()
        self.assertEqual(bar.btn_tablebase.cget("text"), "残局库")
        bar.btn_tablebase.invoke()
        self.assertEqual(clicked, [True])
        bar.set_tablebase_status(True)
        self.assertEqual(bar.btn_tablebase.cget("text"), "残局库✓")
        bar.set_tablebase_status(False)
        self.assertEqual(bar.btn_tablebase.cget("text"), "残局库")

    def test_engine_result_keeps_tablebase_eval(self):
        from core.board_state import BoardState

        app = object.__new__(ChessOverlayApp)
        app._engine_events = queue.Queue()
        app._deep_analysis_job = None
        app._deep_analysis_running = False
        app._deep_analysis_result_fen = None
        app.board_state = BoardState()
        fen = app.board_state.get_fen()
        app._tablebase_fen = fen
        app._tablebase_result = TablebaseResult(
            fen=fen,
            pieces=3,
            max_pieces=5,
            wdl=2,
            dtz=27,
            outcome="白胜",
            text="TB 白胜 · DTZ 27",
            detail="Syzygy 残局库：白方必胜",
        )
        app._render_analysis_ui = lambda: None
        app._update_ui_with_analysis = lambda *args: setattr(
            app, "_analysis_cache", (fen, *args)
        )
        app.after = lambda *_: None
        app._engine_events.put(("analysis", "e2e4", "+0.30 · d15", "e2", "e4", fen))
        app._poll_engine_events()
        self.assertEqual(app._analysis_cache[1], "e2e4")
        self.assertEqual(app._analysis_cache[2], "TB 白胜 · DTZ 27")

    def test_prompt_mentions_tablebase(self):
        from core.llm_assist import build_position_messages

        context = {
            "fen": "8/8/8/3k4/8/8/8/4K2R w - - 0 1",
            "side_to_move": "白方",
            "player_color": "未指定（复盘）",
            "board_ascii": "(board)",
            "engine_best_move": "h1h4",
            "engine_eval": "TB 白胜 · DTZ 27",
            "window_mode": "live",
            "context_before_limit": 0,
            "window_before_moves": [],
            "move_count": 0,
            "is_initial_position": False,
            "is_sandbox": True,
            "is_review": False,
        }
        user = build_position_messages(context)[1]["content"]
        self.assertIn("【Syzygy 残局库结果】", user)
        self.assertIn("残局库结论（白方视角）：白胜 · DTZ 27", user)
        self.assertIn("不代表精确将杀步数", user)
