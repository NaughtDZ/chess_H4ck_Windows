"""Exercise the actual panel request path without a desktop, config or network."""

from unittest import TestCase
from unittest.mock import Mock

import chess
from core.board_state import BoardState
from core.review import record_from_board_move, review_game_from_pgn
from ui.app_window import ChessOverlayApp
from ui.llm_panel import LLMPanel


class TestWindows(TestCase):
    def setUp(self):
        a = self.app = object.__new__(ChessOverlayApp)
        p = self.panel = object.__new__(LLMPanel)
        a.llm_panel = p
        a.board_state = BoardState()
        a._analysis_cache = None
        a._review_game = review_game_from_pgn("1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *")
        a._review_mode = True
        a._review_variation_anchor = None
        a._review_current_ply = 3
        p._busy = False
        p.context_provider = a._get_llm_context
        p._missing_config_message = lambda: None
        p._start_request = Mock(return_value=True)
        p.get_context_steps = lambda: (1, 2)
        p.var_context_before = Mock()
        p.var_context_after = Mock()

    def request(self, fen):
        self.app.board_state.load_position(fen)
        self.panel._on_manual_analyze()
        msg = self.panel._start_request.call_args.args[1][1]["content"]
        self.assertIn("【当前局面 FEN】" + fen, msg)
        return msg

    def test_mainline_and_summary(self):
        game = self.app._review_game
        game.moves[2].annotation = "!"
        msg = self.request(game.fen_at(3))
        for text in ("1... e5", "当前选中步：2. Nf3!", "2... Nc6", "3. Bb5"):
            self.assertIn(text, msg)
        self.assertNotIn("1. e4", msg)
        self.assertNotIn("3... a6", msg)
        self.panel._on_summary()
        summary = self.panel._start_request.call_args.args[1][1]["content"]
        self.assertIn("1. e4 e5", summary)
        self.assertNotIn("Nc6", summary)

    def test_variation_anchor_and_middle(self):
        a = self.app
        a._review_variation_anchor = 2
        a._review_variation = []
        board = chess.Board(a._review_game.fen_at(2))
        for san in ("Bc4", "Nf6"):
            move = board.parse_san(san)
            a._review_variation.append(record_from_board_move(board, move))
            board.push(move)
        for i in (0, 1):
            a._review_variation_index = i
            msg = self.request(
                a._review_game.fen_at(2) if not i else a._review_variation[0].fen_after
            )
            self.assertIn("2... Nf6", msg)
            self.assertIn("2. Bc4", msg)
            self.assertNotIn("Nf3", msg)
            self.assertNotIn("Nc6", msg)

    def test_black_start_and_zero(self):
        fen = chess.STARTING_FEN.replace(" w ", " b ")[:-1] + "27"
        game = self.app._review_game = review_game_from_pgn(
            f'[SetUp "1"]\n[FEN "{fen}"]\n\n27... e5 28. Nf3 *'
        )
        self.app._review_current_ply = 0
        msg = self.request(fen)
        self.assertIn("27... e5", msg)
        self.assertIn("28. Nf3", msg)
        self.panel.get_context_steps = lambda: (0, 0)
        self.app._review_current_ply = 1
        msg = self.request(game.fen_at(1))
        self.assertIn("27... e5", msg)
        self.assertNotIn("Nf3", msg)

    def test_mate_without_engine(self):
        game = self.app._review_game = review_game_from_pgn("1. f3 e5 2. g4 Qh4# 0-1")
        self.app._review_current_ply = 4
        msg = self.request(game.fen_at(4))
        self.assertIn("2... Qh4#", msg)
        self.assertIn("【终局结果】0-1", msg)

    def test_live_and_sandbox(self):
        a = self.app
        a._review_mode = False
        a.board_state.move_piece((4, 1), (4, 3))
        a.board_state.move_piece((4, 6), (4, 4))
        a._analysis_cache = (a.board_state.get_fen(), "g1f3", "+0.2")
        self.panel._on_manual_analyze()
        msg = self.panel._start_request.call_args.args[1][1]["content"]
        self.assertIn("1... e5", msg)
        self.assertNotIn("1. e4", msg)
        a.board_state.toggle_sandbox()
        a.board_state.set_piece(0, 0, None)
        self.panel._on_manual_analyze()
        msg = self.panel._start_request.call_args.args[1][1]["content"]
        self.assertIn("— 删除 a1", msg)
        self.assertNotIn("1... e5", msg)
