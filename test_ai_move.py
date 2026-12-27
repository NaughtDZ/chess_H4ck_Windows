"""Ensure Right-arrow AI move works for either side to move."""

import types
import unittest
from unittest.mock import Mock

import chess

from core.board_state import BoardState
from ui.app_window import ChessOverlayApp


class TestRightArrowAiMove(unittest.TestCase):
    def make_app(self, turn=chess.WHITE, player_color=chess.WHITE, sandbox=False):
        app = object.__new__(ChessOverlayApp)
        app.board_state = BoardState()
        app.board_state.player_color = player_color
        app.board_state.sandbox_mode = sandbox
        app.board_state.turn = turn
        app.board_state._board.turn = turn
        app._review_mode = False
        app.engine_worker = types.SimpleNamespace(
            latest_from_sq="e2" if turn == chess.WHITE else "e7",
            latest_to_sq="e4" if turn == chess.WHITE else "e5",
            latest_analysis_fen=app.board_state.get_fen(),
        )
        app.status_bar = types.SimpleNamespace(show_key_action=Mock())
        app.mouse_controller = Mock()
        app.winfo_id = lambda: 123
        app._shortcut_blocked = lambda event: False
        return app

    def test_white_move_works_for_either_player_color(self):
        for player_color in (chess.WHITE, chess.BLACK):
            app = self.make_app(turn=chess.WHITE, player_color=player_color)
            app._on_key_ai_move()
            self.assertEqual(app.mouse_controller.execute_move.call_count, 1)

    def test_black_move_works_for_either_player_color(self):
        for player_color in (chess.WHITE, chess.BLACK):
            app = self.make_app(turn=chess.BLACK, player_color=player_color)
            app._on_key_ai_move()
            self.assertEqual(app.mouse_controller.execute_move.call_count, 1)
            kwargs = app.mouse_controller.execute_move.call_args.kwargs
            self.assertEqual((kwargs["from_sq"], kwargs["to_sq"]), ("e7", "e5"))

    def test_sandbox_black_and_white(self):
        for turn in (chess.WHITE, chess.BLACK):
            app = self.make_app(turn=turn, player_color=chess.WHITE, sandbox=True)
            app._on_key_ai_move()
            self.assertEqual(app.mouse_controller.execute_move.call_count, 1)

    def test_review_navigation_does_not_execute_mouse(self):
        app = self.make_app(turn=chess.BLACK)
        app._review_mode = True
        app._review_step = Mock()
        app._on_key_ai_move()
        app._review_step.assert_called_once_with(1)
        app.mouse_controller.execute_move.assert_not_called()

    def test_stale_engine_result_is_rejected(self):
        app = self.make_app(turn=chess.BLACK)
        app.engine_worker.latest_analysis_fen = "stale"
        app._on_key_ai_move()
        app.mouse_controller.execute_move.assert_not_called()

    def test_black_ai_move_completion_updates_board_and_record(self):
        app = self.make_app(turn=chess.BLACK)
        app.canvas = Mock()
        app._trigger_analysis = Mock()
        app._archive_last_game = Mock()
        app.status_bar.update_turn = Mock()
        app._apply_ai_move_to_state((4, 6), (4, 4), "e7", "e5")
        self.assertEqual(app.board_state.get_piece(4, 4), "p")
        self.assertEqual(app.board_state.turn, chess.WHITE)
        self.assertEqual(app.board_state.get_move_history()[-1].san, "e5")
        app._trigger_analysis.assert_called_once()
