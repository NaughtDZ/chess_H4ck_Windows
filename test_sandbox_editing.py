"""Sandbox right-click pawn placement and wheel piece cycling."""

import tkinter as tk
import types
import unittest
from unittest.mock import Mock

import chess

from core.board_state import BoardState
from ui.app_window import ChessOverlayApp
from ui.board_canvas import BoardCanvas


class TestSandboxEditingCore(unittest.TestCase):
    def test_cycle_order_wraps_and_uses_same_colour(self):
        state = BoardState()
        state.toggle_sandbox()
        state.set_piece(1, 1, "P")  # b2
        expected = ["N", "B", "R", "Q", "K", "P"]
        for piece in expected:
            self.assertEqual(state.cycle_piece(1, 1, 1), piece)
            self.assertEqual(state.get_piece(1, 1), piece)
        self.assertEqual(state.get_sandbox_history()[-1].san, "切换 b2: 王 → 兵")
        self.assertEqual(state.cycle_piece(1, 1, -1), "K")
        self.assertEqual(state.get_piece(1, 1), "K")

        state.set_piece(2, 3, "p")  # c4, black
        self.assertEqual(state.cycle_piece(2, 3, 1), "n")
        self.assertEqual(state.get_piece(2, 3), "n")
        self.assertEqual(state.cycle_piece(2, 3, -1), "p")

    def test_cycle_requires_sandbox_and_piece(self):
        state = BoardState()
        self.assertIsNone(state.cycle_piece(1, 1, 1))
        state.toggle_sandbox()
        self.assertIsNone(state.cycle_piece(4, 3, 1))
        self.assertEqual(state.get_sandbox_history(), [])
        self.assertEqual(state.cycle_piece(1, 1, 0), "P")
        self.assertEqual(state.get_sandbox_history(), [])

    def test_cycle_on_promotion_square_reaches_non_king_pieces(self):
        state = BoardState()
        state.toggle_sandbox()
        state.set_piece(3, 7, "P")  # d8, white pawn
        self.assertEqual(state.cycle_piece(3, 7, 1), "N")
        self.assertEqual(state.get_piece(3, 7), "N")
        self.assertEqual(state.get_sandbox_history()[-1].san, "切换 d8: 兵 → 马")
        self.assertIn("N", state.get_fen().split()[0])
        self.assertTrue(state.undo())
        self.assertEqual(state.get_piece(3, 7), "P")

    def test_cycle_records_edit_and_undo_restores_piece(self):
        state = BoardState()
        state.toggle_sandbox()
        history_len = len(state.history)
        self.assertEqual(state.cycle_piece(4, 1, 1), "N")  # e2
        record = state.get_sandbox_history()[-1]
        self.assertTrue(record.is_edit)
        self.assertEqual(record.san, "切换 e2: 兵 → 马")
        self.assertEqual(record.fen_after, state.get_fen())
        self.assertEqual(len(state.history), history_len + 1)
        self.assertTrue(state.undo())
        self.assertEqual(state.get_piece(4, 1), "P")
        self.assertEqual(len(state.history), history_len)


class TestSandboxEditingCanvas(unittest.TestCase):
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
        self.edits = []
        self.selections = []
        self.state = BoardState()
        self.canvas = BoardCanvas(
            self.root,
            self.state,
            lambda *_: None,
            on_selection_change=lambda sq: self.selections.append(sq),
            on_board_edit=lambda sq, action, piece: self.edits.append(
                (sq, action, piece)
            ),
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.root.deiconify()
        self.root.update()

    def tearDown(self):
        self.canvas.destroy()
        self.root.update()

    def event_at(self, file_idx, rank_idx):
        x1, y1, x2, y2 = self.canvas.get_pixel_from_square(file_idx, rank_idx)
        return types.SimpleNamespace(x=(x1 + x2) / 2.0, y=(y1 + y2) / 2.0, delta=0)

    def test_right_click_empty_adds_current_turn_pawn(self):
        self.state.toggle_sandbox()
        self.state.set_turn(chess.BLACK)
        self.canvas.redraw()
        self.canvas._on_right_click(self.event_at(4, 3))  # e4
        self.assertEqual(self.state.get_piece(4, 3), "p")
        self.assertEqual(self.edits[-1], ((4, 3), "add", "p"))
        self.assertIsNone(self.canvas.selected_square)

        self.state.set_turn(chess.WHITE)
        self.canvas.redraw()
        self.canvas._on_right_click(self.event_at(4, 4))  # e5
        self.assertEqual(self.state.get_piece(4, 4), "P")
        self.assertEqual(self.edits[-1], ((4, 4), "add", "P"))
        self.assertEqual(self.state.get_sandbox_history()[-1].san, "放置 Pe5")

    def test_right_click_piece_still_deletes_and_clears_selection(self):
        self.state.toggle_sandbox()
        self.canvas.select_square((4, 1))  # e2
        self.selections.clear()
        self.canvas._on_right_click(self.event_at(4, 1))
        self.assertIsNone(self.state.get_piece(4, 1))
        self.assertIsNone(self.canvas.selected_square)
        self.assertIn(None, self.selections)
        self.assertEqual(self.edits[-1], ((4, 1), "delete", "P"))
        self.assertEqual(self.state.get_sandbox_history()[-1].san, "删除 e2")

    def test_wheel_cycles_selected_piece_forward_and_backward(self):
        self.state.toggle_sandbox()
        self.canvas.select_square((4, 1))  # e2
        self.edits.clear()
        for expected in ("N", "B", "R", "Q", "K", "P"):
            result = self.canvas._on_mouse_wheel(types.SimpleNamespace(delta=120))
            self.assertEqual(result, "break")
            self.assertEqual(self.state.get_piece(4, 1), expected)
            self.assertEqual(self.canvas.selected_square, (4, 1))
        self.assertEqual(self.edits[-1], ((4, 1), "cycle", "P"))
        self.assertEqual(
            self.canvas._on_mouse_wheel(types.SimpleNamespace(delta=-120)),
            "break",
        )
        self.assertEqual(self.state.get_piece(4, 1), "K")

    def test_wheel_does_nothing_outside_sandbox_or_without_selection(self):
        self.canvas.select_square((4, 1))
        self.assertIsNone(self.canvas._on_mouse_wheel(types.SimpleNamespace(delta=120)))
        self.assertEqual(self.state.get_piece(4, 1), "P")
        self.state.toggle_sandbox()
        self.canvas.clear_selection()
        self.assertIsNone(
            self.canvas._on_mouse_wheel(types.SimpleNamespace(delta=-120))
        )
        self.assertEqual(self.state.get_piece(4, 1), "P")

    def test_wheel_can_underpromote_a_pawn_on_the_last_rank(self):
        self.state.toggle_sandbox()
        self.state.set_piece(3, 7, "P")  # d8
        self.canvas.select_square((3, 7))
        self.edits.clear()
        self.assertEqual(
            self.canvas._on_mouse_wheel(types.SimpleNamespace(delta=120)),
            "break",
        )
        self.assertEqual(self.state.get_piece(3, 7), "N")
        self.assertEqual(self.edits[-1], ((3, 7), "cycle", "N"))
        self.assertEqual(self.state.get_sandbox_history()[-1].san, "切换 d8: 兵 → 马")


class TestSandboxEditAppMessages(unittest.TestCase):
    def make_app(self):
        app = object.__new__(ChessOverlayApp)
        app.board_state = BoardState()
        app.board_state.toggle_sandbox()
        app.canvas = Mock()
        app.canvas.selected_square = None
        app.status_bar = Mock()
        app._trigger_analysis = Mock()
        app._on_selection_change = Mock()
        return app

    def test_add_and_cycle_messages(self):
        app = self.make_app()
        app._on_sandbox_board_edited((4, 3), "add", "p")
        app.status_bar.show_key_action.assert_called_with("右键", "已添加黑兵 e4")
        app._trigger_analysis.assert_called()

        app.board_state.cycle_piece(4, 1, 1)  # e2: P -> N
        app._on_sandbox_board_edited((4, 1), "cycle", "N")
        app.status_bar.show_key_action.assert_called_with("滚轮", "切换 e2: 兵 → 马")


if __name__ == "__main__":
    unittest.main()
