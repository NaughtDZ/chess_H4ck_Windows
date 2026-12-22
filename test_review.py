"""Unit tests for the review-mode game model and persistence helpers."""
import json
import tempfile
import unittest

import chess
import chess.pgn

from core.board_state import BoardState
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
