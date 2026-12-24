"""Unit tests for the review-mode game model and persistence helpers."""
import json
import tempfile
import unittest

import chess
import chess.pgn

from core.board_state import BoardState
from core.game_record import format_move_text, format_record_window
from core.review import (
    ReviewError,
    get_last_game_path,
    load_last_game,
    records_to_review_game,
    review_game_from_fen,
    review_game_from_pgn,
    review_game_to_pgn,
    record_from_board_move,
    save_last_game,
)


class TestReviewModel(unittest.TestCase):
    def test_move_records_capture_exact_fens_around_each_move(self):
        state = BoardState()
        start_fen = state.get_fen()
        self.assertTrue(
            state.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        )
        record = state.get_move_history()[-1]
        self.assertEqual(record.uci, "e2e4")
        self.assertEqual(record.fen_before, start_fen)
        self.assertEqual(record.fen_after, state.get_fen())
        self.assertEqual(record.fen_after.split()[0], "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR")

    def test_records_to_review_game_supports_middle_jump(self):
        state = BoardState()
        state.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        state.move_piece((4, 6), (4, 4), next_turn=chess.WHITE)
        state.move_piece((6, 0), (5, 2), next_turn=chess.BLACK)
        game = records_to_review_game(state.get_move_history())
        self.assertEqual(game.total_plies, 3)
        self.assertEqual([move.san for move in game.moves], ["e4", "e5", "Nf3"])
        self.assertEqual(game.start_fen, chess.STARTING_FEN)
        expected = chess.Board()
        expected.push_uci("e2e4")
        expected.push_uci("e7e5")
        # BoardState rewrites the halfmove/fullmove counters when it syncs the
        # grid; the placement, side, castling and en-passant fields are exact.
        self.assertEqual(game.fen_at(2).split()[:4], expected.fen().split()[:4])
        self.assertEqual(game.move_at(2).san, "e5")
        self.assertEqual(len(game.records_at(2)), 2)
        self.assertEqual(game.records_at(2)[-1].uci, "e7e5")

    def test_record_from_board_move_can_build_variation_records(self):
        board = chess.Board()
        move = chess.Move.from_uci("e2e4")
        record = record_from_board_move(board, move)
        self.assertEqual(record.san, "e4")
        self.assertEqual(record.uci, "e2e4")
        self.assertEqual(record.color, chess.WHITE)
        self.assertEqual(record.fen_before, board.fen())
        expected = chess.Board()
        expected.push(move)
        self.assertEqual(record.fen_after, expected.fen())
        # The source board is not mutated, so it can be reused for branching.
        self.assertIsNone(board.piece_at(chess.E4))
        self.assertEqual(board.turn, chess.WHITE)

    def test_sandbox_history_records_edits_moves_turn_changes_and_undo(self):
        state = BoardState()
        state.toggle_sandbox()
        state.set_piece(0, 0, None)
        self.assertEqual(state.get_move_history(), [])
        self.assertEqual(len(state.get_sandbox_history()), 1)
        edit = state.get_sandbox_history()[0]
        self.assertTrue(edit.is_edit)
        self.assertEqual(edit.san, "删除 a1")
        # Repeating the same edit is a no-op and must not add another step.
        state.set_piece(0, 0, None)
        self.assertEqual(len(state.get_sandbox_history()), 1)

        self.assertTrue(state.move_piece((1, 1), (1, 3)))
        self.assertEqual(state.get_move_history(), [])
        self.assertEqual(state.get_sandbox_history()[-1].san, "b4")
        self.assertFalse(state.get_sandbox_history()[-1].is_edit)
        self.assertEqual(state.turn, chess.BLACK)
        self.assertTrue(state.move_piece((4, 6), (4, 4)))
        self.assertEqual(state.get_sandbox_history()[-1].san, "e5")
        self.assertEqual(state.turn, chess.WHITE)
        state.set_turn(chess.BLACK)
        self.assertTrue(state.get_sandbox_history()[-1].is_edit)
        self.assertIn("切换走棋方", state.get_sandbox_history()[-1].san)
        self.assertEqual(len(state.get_sandbox_history()), 4)

        self.assertTrue(state.undo())  # remove turn switch
        self.assertEqual(state.turn, chess.WHITE)
        self.assertEqual(len(state.get_sandbox_history()), 3)
        self.assertTrue(state.undo())  # remove ...e5
        self.assertEqual(state.turn, chess.BLACK)
        self.assertEqual(len(state.get_sandbox_history()), 2)
        self.assertTrue(state.undo())  # remove b4
        self.assertEqual(state.get_piece(1, 1), "P")
        self.assertEqual(len(state.get_sandbox_history()), 1)
        self.assertTrue(state.undo())  # restore a1 rook
        self.assertEqual(state.get_piece(0, 0), "R")
        self.assertEqual(state.get_sandbox_history(), [])

    def test_sandbox_record_converts_to_review_and_stays_separate(self):
        state = BoardState()
        state.toggle_sandbox()
        state.set_piece(0, 0, None)
        self.assertTrue(state.move_piece((6, 0), (5, 2)))
        self.assertEqual(state.turn, chess.BLACK)
        state.set_turn(chess.WHITE)
        records = state.get_sandbox_history()
        self.assertEqual(len(records), 3)
        self.assertEqual(state.get_move_history(), [])
        game = records_to_review_game(
            records, title="沙盒记录", source_kind="sandbox"
        )
        self.assertEqual(game.source_kind, "sandbox")
        self.assertEqual(game.total_plies, 3)
        self.assertTrue(game.moves[0].is_edit)
        self.assertEqual(game.moves[0].san, "删除 a1")
        self.assertEqual(game.moves[1].san, "Nf3")
        self.assertTrue(game.moves[2].is_edit)
        self.assertIn("切换走棋方", game.moves[2].san)
        self.assertEqual(
            game.fen_at(3).split()[:4], state.get_fen().split()[:4]
        )
        text = format_move_text(game.records_at(3), include_annotations=True)
        self.assertIn("— 删除 a1", text)
        self.assertIn("1. Nf3", text)
        self.assertIn("— 切换走棋方: 白棋", text)
        self.assertEqual(
            format_record_window(records, [1]),
            ["1. Nf3"],
        )
        self.assertEqual(
            format_record_window(records, [0, 2]),
            ["— 删除 a1", "— 切换走棋方: 白棋"],
        )
        # Exiting sandbox switches active notation back to the normal game,
        # but keeps the sandbox record for a later re-entry/review.
        state.toggle_sandbox()
        self.assertEqual(state.get_active_records(), [])
        self.assertEqual(len(state.get_sandbox_history()), 3)

    def test_normal_move_clears_stale_sandbox_record(self):
        state = BoardState()
        state.toggle_sandbox()
        self.assertTrue(state.move_piece((1, 1), (1, 3)))
        self.assertEqual(len(state.get_sandbox_history()), 1)
        state.toggle_sandbox()
        self.assertTrue(state.move_piece((4, 1), (4, 3)))
        self.assertEqual(state.get_sandbox_history(), [])
        self.assertEqual(len(state.get_move_history()), 1)

    def test_pgn_import_standard_and_custom_setup(self):
        pgn = (
            '[Event "Test"]\n'
            '[White "Alice"]\n'
            '[Black "Bob"]\n'
            '[Result "1-0"]\n\n'
            "1. e4 e5 2. Nf3 Nc6 1-0\n"
        )
        game = review_game_from_pgn(pgn)
        self.assertEqual(game.total_plies, 4)
        self.assertEqual([m.san for m in game.moves], ["e4", "e5", "Nf3", "Nc6"])
        self.assertEqual(game.result, "1-0")
        self.assertIn("Alice", game.title)
        expected = chess.Board()
        for uci in ("e2e4", "e7e5", "g1f3", "b8c6"):
            expected.push_uci(uci)
        self.assertEqual(game.fen_at(4), expected.fen())
        self.assertEqual(game.move_at(4).san, "Nc6")

        setup_pgn = (
            '[Event "Middlegame"]\n'
            '[SetUp "1"]\n'
            '[FEN "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"]\n'
            '[Result "*"]\n\n'
            "1. e4 Kf7 *\n"
        )
        setup = review_game_from_pgn(setup_pgn)
        self.assertEqual(setup.total_plies, 2)
        self.assertEqual(setup.start_fen.split()[0], "4k3/8/8/8/8/8/4P3/4K3")
        self.assertEqual(setup.move_at(1).san, "e4")
        self.assertIn("Kf7", [m.san for m in setup.moves])
        self.assertEqual(setup.fen_at(1).split()[1], "b")

    def test_fen_import_valid_single_position_and_invalid(self):
        game = review_game_from_fen("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
        self.assertEqual(game.source_kind, "fen")
        self.assertEqual(game.total_plies, 0)
        self.assertEqual(game.fen_at(0).split()[1], "w")
        with self.assertRaises(ReviewError):
            review_game_from_fen("not a fen")
        with self.assertRaises(ReviewError):
            review_game_from_fen("8/8/8/8/8/8/8/8 w - - 0 1")

    def test_last_game_archive_roundtrip_and_failures(self):
        state = BoardState()
        state.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        state.move_piece((4, 6), (4, 4), next_turn=chess.WHITE)
        records = state.get_move_history()
        with tempfile.TemporaryDirectory() as tmp:
            path = get_last_game_path(tmp)
            self.assertEqual(path.name, ".last_game.json")
            self.assertTrue(save_last_game(path, records, result="*"))
            loaded = load_last_game(path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.total_plies, 2)
            self.assertEqual([m.uci for m in loaded.moves], ["e2e4", "e7e5"])
            self.assertEqual(loaded.moves[1].fen_after, state.get_fen())
            self.assertFalse(load_last_game(path.with_name("missing.json")))
            self.assertFalse(save_last_game(path.with_name("empty.json"), []))
            bad = path.with_name("bad.json")
            bad.write_text("not json", encoding="utf-8")
            self.assertFalse(load_last_game(bad))
            bad.write_text(json.dumps({"moves": []}), encoding="utf-8")
            self.assertFalse(load_last_game(bad))

    def test_pgn_export_roundtrip_for_standard_and_setup_games(self):
        pgn = "1. e4 e5 2. Nf3 Nc6 *\n"
        game = review_game_from_pgn(pgn)
        exported = review_game_to_pgn(game)
        reparsed = review_game_from_pgn(exported)
        self.assertEqual([m.uci for m in reparsed.moves], ["e2e4", "e7e5", "g1f3", "b8c6"])

        setup = review_game_from_fen("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
        exported_setup = review_game_to_pgn(setup)
        reparsed_setup = review_game_from_pgn(exported_setup)
        self.assertEqual(reparsed_setup.start_fen.split()[0], setup.start_fen.split()[0])
        self.assertEqual(reparsed_setup.total_plies, 0)
        self.assertIn('[FEN "', exported_setup)


if __name__ == "__main__":
    unittest.main()
