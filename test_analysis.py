"""
Unit tests for the pure-Python overlay analysis helpers.
"""
import unittest

import chess

from core import analysis
from core.board_state import BoardState


class TestAttackMap(unittest.TestCase):
    def test_initial_position_attacks(self):
        board = chess.Board()
        risks = analysis.compute_attack_map(board, chess.WHITE)

        # Only rank-6 squares are attacked by Black in the initial position.
        self.assertEqual(len(risks), 8)
        f6 = risks[chess.F6]
        self.assertEqual(f6.attacker_count, 3)  # e7 pawn, g7 pawn, g8 knight
        self.assertEqual(f6.attacker_value, 5.0)
        self.assertEqual(f6.occupant_value, 0.0)
        self.assertAlmostEqual(f6.risk, 5.0 / 16.0)

        a6 = risks[chess.A6]
        self.assertEqual(a6.attacker_count, 2)  # b7 pawn, b8 knight
        self.assertEqual(a6.attacker_value, 4.0)

        self.assertNotIn(chess.E4, risks)
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if piece is not None and piece.color == chess.BLACK:
                self.assertNotIn(square, risks)

    def test_black_to_move_uses_white_attackers(self):
        board = chess.Board()
        board.turn = chess.BLACK
        risks = analysis.compute_attack_map(board, board.turn)

        d3 = risks[chess.D3]  # c2 pawn + e2 pawn
        self.assertEqual(d3.attacker_count, 2)
        self.assertEqual(d3.attacker_value, 2.0)
        self.assertIn(chess.A3, risks)  # b2 pawn
        self.assertNotIn(chess.E8, risks)  # occupied by the attacking side

    def test_own_piece_risk_and_check(self):
        # White king e1 is in check from the bishop on f2; knight g1 is
        # attacked by the same bishop.
        board = chess.Board("4k3/8/8/8/8/8/5b2/4K1N1 w - - 0 1")
        risks = analysis.compute_attack_map(board, chess.WHITE)

        knight = risks[chess.G1]
        self.assertEqual(knight.attacker_count, 1)
        self.assertEqual(knight.attacker_value, 3.0)
        self.assertEqual(knight.occupant_value, 3.0)
        self.assertAlmostEqual(knight.risk, 6.0 / 16.0)

        king = risks[chess.E1]
        self.assertEqual(king.occupant_value, 20.0)
        self.assertEqual(king.risk, 1.0)  # check is always painted fully red


class TestMoveScoring(unittest.TestCase):
    def test_legal_moves_from_selected_square(self):
        board = chess.Board()
        moves = analysis.get_legal_moves_from(board, (6, 0))  # g1 knight
        self.assertEqual({move.to_square for move in moves}, {chess.H3, chess.F3})

        # A piece of the other side is not selectable for this turn.
        self.assertEqual(analysis.get_legal_moves_from(board, (0, 6)), [])

        # Custom positions without both kings must not raise.
        invalid = chess.Board("8/8/8/8/8/8/8/4K3 w - - 0 1")
        self.assertFalse(invalid.is_valid())
        self.assertEqual(analysis.get_legal_moves_from(invalid, (4, 0)), [])

    def test_group_move_scores_by_destination(self):
        top_moves = [
            {"Move": "e7e8q", "Centipawn": 120, "Mate": None},
            {"Move": "e7e8r", "Centipawn": -30, "Mate": None},
            {"Move": "g1f3", "Centipawn": 25, "Mate": None},
            {"Move": "g1h3", "Centipawn": None, "Mate": -2},
        ]
        grouped = analysis.group_move_scores(top_moves)

        self.assertEqual(set(grouped), {chess.E8, chess.F3, chess.H3})
        self.assertEqual(grouped[chess.E8].move, "e7e8q")
        self.assertEqual(grouped[chess.E8].cp, 120)
        self.assertEqual(grouped[chess.H3].mate, -2)
        self.assertEqual(analysis.group_move_scores(None), {})

    def test_score_sort_key_and_formatting(self):
        self.assertGreater(
            analysis.score_sort_key(20, None), analysis.score_sort_key(0, None)
        )
        self.assertGreater(
            analysis.score_sort_key(None, 2), analysis.score_sort_key(10_000, None)
        )
        # Getting mated later is better than getting mated sooner.
        self.assertGreater(
            analysis.score_sort_key(None, -3), analysis.score_sort_key(None, -1)
        )

        self.assertEqual(analysis.format_score(36, None), "+0.36")
        self.assertEqual(analysis.format_score(-120, None), "-1.20")
        self.assertEqual(analysis.format_score(None, 3), "M3")
        self.assertEqual(analysis.format_score(None, -2), "-M2")
        self.assertEqual(analysis.format_score(None, None), "?")

    def test_quality_tiers(self):
        q = analysis.quality_tier
        self.assertEqual(q(40, None, 40, None), 0)
        self.assertEqual(q(20, None, 40, None), 0)   # only 0.20 worse
        self.assertEqual(q(0, None, 40, None), 1)    # 0.40 worse
        self.assertEqual(q(-100, None, 40, None), 2) # 1.40 worse
        self.assertEqual(q(-400, None, 40, None), 3) # 4.40 worse
        self.assertEqual(q(-700, None, 40, None), 4) # blunder
        self.assertEqual(q(None, 2, None, None), 0)  # forced mate for the mover
        self.assertEqual(q(None, -2, None, None), 4) # forced mate against mover
        self.assertEqual(q(100, None, None, 2), 2)   # missed forced mate


class TestMoveTactics(unittest.TestCase):
    def test_checkmate_and_tactical_badge(self):
        board = chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1")
        grouped = analysis.group_move_scores(
            [{"Move": "d1d8", "PV": ["d1d8"], "Mate": 1}], board
        )
        candidate = grouped[chess.D8]
        self.assertEqual(candidate.san, "Rd8#")
        self.assertTrue(candidate.gives_check)
        self.assertTrue(candidate.gives_mate)
        self.assertEqual(candidate.reply_san, "")
        self.assertEqual(candidate.tactical_tokens, ("#",))
        self.assertEqual(candidate.tactical_badge, "#")
        self.assertIn("将杀", analysis.format_move_hint(candidate))
        title, detail = analysis.format_move_card(candidate, prefix="落点")
        self.assertEqual(title, "落点 Rd8#  M1")
        self.assertIn("#", detail)
        self.assertIn("将杀", detail)

    def test_fork_move_is_marked(self):
        board = chess.Board("4k3/8/8/8/7b/8/7r/K5N1 w - - 0 1")
        tactics = analysis.analyze_move_tactics(
            board, chess.Move.from_uci("g1f3")
        )
        self.assertEqual(tactics.san, "Nf3")
        self.assertTrue(tactics.is_fork)
        candidate = analysis.MoveScore(
            "g1f3", chess.F3, san=tactics.san, is_fork=tactics.is_fork
        )
        self.assertIn("叉", candidate.tactical_tokens)

    def test_move_creating_a_pin_is_marked(self):
        board = chess.Board("4k3/8/8/4n3/8/8/8/K2R4 w - - 0 1")
        tactics = analysis.analyze_move_tactics(
            board, chess.Move.from_uci("d1e1")
        )
        self.assertTrue(tactics.is_pin)
        candidate = analysis.MoveScore(
            "d1e1", chess.E1, san=tactics.san, is_pin=tactics.is_pin
        )
        self.assertIn("牵", candidate.tactical_tokens)

    def test_capture_with_undefended_landing_square_warns(self):
        board = chess.Board("4k3/8/3p4/4p3/8/5N2/8/K7 w - - 0 1")
        grouped = analysis.group_move_scores(
            [{"Move": "f3e5", "PV": ["f3e5", "d6e5"], "Centipawn": 120}],
            board,
        )
        candidate = grouped[chess.E5]
        self.assertEqual(candidate.san, "Nxe5")
        self.assertEqual(candidate.capture_symbol, "p")
        self.assertEqual(candidate.capture_name, "兵")
        self.assertAlmostEqual(candidate.capture_value, 1.0)
        self.assertTrue(candidate.is_risky)
        self.assertEqual(candidate.risk_note, "无防守")
        self.assertEqual(candidate.tactical_badge, "!×兵")
        self.assertEqual(candidate.reply_san, "dxe5")
        hint = analysis.format_move_hint(candidate, prefix="落点")
        self.assertIn("险:无防守", hint)
        self.assertIn("应:dxe5", hint)
        card_title, card_detail = analysis.format_move_card(candidate, prefix="落点")
        self.assertIn("Nxe5", card_title)
        self.assertIn("对手应手: dxe5", card_detail)
        self.assertIn("风险: 无防守", card_detail)

    def test_group_move_scores_with_board_preserves_pv_san_and_reply(self):
        board = chess.Board()
        grouped = analysis.group_move_scores(
            [
                {
                    "Move": "g1f3",
                    "PV": ["g1f3", "g8f6", "b1c3"],
                    "Centipawn": 25,
                }
            ],
            board,
        )
        candidate = grouped[chess.F3]
        self.assertEqual(candidate.san, "Nf3")
        self.assertEqual(candidate.pv, ("g1f3", "g8f6", "b1c3"))
        self.assertEqual(candidate.pv_san, ("Nf3", "Nf6", "Nc3"))
        self.assertEqual(candidate.reply_san, "Nf6")
        self.assertIn("应:Nf6", analysis.format_move_hint(candidate))


class TestBoardSnapshot(unittest.TestCase):
    def test_board_copy_is_independent(self):
        state = BoardState()
        snapshot = state.get_board_copy()
        snapshot.push(chess.Move.from_uci("e2e4"))

        self.assertEqual(state.get_piece(4, 1), "P")  # e2 still has the pawn
        self.assertIsNone(state.get_board_copy().piece_at(chess.E4))


if __name__ == "__main__":
    unittest.main()
