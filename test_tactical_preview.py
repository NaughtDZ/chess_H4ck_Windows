"""Hover tactical preview: move effects and on-board overlay rendering."""

import tkinter as tk
import types
import unittest

import chess

from core.board_state import BoardState
from core.tactical_preview import attackers_of_square, preview_move
from ui.board_canvas import BoardCanvas


FEN_CONTESTED = "4k3/8/2p5/8/4P3/8/8/4K3 w - - 0 1"
FEN_PIN = "4k3/8/4r3/8/8/8/8/K6R w - - 0 1"
FEN_DEFEND = "4k3/8/8/8/4P3/8/R7/5BK1 w - - 0 1"
FEN_DISCOVERED = "4k3/8/8/3r4/8/3B4/8/3R3K w - - 0 1"
FEN_FORK = "2q1k3/8/8/8/4N3/8/8/4K3 w - - 0 1"
FEN_MATE = "7k/5Q2/6K1/8/8/8/8/8 w - - 0 1"
FEN_START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def _names(squares):
    return {chess.square_name(square) for square in squares}


class TestTacticalPreviewCore(unittest.TestCase):
    def test_attackers_of_square_include_both_colors(self):
        board = chess.Board(FEN_CONTESTED)
        self.assertEqual(_names(attackers_of_square(board, chess.D5)), {"e4", "c6"})
        self.assertEqual(attackers_of_square(board, chess.A8), ())

    def test_pin_is_detected_and_reported(self):
        board = chess.Board(FEN_PIN)
        preview = preview_move(board, chess.Move.from_uci("h1e1"))
        self.assertIsNotNone(preview)
        self.assertEqual(_names(preview.pins), {"e6"})
        self.assertIn(chess.E6, preview.attacks)
        self.assertEqual(preview.move_uci, "h1e1")
        self.assertIn("牵1", preview.summary)
        self.assertEqual(preview.summary, "单步: 掩1 牵1")
        self.assertFalse(preview.is_check)
        self.assertFalse(preview.is_fork)

    def test_defends_and_defended_by(self):
        board = chess.Board(FEN_DEFEND)
        preview = preview_move(board, chess.Move.from_uci("a2e2"))
        self.assertIsNotNone(preview)
        self.assertEqual(_names(preview.defends), {"e4"})
        self.assertEqual(_names(preview.defended_by), {"f1"})
        self.assertEqual(preview.attacks, ())
        self.assertEqual(preview.summary, "单步: 掩1 被掩1")

    def test_discovered_attack(self):
        board = chess.Board(FEN_DISCOVERED)
        preview = preview_move(board, chess.Move.from_uci("d3e4"))
        self.assertIsNotNone(preview)
        self.assertEqual(
            {
                (chess.square_name(a), chess.square_name(b))
                for a, b in preview.discovered
            },
            {("d1", "d5")},
        )
        self.assertIn(chess.D5, preview.attacks)
        self.assertEqual(_names(preview.defends), {"h1"})
        self.assertIn("闪1", preview.summary)

    def test_check_fork_and_checkmate(self):
        fork = preview_move(chess.Board(FEN_FORK), chess.Move.from_uci("e4d6"))
        self.assertIsNotNone(fork)
        self.assertTrue(fork.is_check)
        self.assertTrue(fork.is_fork)
        self.assertFalse(fork.is_checkmate)
        self.assertEqual(_names(fork.attacks), {"c8", "e8"})
        self.assertEqual(fork.summary, "单步: 将军 叉 攻2")

        mate = preview_move(chess.Board(FEN_MATE), chess.Move.from_uci("f7g7"))
        self.assertIsNotNone(mate)
        self.assertTrue(mate.is_checkmate)
        self.assertFalse(mate.is_fork)
        self.assertIn("将杀", mate.summary)

    def test_quiet_move_and_illegal_move(self):
        board = chess.Board(FEN_CONTESTED)
        quiet = preview_move(board, chess.Move.from_uci("e4e5"))
        self.assertIsNotNone(quiet)
        self.assertEqual(quiet.summary, "单步: 无明显战术")
        self.assertIsNone(preview_move(board, chess.Move.from_uci("e4e7")))
        self.assertIsNone(preview_move(board, chess.Move.from_uci("c6d5")))

    def test_castling_rook_is_not_reported_as_discovered(self):
        board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        preview = preview_move(board, chess.Move.from_uci("e1g1"))
        self.assertIsNotNone(preview)
        self.assertEqual(preview.discovered, ())


class TestTacticalOverlayCanvas(unittest.TestCase):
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
        self.canvas = BoardCanvas(self.root, BoardState(), lambda *_: None)
        self.canvas.pack(fill="both", expand=True)
        self.root.deiconify()
        self.root.update()

    def tearDown(self):
        self.canvas.destroy()
        self.root.update()

    # ------------------------------------------------------------------
    def load(self, fen):
        self.canvas.board_state.load_position(fen)
        self.canvas.selected_square = None
        self.canvas.hover_square = None
        self.canvas.ctrl_held = False
        self.canvas.redraw()

    def hover(self, file_idx, rank_idx):
        self.canvas.hover_square = (file_idx, rank_idx)
        self.canvas._refresh_tactical_overlay()

    def select(self, file_idx, rank_idx):
        self.canvas.selected_square = (file_idx, rank_idx)
        self.canvas.redraw()

    def legend_texts(self):
        return [
            self.canvas.itemcget(item, "text")
            for item in self.canvas.find_withtag("tactical_legend")
            if self.canvas.type(item) == "text"
        ]

    def card_texts(self):
        return [
            self.canvas.itemcget(item, "text")
            for item in self.canvas.find_withtag("hover_card")
            if self.canvas.type(item) == "text"
        ]

    # ------------------------------------------------------------------
    def test_hover_crosshair_and_ctrl_attackers(self):
        self.load(FEN_CONTESTED)
        self.hover(3, 4)  # d5
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 0)

        self.canvas._on_ctrl_press()
        self.assertTrue(self.canvas.ctrl_held)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 2)
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)
        self.assertIn("Ctrl 可攻击此格 2", self.legend_texts())

        # Windows may still report the Control bit on the release event.
        self.canvas._on_ctrl_release(types.SimpleNamespace(state=0x4))
        self.assertFalse(self.canvas.ctrl_held)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 0)
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)

    def test_motion_event_tracks_hover_and_ctrl_state(self):
        self.load(FEN_CONTESTED)
        x1, y1, x2, y2 = self.canvas.get_pixel_from_square(3, 4)
        event = types.SimpleNamespace(x=(x1 + x2) / 2.0, y=(y1 + y2) / 2.0, state=0x4)
        self.canvas._on_mouse_move(event)
        self.assertEqual(self.canvas.hover_square, (3, 4))
        self.assertTrue(self.canvas.ctrl_held)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 2)

        event.state = 0
        self.canvas._on_mouse_move(event)
        self.assertFalse(self.canvas.ctrl_held)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 0)

        self.canvas._on_mouse_leave()
        self.assertIsNone(self.canvas.hover_square)
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 0)

    def test_quiet_legal_move_shows_crosshair_and_summary_only(self):
        self.load(FEN_START)
        self.select(4, 1)  # e2
        self.hover(4, 3)  # e4
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)
        for tag in (
            "tactical_attacker",
            "tactical_attack",
            "tactical_defend",
            "tactical_defended_by",
            "tactical_pin",
            "tactical_discovered",
        ):
            self.assertEqual(len(self.canvas.find_withtag(tag)), 0, tag)
        self.assertIn("无明显单步战术", self.legend_texts())
        self.assertIn("单步: 无明显战术", " ".join(self.card_texts()))

    def test_illegal_hover_has_crosshair_but_no_move_analysis(self):
        self.load(FEN_START)
        self.select(4, 1)  # e2
        self.hover(4, 4)  # e5 is not reachable from e2
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)
        for tag in (
            "tactical_attacker",
            "tactical_attack",
            "tactical_defend",
            "tactical_defended_by",
            "tactical_pin",
            "tactical_discovered",
        ):
            self.assertEqual(len(self.canvas.find_withtag(tag)), 0, tag)
        preview = self.canvas._tactical_preview_for_hover(
            self.canvas.board_state.get_board_copy()
        )
        self.assertIsNone(preview)

    def test_pin_move_draws_pin_and_defend_arrows(self):
        self.load(FEN_PIN)
        self.select(7, 0)  # h1
        self.hover(4, 0)  # e1
        self.assertEqual(len(self.canvas.find_withtag("tactical_pin")), 1)
        # The pinned rook is also attacked, but the purple pin arrow covers it.
        self.assertEqual(len(self.canvas.find_withtag("tactical_attack")), 0)
        self.assertEqual(len(self.canvas.find_withtag("tactical_defend")), 1)
        self.assertIn("牵制 1", self.legend_texts())
        self.assertIn("单步预览 · Re1", self.legend_texts())
        self.assertIn("单步: 掩1 牵1", " ".join(self.card_texts()))

    def test_defend_and_defended_by_arrows(self):
        self.load(FEN_DEFEND)
        self.select(0, 1)  # a2
        self.hover(4, 1)  # e2
        self.assertEqual(len(self.canvas.find_withtag("tactical_defend")), 1)
        self.assertEqual(len(self.canvas.find_withtag("tactical_defended_by")), 1)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attack")), 0)
        self.assertIn("掩护 1", self.legend_texts())
        self.assertIn("被掩护 1", self.legend_texts())

    def test_discovered_attack_arrow(self):
        self.load(FEN_DISCOVERED)
        self.select(3, 2)  # d3
        self.hover(4, 3)  # e4
        self.assertEqual(len(self.canvas.find_withtag("tactical_discovered")), 1)
        self.assertEqual(len(self.canvas.find_withtag("tactical_attack")), 1)
        self.assertEqual(len(self.canvas.find_withtag("tactical_defend")), 1)
        self.assertIn("闪击 1", self.legend_texts())

    def test_checking_fork_shows_both_attacks(self):
        self.load(FEN_FORK)
        self.select(4, 3)  # e4
        self.hover(3, 5)  # d6
        self.assertEqual(len(self.canvas.find_withtag("tactical_attack")), 2)
        self.assertIn("进攻 2", self.legend_texts())
        self.assertIn("单步: 将军 叉 攻2", " ".join(self.card_texts()))

    def test_ctrl_attackers_combine_with_move_preview(self):
        self.load(FEN_PIN)
        self.select(7, 0)  # h1
        self.hover(4, 0)  # e1
        self.canvas._on_ctrl_press()
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 2)
        self.assertEqual(len(self.canvas.find_withtag("tactical_pin")), 1)
        texts = self.legend_texts()
        self.assertIn("Ctrl 可攻击此格 2", texts)
        self.assertIn("单步预览 · Re1", texts)
        self.assertIn("牵制 1", texts)

    def test_sandbox_layer_switch_hides_analysis_but_keeps_crosshair(self):
        self.load(FEN_PIN)
        self.canvas.board_state.sandbox_mode = True
        self.canvas.set_sandbox_layers({chess.WHITE: False, chess.BLACK: True})
        self.select(7, 0)  # h1
        self.hover(4, 0)  # e1
        self.assertEqual(len(self.canvas.find_withtag("tactical_crosshair")), 2)
        self.assertEqual(len(self.canvas.find_withtag("tactical_pin")), 0)
        self.assertEqual(len(self.canvas.find_withtag("tactical_legend")), 0)
        self.canvas._on_ctrl_press()
        self.assertEqual(len(self.canvas.find_withtag("tactical_attacker")), 0)


if __name__ == "__main__":
    unittest.main()
