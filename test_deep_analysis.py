"""Depth/mate metadata, manual deep search and UI status integration."""

import os
import queue
import threading
import time
import tkinter as tk
import unittest

import chess
import chess.engine

from config import STOCKFISH_PATH
from core.board_state import BoardState
from core.deep_analysis import DeepAnalysisWorker, parse_deep_info
from ui.app_window import ChessOverlayApp
from ui.status_bar import StatusBar


class TestParseDeepInfo(unittest.TestCase):
    def test_score_depth_and_pv(self):
        board = chess.Board()
        info = {
            "depth": 32,
            "score": chess.engine.PovScore(chess.engine.Cp(123), chess.WHITE),
            "pv": [chess.Move.from_uci("e2e4"), chess.Move.from_uci("e7e5")],
        }
        result = parse_deep_info(board, info, elapsed=1.5)
        self.assertEqual(result["depth"], 32)
        self.assertEqual(result["eval_str"], "+1.23")
        self.assertEqual(result["best_move"], "e2e4")
        self.assertEqual((result["from_sq"], result["to_sq"]), ("e2", "e4"))
        self.assertEqual(result["pv"], ["e2e4", "e7e5"])
        self.assertEqual(result["elapsed"], 1.5)

    def test_mate_from_white_perspective(self):
        board = chess.Board()
        info = {
            "depth": 24,
            "score": chess.engine.PovScore(chess.engine.Mate(16), chess.WHITE),
            "pv": [chess.Move.from_uci("h1h4")],
        }
        result = parse_deep_info(board, info)
        self.assertIsNone(result["white_cp"])
        self.assertEqual(result["white_mate"], 16)
        self.assertEqual(result["eval_str"], "杀棋 #16")


class TestDeepAnalysisWorker(unittest.TestCase):
    def setUp(self):
        if not os.path.exists(STOCKFISH_PATH):
            self.skipTest("Stockfish binary not found")

    def test_mate_found_stops_early(self):
        # White has Ra8#.  The worker should prove mate and stop well before
        # the 5 second budget instead of waiting for the clock.
        fen = "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"
        done = threading.Event()
        final = []

        def on_done(job, result):
            final.append(result)
            done.set()

        worker = DeepAnalysisWorker(on_done=on_done)
        started = time.monotonic()
        worker.start(fen, time_limit_s=5.0, depth=60)
        self.assertTrue(done.wait(timeout=5.0))
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 4.0)
        self.assertEqual(final[-1]["white_mate"], 1)
        self.assertGreaterEqual(final[-1]["depth"], 1)

    def test_progress_and_cancel(self):
        progress = []
        cancelled = threading.Event()
        worker = DeepAnalysisWorker(
            on_progress=lambda job, result: progress.append(result),
            on_cancelled=lambda job: cancelled.set(),
        )
        worker.start(chess.STARTING_FEN, time_limit_s=10.0, depth=60)
        time.sleep(0.25)
        worker.stop()
        self.assertTrue(cancelled.wait(timeout=4.0))
        self.assertIsInstance(progress, list)
        if progress:
            self.assertIn("depth", progress[-1])


class TestDeepUi(unittest.TestCase):
    def test_status_bar_button_and_eval_depth(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        clicks = []
        bar = StatusBar(
            root,
            lambda *_: None,
            lambda *_: None,
            on_deep_analysis=lambda: clicks.append("deep"),
        )
        bar.pack(fill=tk.X)
        root.geometry("560x166+5000+5000")
        root.deiconify()
        root.update()
        self.assertTrue(bar.btn_deep_analysis.winfo_ismapped())
        bar.btn_deep_analysis.invoke()
        self.assertEqual(clicks, ["deep"])
        bar.set_deep_analysis_running(True)
        self.assertEqual(bar.btn_deep_analysis.cget("text"), "停止深度")
        bar.set_deep_analysis_running(False)
        self.assertEqual(bar.btn_deep_analysis.cget("text"), "深度分析")
        bar.update_ai_analysis("e2e4", "+0.35 · d15", True)
        self.assertEqual(bar.var_eval.get(), "白 +0.35 · d15")
        bar.update_ai_analysis("h1h4", "杀棋 #16 · d24", True, sandbox=True)
        self.assertEqual(bar.var_eval.get(), "白杀 #16 · d24")
        bar.update_ai_analysis("h1h4", "杀棋 #-3 · d24", True, sandbox=True)
        self.assertEqual(bar.var_eval.get(), "黑杀 #3 · d24")

    def test_deep_event_wins_over_shallow_result(self):
        app = object.__new__(ChessOverlayApp)
        app._engine_events = queue.Queue()
        app._deep_analysis_job = 7
        app._deep_analysis_running = True
        app._deep_analysis_result_fen = None
        app.board_state = BoardState()
        fen = app.board_state.get_fen()
        app._render_analysis_ui = lambda: None
        app._update_ui_with_analysis = lambda *args: setattr(
            app, "_analysis_cache", (fen, *args)
        )
        app.status_bar = type(
            "Bar",
            (),
            {
                "set_deep_analysis_running": lambda self, running: None,
                "show_key_action": lambda self, *args: None,
            },
        )()
        app._notify_llm_analysis_updated = lambda: None
        app.after = lambda *_: None
        result = {
            "fen": fen,
            "depth": 32,
            "eval_str": "杀棋 #16",
            "best_move": "e2e4",
            "from_sq": "e2",
            "to_sq": "e4",
            "elapsed": 3.2,
        }
        app._poll_engine_events()
        app._engine_events.put(("deep_progress", 7, result))
        # Drain directly: _poll_engine_events had been scheduled once.
        app._poll_engine_events()
        self.assertIn("杀棋 #16", app._analysis_cache[2])
        self.assertIn("d32", app._analysis_cache[2])
        app._engine_events.put(("analysis", "g1f3", "+0.10 · d15", "g1", "f3", fen))
        app._poll_engine_events()
        self.assertIn("杀棋 #16", app._analysis_cache[2])
        app.after = lambda *_: None
