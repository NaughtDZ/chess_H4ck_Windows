"""Tests for full-game review pre-analysis and move annotations."""
import threading
import unittest

import chess
import chess.engine

from core.board_state import BoardState
from core.game_record import MoveRecord, format_move_lines, format_move_text
from core.llm_assist import build_position_messages, build_summary_messages
from core.review import records_to_review_game, review_game_from_pgn
from core.review_analysis import (
    analyze_game_for_annotations,
    classify_move_annotation,
    score_to_centipawns,
)


class FakeReviewEngine:
    def __init__(self, script):
        # script maps board ply -> {"top": [(uci, cp), ...], "root_cp": optional}
        self.script = script
        self.quit_called = False
        self.calls = []
        self.position_index = -1

    def analyse(self, board, limit, multipv=None, root_moves=None, **kwargs):
        if root_moves is None:
            self.position_index += 1
        ply = self.position_index
        entry = self.script[ply]
        if root_moves is not None:
            played = root_moves[0]
            self.calls.append((ply, "root", played.uci()))
            return {
                "pv": [played],
                "score": chess.engine.PovScore(
                    chess.engine.Cp(entry["root_cp"]), board.turn
                ),
            }
        self.calls.append((ply, "multipv", multipv))
        infos = []
        for rank, (uci, cp) in enumerate(entry["top"], 1):
            infos.append(
                {
                    "pv": [chess.Move.from_uci(uci)],
                    "score": chess.engine.PovScore(
                        chess.engine.Cp(cp), board.turn
                    ),
                    "multipv": rank,
                }
            )
        return infos

    def quit(self):
        self.quit_called = True


class TestMoveAnnotations(unittest.TestCase):
    def test_score_to_centipawns_handles_cp_and_mate(self):
        white_cp = chess.engine.PovScore(chess.engine.Cp(120), chess.WHITE)
        self.assertEqual(score_to_centipawns(white_cp, chess.WHITE), 120.0)
        self.assertEqual(score_to_centipawns(white_cp, chess.BLACK), -120.0)
        m1 = chess.engine.PovScore(chess.engine.Mate(1), chess.WHITE)
        m3 = chess.engine.PovScore(chess.engine.Mate(3), chess.WHITE)
        self.assertGreater(
            score_to_centipawns(m1, chess.WHITE),
            score_to_centipawns(m3, chess.WHITE),
        )
        # Being mated later is better than being mated sooner.
        self.assertGreater(
            score_to_centipawns(chess.engine.PovScore(chess.engine.Mate(-3), chess.WHITE), chess.WHITE),
            score_to_centipawns(chess.engine.PovScore(chess.engine.Mate(-1), chess.WHITE), chess.WHITE),
        )

    def test_classify_move_annotation_thresholds(self):
        c = classify_move_annotation
        self.assertEqual(c(350), "??")
        self.assertEqual(c(300), "??")
        self.assertEqual(c(120), "?")
        self.assertEqual(c(100), "?")
        self.assertEqual(c(99, 500), "")
        self.assertEqual(c(15, 80), "!")
        self.assertEqual(c(0, 79), "")
        self.assertEqual(c(0, 250), "!!")
        self.assertEqual(c(0, 130, is_risky=True), "!!")
        self.assertEqual(c(0, 130, is_risky=False), "!")
        self.assertEqual(c(None), "")

    def test_full_game_annotations_with_scripted_engine(self):
        game = review_game_from_pgn(
            "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n", title="Fake"
        )
        # Move 4 (Nc6) and move 5 (Bb5) are deliberately outside top-2, so
        # the root_moves fallback path is exercised.
        script = {
            0: {"top": [("e2e4", 30), ("d2d4", 20)]},
            1: {"top": [("e7e5", 40), ("d7d5", -50)]},          # ! (gap 90)
            2: {"top": [("g1f3", 100), ("d2d4", -200)]},        # !! (gap 300)
            3: {"top": [("g8f6", 100), ("d7d6", 20)], "root_cp": -250},  # ?? (loss 350)
            4: {"top": [("f1c4", 200), ("d2d4", 150)], "root_cp": 50},   # ? (loss 150)
            5: {"top": [("a7a6", 20), ("e7e6", 10)]},
        }
        engine = FakeReviewEngine(script)
        progress = []
        analyze_game_for_annotations(
            game,
            on_progress=lambda i, n, ann, loss: progress.append((i, n, ann, loss)),
            engine=engine,
            depth=1,
            time_limit=0.01,
        )
        self.assertEqual(
            [move.annotation for move in game.moves],
            ["", "!", "!!", "??", "?", ""],
        )
        self.assertEqual(len(progress), 6)
        self.assertEqual(progress[2][2], "!!")
        self.assertEqual(progress[3][2], "??")
        self.assertEqual(
            [call[1] for call in engine.calls if call[0] == 3],
            ["multipv", "root"],
        )
        self.assertFalse(engine.quit_called)
        self.assertEqual(game.moves[2].eval_best_cp, 100.0)
        self.assertEqual(game.moves[2].eval_played_cp, 100.0)
        self.assertEqual(game.moves[2].eval_loss_cp, 0.0)

    def test_stop_event_stops_before_annotation(self):
        game = review_game_from_pgn("1. e4 e5 *\n")
        engine = FakeReviewEngine({})
        stop = threading.Event()
        stop.set()
        analyze_game_for_annotations(
            game, stop_event=stop, engine=engine, depth=1, time_limit=0.01
        )
        self.assertEqual([m.annotation for m in game.moves], ["", ""])
        self.assertEqual(engine.calls, [])

    def test_sandbox_review_analysis_skips_edits_and_free_moves(self):
        state = BoardState()
        state.toggle_sandbox()
        state.set_piece(0, 0, None)
        self.assertTrue(state.move_piece((6, 0), (5, 2)))  # legal Nf3
        self.assertTrue(state.move_piece((0, 7), (7, 0)))  # free, illegal rook move
        game = records_to_review_game(
            state.get_sandbox_history(), source_kind="sandbox"
        )
        engine = FakeReviewEngine(
            {0: {"top": [("g1f3", 100), ("d2d4", -200)]}}
        )
        progress = []
        analyze_game_for_annotations(
            game,
            on_progress=lambda i, n, ann, loss: progress.append((i, n, ann)),
            engine=engine,
            depth=1,
            time_limit=0.01,
        )
        self.assertEqual(
            [move.annotation for move in game.moves], ["", "!!", ""]
        )
        self.assertEqual(len(progress), 3)
        self.assertEqual(
            [call[1] for call in engine.calls if call[0] == 0],
            ["multipv"],
        )
        self.assertEqual(len(engine.calls), 1)

    def test_move_text_annotations_and_review_prompt_context(self):
        records = [
            MoveRecord(
                chess.WHITE, "f2", "f3", "P", "f2f3", san="f3", annotation="??"
            ),
            MoveRecord(
                chess.BLACK, "e7", "e5", "p", "e7e5", san="e5", annotation=""
            ),
        ]
        self.assertEqual(format_move_lines(records), ["1. f3 e5"])
        self.assertEqual(
            format_move_lines(records, include_annotations=True),
            ["1. f3?? e5"],
        )
        self.assertEqual(format_move_text(records, include_annotations=True), "1. f3?? e5")

        context = {
            "fen": "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1",
            "side_to_move": "白方",
            "player_color": "未指定（复盘）",
            "board_ascii": "(board)",
            "last_white": None,
            "last_black": None,
            "engine_best_move": None,
            "engine_eval": "尚未给出",
            "is_sandbox": False,
            "is_review": True,
            "is_initial_position": False,
        }
        position_text = build_position_messages(context)[1]["content"]
        self.assertIn("复盘模式", position_text)
        self.assertIn("复盘/自定义起始局面", position_text)
        self.assertNotIn("这是开局阶段", position_text)

        summary_context = dict(
            context,
            result_text="*",
            move_count=2,
            moves_text="1. f3?? e5",
        )
        summary_text = build_summary_messages(summary_context)[1]["content"]
        self.assertIn("1. f3?? e5", summary_text)
        self.assertIn("复盘模式", summary_text)


if __name__ == "__main__":
    unittest.main()
