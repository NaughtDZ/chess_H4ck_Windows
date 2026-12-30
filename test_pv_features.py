"""Shift continuation arrows and review engine-suggestion lines."""

import queue
import tkinter as tk
import types
import unittest
from unittest.mock import Mock

import chess

import config
from core import analysis
from core.board_state import BoardState
from core.engine import EngineWorker
from core.review import review_game_from_pgn
from ui.app_window import ChessOverlayApp
from ui.board_canvas import BoardCanvas
from ui.review_panel import ReviewPanel


class TestPVFormatting(unittest.TestCase):
    def test_format_pv_san_line_white_and_black_starts(self):
        board = chess.Board()
        line = analysis.format_pv_san_line(board, ["e2e4", "e7e5", "g1f3", "b8c6"])
        self.assertEqual(line, "1. e4 e5 2. Nf3 Nc6")

        after_e4 = chess.Board(
            "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        )
        line = analysis.format_pv_san_line(after_e4, ["e7e5", "g1f3"])
        self.assertEqual(line, "1... e5 2. Nf3")

    def test_format_pv_stops_on_invalid_or_limit(self):
        board = chess.Board()
        self.assertEqual(
            analysis.format_pv_san_line(board, ["e2e4", "e7e5"], 1),
            "1. e4",
        )
        self.assertEqual(
            analysis.format_pv_san_line(board, ["e2e4", "e2e4", "g1f3"]),
            "1. e4",
        )
        self.assertEqual(analysis.format_pv_san_line(board, []), "")


class TestPVEngineData(unittest.TestCase):
    def test_request_analysis_carries_multipv(self):
        worker = EngineWorker()
        worker.request_analysis("fen-1", True, multipv=3)
        task = list(worker._queue.queue)[-1]
        self.assertEqual(task[0], "analysis")
        self.assertEqual(task[1], "fen-1")
        self.assertEqual(task[-1], 3)

    def test_stockfish_returns_full_pv_and_three_lines(self):
        import os
        import time

        if not os.path.exists(config.STOCKFISH_PATH):
            self.skipTest("Stockfish binary not found")
        results = []
        worker = EngineWorker(callback=lambda *args: results.append(args))
        self.assertTrue(worker.start())
        self.addCleanup(worker.stop)
        worker.request_analysis(BoardState().get_fen(), True, multipv=3)
        for _ in range(150):
            if results:
                break
            time.sleep(0.05)
        self.assertTrue(results)
        self.assertEqual(len(results[-1]), 4)
        self.assertGreaterEqual(len(worker.latest_pv), 2)
        self.assertGreaterEqual(len(worker.latest_analysis_lines), 2)
        first = worker.latest_analysis_lines[0]
        self.assertEqual(first["pv"], worker.latest_pv)
        self.assertIn("white_cp", first)
        self.assertIn("white_mate", first)
        for line in worker.latest_analysis_lines:
            self.assertTrue(line["pv"])


class TestPVCanvas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - headless environments
            raise unittest.SkipTest(f"Tk not available: {exc}")
        cls.root.withdraw()
        try:
            cls.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        cls.root.geometry("420x420+20000+20000")

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.state = BoardState()
        self.canvas = BoardCanvas(self.root, self.state, lambda *_: None)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.root.deiconify()
        self.root.update()

    def tearDown(self):
        self.canvas.destroy()
        self.root.update()

    def test_pv_arrows_show_continuations_and_labels(self):
        pv = ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6"]
        self.canvas.set_ai_recommendation("e2", "e4")
        self.canvas.set_pv_preview(self.state.get_fen(), pv, redraw=False)
        self.canvas.shift_held = True
        self.canvas.redraw()
        arrows = self.canvas.find_withtag("pv_arrow")
        self.assertEqual(len(arrows), config.PV_PREVIEW_PLIES)
        tags = [self.canvas.gettags(item) for item in arrows]
        self.assertTrue(all("pv_ply_1" not in tag for tag in tags))
        self.assertEqual(
            {tag[-1] for tag in tags},
            {f"pv_ply_{i}" for i in range(2, config.PV_PREVIEW_PLIES + 2)},
        )
        # Labels are rectangles + text for each numbered continuation.
        self.assertEqual(len(self.canvas.find_withtag("pv_label")), 12)
        first_color = self.canvas.itemcget(arrows[0], "fill")
        self.assertEqual(
            first_color,
            self.canvas._blend(config.COLOR_BOARD_BG, config.COLOR_PV_BLACK, 0.72),
        )

    def test_shift_handlers_and_stale_fen_hide_pv(self):
        pv = ["e2e4", "e7e5", "g1f3"]
        self.canvas.set_ai_recommendation("e2", "e4")
        self.canvas.set_pv_preview(self.state.get_fen(), pv, redraw=False)
        self.canvas.redraw()
        self.assertEqual(len(self.canvas.find_withtag("pv_arrow")), 0)
        self.canvas._on_shift_press()
        self.assertTrue(self.canvas.shift_held)
        self.assertEqual(len(self.canvas.find_withtag("pv_arrow")), 2)
        self.canvas._on_shift_release()
        self.assertFalse(self.canvas.shift_held)
        self.assertEqual(len(self.canvas.find_withtag("pv_arrow")), 0)

        self.canvas.set_pv_preview("another-fen", pv, redraw=False)
        self.canvas.shift_held = True
        self.canvas.redraw()
        self.assertEqual(len(self.canvas.find_withtag("pv_arrow")), 0)

    def test_single_move_pv_has_no_extra_arrow(self):
        self.canvas.set_pv_preview(self.state.get_fen(), ["e2e4"], redraw=False)
        self.canvas.shift_held = True
        self.canvas.redraw()
        self.assertEqual(len(self.canvas.find_withtag("pv_arrow")), 0)


class TestReviewSuggestions(unittest.TestCase):
    def test_render_formats_three_lines(self):
        app = object.__new__(ChessOverlayApp)
        app._review_mode = True
        app.board_state = BoardState()
        app.review_panel = Mock()
        fen = app.board_state.get_fen()
        lines = (
            {
                "pv": ["e2e4", "e7e5", "g1f3"],
                "white_cp": 35,
                "white_mate": None,
            },
            {
                "pv": ["d2d4", "g8f6"],
                "white_cp": 20,
                "white_mate": None,
            },
        )
        app._analysis_lines_cache = (fen, lines)
        app._render_review_suggestions()
        args, kwargs = app.review_panel.set_suggestions.call_args
        suggestions = args[0]
        self.assertEqual(len(suggestions), 2)
        self.assertIn("1. e4 e5 2. Nf3", suggestions[0][0])
        self.assertIn("+0.35", suggestions[0][0])
        self.assertEqual(suggestions[0][1], "e2e4")
        self.assertEqual(suggestions[1][1], "d2d4")
        self.assertEqual(args[1], "点击任一条走第一步")

    def test_stale_cache_and_game_over_show_status(self):
        app = object.__new__(ChessOverlayApp)
        app._review_mode = True
        app.board_state = BoardState()
        app.review_panel = Mock()
        app._analysis_lines_cache = ("stale-fen", ())
        app._render_review_suggestions()
        args, _ = app.review_panel.set_suggestions.call_args
        self.assertEqual(args[0], [])
        self.assertIn("正在计算", args[1])

        fen = "7k/6Q1/6K1/8/8/8/8/8 b - - 0 2"
        app.board_state.load_position(fen)
        app._analysis_lines_cache = (fen, ({"pv": ["h8g7"]},))
        app._render_review_suggestions()
        args, _ = app.review_panel.set_suggestions.call_args
        self.assertEqual(args[0], [])
        self.assertEqual(args[1], "对局已结束")

    def test_click_plays_only_a_current_suggested_move(self):
        app = object.__new__(ChessOverlayApp)
        app._review_mode = True
        app._review_game = review_game_from_pgn("1. e4 *")
        app.board_state = BoardState()
        app._play_review_move = Mock(return_value=True)
        app._review_message = Mock()
        app._trigger_analysis = Mock()
        fen = app.board_state.get_fen()
        app._analysis_lines_cache = (
            fen,
            ({"pv": ["g1f3", "b8c6"]},),
        )
        app._on_review_suggestion_click("g1f3")
        app._play_review_move.assert_called_once()
        self.assertEqual(app._play_review_move.call_args.args[0].uci(), "g1f3")
        app._trigger_analysis.assert_not_called()

        app._play_review_move.reset_mock()
        app._on_review_suggestion_click("e2e4")
        app._play_review_move.assert_not_called()
        app._trigger_analysis.assert_called_once()

    def test_trigger_analysis_requests_three_lines_only_in_review(self):
        app = object.__new__(ChessOverlayApp)
        app.board_state = BoardState()
        app._review_mode = False
        app._cancel_deep_analysis = Mock()
        app.tablebase = Mock()
        app.tablebase.is_loaded = False
        app.canvas = Mock()
        app.engine_worker = Mock()
        app.status_bar = Mock()
        app._render_review_suggestions = Mock()
        app._analysis_cache = None
        app._trigger_analysis()
        self.assertEqual(
            app.engine_worker.request_analysis.call_args.kwargs["multipv"], 1
        )

        app._review_mode = True
        app.engine_worker.reset_mock()
        app._trigger_analysis()
        self.assertEqual(
            app.engine_worker.request_analysis.call_args.kwargs["multipv"], 3
        )
        app.canvas.set_pv_preview.assert_called()
        app._render_review_suggestions.assert_called()


class TestReviewPanelSuggestionsUi(unittest.TestCase):
    def test_three_clickable_rows(self):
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
        clicked = []
        panel = ReviewPanel(
            root,
            *([Mock()] * 3),
            Mock(),
            *([Mock()] * 9),
            on_suggestion_click=clicked.append,
        )
        panel.geometry("416x600+20000+20000")
        panel.deiconify()
        root.update()
        panel.set_suggestions(
            [
                ("白 +0.35  1. e4 e5", "e2e4"),
                ("白 +0.20  1. d4 Nf6", "d2d4"),
            ],
            "2 条",
        )
        self.assertEqual(
            [button.cget("text") for button in panel.suggestion_buttons],
            ["白 +0.35  1. e4 e5", "白 +0.20  1. d4 Nf6", "—"],
        )
        self.assertEqual(panel.suggestion_buttons[2].cget("state"), "disabled")
        panel.suggestion_buttons[0].invoke()
        panel.suggestion_buttons[1].invoke()
        self.assertEqual(clicked, ["e2e4", "d2d4"])
        panel.set_suggestions([], "对局已结束")
        self.assertTrue(
            all(
                button.cget("state") == "disabled"
                for button in panel.suggestion_buttons
            )
        )


class TestPvEventCache(unittest.TestCase):
    def test_engine_result_enqueues_pv_and_lines(self):
        app = object.__new__(ChessOverlayApp)
        app._engine_events = queue.Queue()
        app.engine_worker = types.SimpleNamespace(
            latest_pv=["e2e4", "e7e5"],
            latest_analysis_lines=[{"pv": ["e2e4", "e7e5"]}],
            latest_analysis_fen="fen",
        )
        app._on_engine_result("e2e4", "+0.3", "e2", "e4")
        event = app._engine_events.get_nowait()
        self.assertEqual(event[0], "analysis")
        self.assertEqual(event[5], "fen")
        self.assertEqual(event[6], ["e2e4", "e7e5"])
        self.assertEqual(event[7][0]["pv"], ["e2e4", "e7e5"])


if __name__ == "__main__":
    unittest.main()
