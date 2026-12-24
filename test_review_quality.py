import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import chess
from core.board_state import BoardState
from core.review import ReviewError, review_game_from_pgn, review_game_to_pgn
from ui.review_panel import ReviewPanel
from ui.llm_panel import LLMPanel


class QualityTests(unittest.TestCase):
    def play(self, state, line):
        board = chess.Board(state.get_fen())
        for u in line.split():
            board.push_uci(u)
            self.assertTrue(
                state.move_piece(
                    state.algebraic_to_coords(u[:2]), state.algebraic_to_coords(u[2:])
                )
            )
            self.assertEqual(state.get_fen(), board.fen())

    def test_en_passant_and_undo(self):
        state = BoardState()
        self.play(state, "e2e4 a7a6 e4e5 d7d5 e5d6")
        self.assertEqual(state.move_history[-1].captured, "p")
        self.assertTrue(state.undo())
        self.assertIn(" d6 ", state.get_fen())
        self.play(state, "e5d6")

    def test_rook_return_and_castle(self):
        state = BoardState()
        self.play(state, "h2h4 a7a6 h1h3 a6a5 h3h1")
        self.assertFalse(
            state.get_board_copy().has_kingside_castling_rights(chess.WHITE)
        )
        state.reset()
        self.play(state, "e2e4 e7e5 g1f3 b8c6 f1e2 g8f6 e1g1")

    def test_invalid_destination(self):
        state = BoardState()
        self.assertFalse(state.move_piece((0, 1), (0, 8)))
        self.assertFalse(state.history)

    def test_invalid_export_never_truncates(self):
        game = review_game_from_pgn("1. e4 e5 *")
        game.moves[-1].uci = "a7a3"
        with self.assertRaises(ReviewError):
            review_game_to_pgn(game)

    def test_partial_import(self):
        with (
            self.assertLogs("chess.pgn", level="ERROR"),
            self.assertRaises(ReviewError),
        ):
            review_game_from_pgn("1. e4 e5 2. Bh6 *")

    def test_quality_nags(self):
        game = review_game_from_pgn("1. e4 $1 e5 $2 2. Nf3 $3 Nc6 $4 *")
        result = review_game_from_pgn(review_game_to_pgn(game))
        self.assertEqual([m.annotation for m in result.moves], ["!", "?", "!!", "??"])

    def test_cancelled_worker_cannot_mutate_same_game(self):
        import queue
        from ui.app_window import ChessOverlayApp

        a = object.__new__(ChessOverlayApp)
        a._review_mode = True
        a._review_game = review_game_from_pgn("1. e4 $1 e5 *")
        a._review_analysis_running = False
        a._review_analysis_stop = None
        a._review_analysis_job_id = 0
        a._engine_events = queue.Queue()
        a.review_panel = Mock()
        a._ensure_review_panel = lambda: a.review_panel
        a._review_message = Mock()
        a.after = Mock()
        with patch("ui.app_window.threading.Thread") as worker:
            a._start_review_analysis()
            job, isolated, stop = worker.call_args.kwargs["args"]
            a._cancel_review_analysis()
            self.assertTrue(stop.is_set())
            isolated.moves[1].annotation = "??"
            a._engine_events.put(
                ("review_analysis_progress", job, 2, 2, isolated.moves[1])
            )
            a._poll_engine_events()
            self.assertEqual([m.annotation for m in a._review_game.moves], ["!", ""])

    def test_panels_offscreen(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        calls = []
        game = review_game_from_pgn("1. e4 $1 e5 $2 2. Nf3 $3 Nc6 $4 *")
        p = ReviewPanel(root, *([Mock()] * 3), calls.append, *([Mock()] * 9))
        p.geometry("416x600+5000+5000")
        p.deiconify()
        p.set_game(game, 1)
        p.set_progress(2, 4)
        p._jump_mistake()
        self.assertEqual(calls, [2])
        p.set_variation(game.records_at(2), 1, 0)
        p._jump_mistake()
        self.assertEqual(calls, [2])
        p.update()
        self.assertGreater(p.progress.winfo_width(), 100)
        self.assertTrue(p.btn_end.winfo_ismapped())
        self.assertGreaterEqual(p.btn_end.winfo_width(), p.btn_end.winfo_reqwidth())
        p.move_list.selection_clear(0, tk.END)
        p.move_list.selection_set(3)
        game.moves[1].annotation = "??"
        p.update_move_annotation(2)
        self.assertEqual(p.move_list.curselection(), (3,))
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "ui.llm_panel.get_llm_config_path", return_value=Path(tmp) / "test.ini"
            ),
        ):
            q = LLMPanel(root, lambda: {"fen": game.fen_at(1), "window_mode": "live"})
            q.geometry("456x580+5000+5000")
            q.deiconify()
            q.update()
            self.assertTrue(q.btn_stop.winfo_ismapped())
            self.assertGreaterEqual(
                q.btn_summary.winfo_width(), q.btn_summary.winfo_reqwidth()
            )
            with patch.object(q, "_start_request") as send:
                q._preview_context()
                send.assert_not_called()
                self.assertFalse(q.pages)
