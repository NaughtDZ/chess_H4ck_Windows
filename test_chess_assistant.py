"""
Unit and integration tests for Chess Assistant modules.
"""
import os
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
import chess

from config import STOCKFISH_PATH
from core.board_state import BoardState
from core.game_record import (
    build_record_text,
    describe_last_moves,
    format_move_lines,
)
from core.llm_assist import (
    LLMStopped,
    build_followup_messages,
    build_position_messages,
    build_summary_messages,
    chat_completion,
    chat_completions_url,
)
from core.llm_config import get_llm_config_path, load_llm_config, save_llm_config
from ui.markdown_render import parse_inline, parse_markdown
from core.engine import (
    EngineWorker,
    analysis_limit,
    move_eval_limit,
    strength_options,
)
from core.mouse_controller import MouseController


class TestBoardState(unittest.TestCase):
    def setUp(self):
        self.bs = BoardState(bottom_color=chess.WHITE)

    def test_initial_board(self):
        self.assertEqual(self.bs.turn, chess.WHITE)
        self.assertEqual(self.bs.get_piece(4, 0), 'K')  # e1 King
        self.assertEqual(self.bs.get_piece(4, 7), 'k')  # e8 King
        self.assertTrue(self.bs.is_bottom_turn())

    def test_standard_move(self):
        # Move e2 -> e4: (4, 1) -> (4, 3)
        self.assertTrue(self.bs.move_piece((4, 1), (4, 3), auto_switch_turn=True))
        self.assertIsNone(self.bs.get_piece(4, 1))
        self.assertEqual(self.bs.get_piece(4, 3), 'P')
        self.assertEqual(self.bs.turn, chess.BLACK)
        self.assertFalse(self.bs.is_bottom_turn())

    def test_undo(self):
        # Move e2 -> e4
        self.bs.move_piece((4, 1), (4, 3))
        self.assertEqual(self.bs.turn, chess.BLACK)
        # Undo
        self.assertTrue(self.bs.undo())
        self.assertEqual(self.bs.turn, chess.WHITE)
        self.assertEqual(self.bs.get_piece(4, 1), 'P')
        self.assertIsNone(self.bs.get_piece(4, 3))

    def test_fen_tracks_undo_reset_and_turn_toggle(self):
        """The engine must never analyze a stale position after these actions."""
        start_fen = self.bs.get_fen()
        self.bs.move_piece((4, 1), (4, 3))
        self.assertNotEqual(self.bs.get_fen(), start_fen)

        self.bs.undo()
        self.assertEqual(self.bs.get_fen(), start_fen)

        self.bs.toggle_turn()
        self.assertIn(" b ", self.bs.get_fen())
        self.bs.toggle_turn()
        self.assertIn(" w ", self.bs.get_fen())

        self.bs.move_piece((4, 1), (4, 3))
        self.bs.reset()
        self.assertEqual(self.bs.get_fen(), start_fen)

    def test_forced_toggle_turn(self):
        self.assertEqual(self.bs.turn, chess.WHITE)
        self.bs.toggle_turn()
        self.assertEqual(self.bs.turn, chess.BLACK)
        self.bs.toggle_turn()
        self.assertEqual(self.bs.turn, chess.WHITE)

    def test_set_turn_for_sandbox_switch(self):
        start_fen = self.bs.get_fen()
        self.bs.set_turn(chess.BLACK)
        self.assertEqual(self.bs.turn, chess.BLACK)
        self.assertIn(" b ", self.bs.get_fen())
        # Selecting the current side again must be a no-op.
        self.bs.set_turn(chess.BLACK)
        self.assertEqual(self.bs.turn, chess.BLACK)
        self.bs.set_turn(chess.WHITE)
        self.assertEqual(self.bs.turn, chess.WHITE)
        self.assertEqual(self.bs.get_fen(), start_fen)

    def test_sandbox_free_placement(self):
        # Move queen illegally to any random square in sandbox
        self.bs.toggle_sandbox()
        self.assertTrue(self.bs.sandbox_mode)
        self.bs.move_piece((3, 0), (0, 5))
        self.assertEqual(self.bs.get_piece(0, 5), 'Q')
        fen = self.bs.get_fen()
        self.assertIsInstance(fen, str)
        self.assertIn("Q", fen)

    def test_sandbox_blocks_friendly_capture(self):
        self.bs.toggle_sandbox()
        history_len = len(self.bs.history)
        # White rook a1 must not be allowed to capture its own knight b1.
        self.assertFalse(self.bs.move_piece((0, 0), (1, 0)))
        self.assertEqual(self.bs.get_piece(0, 0), 'R')
        self.assertEqual(self.bs.get_piece(1, 0), 'N')
        self.assertEqual(len(self.bs.history), history_len)

        # Capturing an enemy piece is still allowed in sandbox mode.
        self.assertTrue(self.bs.move_piece((0, 0), (0, 7)))
        self.assertEqual(self.bs.get_piece(0, 7), 'R')
        self.assertIsNone(self.bs.get_piece(0, 0))

    def test_move_piece_can_override_turn_from_mover_color(self):
        # Even if the turn was forced incorrectly, the caller can derive the
        # next side from the color of the piece that just moved.
        self.bs.set_turn(chess.BLACK)
        self.assertTrue(
            self.bs.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        )
        self.assertEqual(self.bs.turn, chess.BLACK)
        self.assertTrue(
            self.bs.move_piece((4, 6), (4, 4), next_turn=chess.WHITE)
        )
        self.assertEqual(self.bs.turn, chess.WHITE)

    def test_move_record_tracks_moves_and_stays_in_sync_with_undo(self):
        self.bs.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        records = self.bs.get_move_history()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].color, chess.WHITE)
        self.assertEqual(records[0].san, "e4")
        self.assertEqual(records[0].uci, "e2e4")
        self.bs.move_piece((4, 6), (4, 4), next_turn=chess.WHITE)
        self.assertEqual(format_move_lines(self.bs.get_move_history()), ["1. e4 e5"])

        # Undo removes the last move from the exported record too.
        self.assertTrue(self.bs.undo())
        self.assertEqual(format_move_lines(self.bs.get_move_history()), ["1. e4"])
        self.assertEqual(self.bs.get_piece(4, 6), 'p')
        self.assertTrue(self.bs.undo())
        self.assertEqual(self.bs.get_move_history(), [])
        self.assertFalse(self.bs.undo())

    def test_reset_clears_record_and_undo_restores_it(self):
        self.bs.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        self.assertEqual(len(self.bs.get_move_history()), 1)
        self.bs.reset()
        self.assertEqual(self.bs.get_move_history(), [])
        self.assertEqual(self.bs.get_piece(4, 1), 'P')
        # Reset is itself undoable (existing behaviour); the prior record
        # must come back together with the board.
        self.assertTrue(self.bs.undo())
        self.assertEqual([r.san for r in self.bs.get_move_history()], ["e4"])
        self.assertEqual(self.bs.get_piece(4, 3), 'P')
        self.assertEqual(self.bs.turn, chess.BLACK)

    def test_promotion_record_has_uci_and_queen_promotion(self):
        self.bs.grid[(0, 6)] = 'P'
        self.bs.grid[(0, 7)] = None
        self.bs._sync_board_from_grid()
        self.assertTrue(self.bs.move_piece((0, 6), (0, 7), next_turn=chess.BLACK))
        rec = self.bs.get_move_history()[-1]
        self.assertEqual(rec.uci, "a7a8q")
        self.assertEqual(rec.promotion, "q")
        self.assertEqual(self.bs.get_piece(0, 7), 'Q')

    def test_last_moves_and_export_text(self):
        self.bs.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        self.bs.move_piece((4, 6), (4, 4), next_turn=chess.WHITE)
        self.bs.move_piece((6, 0), (5, 2), next_turn=chess.BLACK)
        last = describe_last_moves(self.bs.get_move_history())
        self.assertTrue(last[chess.WHITE].startswith("Nf3"))
        self.assertTrue(last[chess.BLACK].startswith("e5"))
        text = build_record_text(
            self.bs.get_move_history(),
            self.bs.get_fen(),
            result="未终局",
            exported_at="2026-01-01 00:00:00",
        )
        self.assertIn("Chess Assistant 棋谱", text)
        self.assertIn("1. e4 e5", text)
        self.assertIn("2. Nf3", text)
        self.assertIn("当前 FEN:", text)

    def test_sandbox_edits_clear_game_record_but_undo_restores_it(self):
        self.bs.move_piece((4, 1), (4, 3), next_turn=chess.BLACK)
        self.assertEqual([r.san for r in self.bs.get_move_history()], ["e4"])
        self.bs.toggle_sandbox()

        # A free sandbox move must not be exported as part of the game.
        self.assertTrue(self.bs.move_piece((1, 1), (1, 3)))
        self.assertEqual(self.bs.get_move_history(), [])
        self.assertTrue(self.bs.undo())
        self.assertEqual([r.san for r in self.bs.get_move_history()], ["e4"])
        self.assertEqual(self.bs.get_piece(1, 1), 'P')

        # Right-click deletion through set_piece also invalidates the record.
        self.bs.set_piece(0, 0, None)
        self.assertIsNone(self.bs.get_piece(0, 0))
        self.assertEqual(self.bs.get_move_history(), [])
        self.assertTrue(self.bs.undo())
        self.assertEqual(self.bs.get_piece(0, 0), 'R')
        self.assertEqual([r.san for r in self.bs.get_move_history()], ["e4"])

    def test_undo_with_corrupt_history_entry_keeps_state(self):
        self.bs.history.append("not-a-fen")
        self.assertFalse(self.bs.undo())
        self.assertEqual(len(self.bs.history), 1)
        self.assertEqual(self.bs.get_piece(4, 1), 'P')

    def test_toggle_bottom_color(self):
        self.assertEqual(self.bs.bottom_color, chess.WHITE)
        self.assertTrue(self.bs.is_bottom_turn())
        self.bs.toggle_bottom_color()
        self.assertEqual(self.bs.bottom_color, chess.BLACK)
        # Turn is still White, so now bottom turn is False (playing as Black)
        self.assertFalse(self.bs.is_bottom_turn())
        self.assertEqual(self.bs.get_turn_name(), "白棋 (对手)")

    def test_player_color_is_the_legacy_bottom_color_alias(self):
        # Board orientation is now independent (canvas.flipped); this property
        # represents which color the player controls, not where it is drawn.
        self.assertEqual(self.bs.player_color, chess.WHITE)
        self.bs.player_color = chess.BLACK
        self.assertEqual(self.bs.bottom_color, chess.BLACK)
        self.assertFalse(self.bs.is_player_turn())
        self.assertFalse(self.bs.is_bottom_turn())

    def test_algebraic_conversions(self):
        self.assertEqual(BoardState.coords_to_algebraic(4, 1), "e2")
        self.assertEqual(BoardState.coords_to_algebraic(0, 0), "a1")
        self.assertEqual(BoardState.coords_to_algebraic(7, 7), "h8")
        self.assertEqual(BoardState.algebraic_to_coords("e4"), (4, 3))
        self.assertEqual(BoardState.algebraic_to_coords("a1"), (0, 0))


class TestMarkdownParsing(unittest.TestCase):
    def test_block_parser_handles_common_llm_markdown(self):
        text = (
            "# 标题\n\n"
            "正文第一行\n第二行。\n\n"
            "## 列表\n"
            "- 项目一\n"
            "  - 子项目\n"
            "1. 第一\n\n"
            "> 引用 **重点**\n\n"
            "```python\nprint('hi')\n```\n\n"
            "| 着法 | 评价 |\n"
            "| --- | --- |\n"
            "| e4 | 好棋 |\n\n"
            "---\n"
        )
        blocks = parse_markdown(text)
        types = [b["type"] for b in blocks]
        self.assertEqual(types[0], "heading")
        self.assertEqual(blocks[0]["level"], 1)
        self.assertIn("paragraph", types)
        self.assertIn("list_item", types)
        list_items = [b for b in blocks if b["type"] == "list_item"]
        self.assertEqual(list_items[0]["text"], "项目一")
        self.assertEqual(list_items[0]["depth"], 0)
        self.assertEqual(list_items[1]["text"], "子项目")
        self.assertEqual(list_items[1]["depth"], 1)
        self.assertEqual(list_items[2]["marker"], "1. ")
        code = next(b for b in blocks if b["type"] == "code")
        self.assertEqual(code["language"], "python")
        self.assertIn("print('hi')", code["text"])
        quote = next(b for b in blocks if b["type"] == "quote")
        self.assertIn("引用 **重点**", quote["text"])
        table = next(b for b in blocks if b["type"] == "table")
        self.assertEqual(table["header"], ["着法", "评价"])
        self.assertEqual(table["rows"], [["e4", "好棋"]])
        self.assertIn("hr", types)

    def test_inline_parser_recognizes_styles_and_links(self):
        spans = parse_inline(
            "**粗体** *斜体* `代码` ~~删除~~ [官网](https://example.com)"
        )
        combined = "".join(s.text for s in spans)
        self.assertIn("粗体", combined)
        self.assertIn("斜体", combined)
        self.assertIn("代码", combined)
        self.assertIn("删除", combined)
        self.assertIn("官网", combined)
        self.assertTrue(any("bold" in s.tags for s in spans))
        self.assertTrue(any("italic" in s.tags for s in spans))
        self.assertTrue(any("code" in s.tags for s in spans))
        self.assertTrue(any("strike" in s.tags for s in spans))
        link = next(s for s in spans if s.url == "https://example.com")
        self.assertIn("link", link.tags)
        self.assertEqual(link.text, "官网")


class TestLLMConfig(unittest.TestCase):
    def test_missing_file_returns_defaults(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = get_llm_config_path(temp_dir)
            self.assertEqual(path.name, ".config.ini")
            self.assertFalse(path.exists())
            loaded = load_llm_config(path)
            self.assertEqual(loaded["base_url"], "https://api.openai.com/v1")
            self.assertEqual(loaded["model"], "gpt-4o-mini")
            self.assertEqual(loaded["api_key"], "")
            self.assertTrue(loaded["auto"])
            self.assertFalse(loaded["disable_thinking"])

    def test_roundtrip_preserves_api_settings_without_real_user_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = get_llm_config_path(temp_dir)
            values = {
                "base_url": "https://example.test/v1",
                "api_key": "sk-local%test-value",
                "model": "test-model",
                "proxy": "http://127.0.0.1:2333",
                "disable_thinking": True,
                "auto": False,
            }
            save_llm_config(path, values)
            self.assertTrue(path.exists())
            self.assertFalse(Path(str(path) + ".tmp").exists())
            loaded = load_llm_config(path)
            self.assertEqual(loaded["base_url"], values["base_url"])
            self.assertEqual(loaded["api_key"], values["api_key"])
            self.assertEqual(loaded["model"], values["model"])
            self.assertEqual(loaded["proxy"], values["proxy"])
            self.assertTrue(loaded["disable_thinking"])
            self.assertFalse(loaded["auto"])
            text = path.read_text(encoding="utf-8")
            self.assertIn("[llm]", text)

    def test_context_window_settings_defaults_roundtrip_and_clamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = get_llm_config_path(temp_dir)
            loaded = load_llm_config(path)
            self.assertEqual(loaded["context_before"], 6)
            self.assertEqual(loaded["context_after"], 6)

            save_llm_config(
                path,
                {
                    "context_before": 12,
                    "context_after": 3,
                },
            )
            loaded = load_llm_config(path)
            self.assertEqual(loaded["context_before"], 12)
            self.assertEqual(loaded["context_after"], 3)

            save_llm_config(
                path,
                {
                    "context_before": 999,
                    "context_after": -5,
                },
            )
            loaded = load_llm_config(path)
            self.assertEqual(loaded["context_before"], 30)
            self.assertEqual(loaded["context_after"], 0)


class TestLLMPrompts(unittest.TestCase):
    def _context(self, **overrides):
        context = {
            "fen": chess.STARTING_FEN,
            "side_to_move": "白方",
            "player_color": "白方",
            "board_ascii": "8  r n b q k b n r\n...",
            "last_white": None,
            "last_black": None,
            "engine_best_move": "e2e4",
            "engine_eval": "+0.20",
            "move_count": 0,
            "moves_text": "",
            "result_text": "未终局",
            "game_over": False,
            "is_sandbox": False,
        }
        context.update(overrides)
        return context

    def test_position_prompt_omits_previous_moves_at_start(self):
        user = build_position_messages(self._context())[1]["content"]
        self.assertNotIn("【最近走法】", user)
        self.assertIn("这是开局阶段", user)
        self.assertIn("e2e4", user)
        self.assertIn("+0.20", user)
        self.assertIn("分阶段", user)
        self.assertIn("【为何现在走】【后续计划】【风险与替代方案】", user)

    def test_position_prompt_includes_each_sides_last_move(self):
        user = build_position_messages(
            self._context(
                last_white="e4（e2→e4）",
                last_black="e5（e7→e5）",
                move_count=2,
                fen="rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1",
            )
        )[1]["content"]
        self.assertIn("【最近走法】", user)
        self.assertIn("白方最近一步：e4（e2→e4）", user)
        self.assertIn("黑方最近一步：e5（e7→e5）", user)
        self.assertIn("【Stockfish 当前执棋方分析】", user)

    def test_live_prompt_uses_configured_multi_step_window(self):
        context = self._context(
            window_mode="live",
            context_before_limit=3,
            context_after_limit=2,
            window_before_moves=["1. e4 e5", "2. Nf3"],
            window_after_moves=[],
            window_selected_move=None,
            window_current_ply=3,
            window_total_plies=3,
            move_count=3,
        )
        user = build_position_messages(context)[1]["content"]
        self.assertIn("【最近最多 3 步走法", user)
        self.assertIn("1. e4 e5", user)
        self.assertIn("2. Nf3", user)
        self.assertIn("2. 最近走法点评", user)
        self.assertNotIn("白方最近一步", user)
        self.assertNotIn("【复盘上下文】", user)

    def test_live_prompt_explains_zero_step_setting(self):
        context = self._context(
            window_mode="live",
            context_before_limit=0,
            context_after_limit=6,
            window_before_moves=[],
            window_after_moves=[],
            window_current_ply=3,
            window_total_plies=3,
            move_count=3,
        )
        user = build_position_messages(context)[1]["content"]
        self.assertIn("上下文步数设为 0", user)
        self.assertNotIn("这是开局阶段", user)

    def test_review_prompt_includes_before_selected_and_after_window(self):
        context = self._context(
            is_review=True,
            window_mode="review",
            context_before_limit=2,
            context_after_limit=2,
            window_before_moves=["1. e4 e5", "2. Nf3 Nc6"],
            window_after_moves=["3... a6", "4. Ba4 Nf6"],
            window_selected_move="3. Bb5!",
            window_current_ply=5,
            window_total_plies=8,
            move_count=5,
            review_source_kind="pgn",
        )
        user = build_position_messages(context)[1]["content"]
        self.assertIn("【复盘上下文】", user)
        self.assertIn("当前选中第 5 / 8 步", user)
        self.assertIn("当前选中步：3. Bb5!", user)
        self.assertIn("【选中步之前（最多 2 步", user)
        self.assertIn("1. e4 e5", user)
        self.assertIn("2. Nf3 Nc6", user)
        self.assertIn("【选中步之后（最多 2 步", user)
        self.assertIn("3... a6", user)
        self.assertIn("4. Ba4 Nf6", user)
        self.assertIn("复盘窗口点评", user)
        self.assertNotIn("白方最近一步", user)

    def test_review_prompt_mentions_sandbox_edit_events(self):
        context = self._context(
            is_review=True,
            review_source_kind="sandbox",
            window_mode="review",
            context_before_limit=1,
            context_after_limit=1,
            window_before_moves=["— 删除 a1"],
            window_after_moves=["1... Nf6"],
            window_selected_move="1. b4",
            window_current_ply=2,
            window_total_plies=3,
            move_count=2,
        )
        user = build_position_messages(context)[1]["content"]
        self.assertIn("来自沙盒记录", user)
        self.assertIn("编辑步骤", user)
        self.assertIn("— 删除 a1", user)

    def test_summary_prompt_includes_full_score_and_result(self):
        context = self._context(
            move_count=2,
            moves_text="1. e4 e5",
            result_text="1-0",
            game_over=True,
        )
        user = build_summary_messages(context)[1]["content"]
        self.assertIn("【全局棋谱】", user)
        self.assertIn("1. e4 e5", user)
        self.assertIn("【结果】1-0", user)
        self.assertIn("开局阶段", user)
        self.assertIn("中局阶段", user)
        self.assertIn("残局阶段", user)

    def test_followup_messages_append_question_to_a_copy_of_one_page(self):
        history = [
            {"role": "system", "content": "coach"},
            {"role": "user", "content": "position"},
            {"role": "assistant", "content": "analysis"},
        ]
        result = build_followup_messages(history, "为什么推荐这步？")
        self.assertEqual(len(history), 3)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[:3], history)
        self.assertEqual(
            result[-1], {"role": "user", "content": "为什么推荐这步？"}
        )
        self.assertIsNot(result[0], history[0])

    def test_chat_completions_url(self):
        self.assertEqual(
            chat_completions_url("https://api.openai.com/v1/"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            chat_completions_url("https://example.test/v1/chat/completions"),
            "https://example.test/v1/chat/completions",
        )


class TestLLMClient(unittest.TestCase):
    def test_chat_completion_speaks_openai_protocol_to_local_server(self):
        captured = {}
        payloads = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                captured["path"] = self.path
                captured["auth"] = self.headers.get("Authorization")
                captured["payload"] = json.loads(
                    self.rfile.read(length).decode("utf-8")
                )
                payloads.append(captured["payload"])
                body = json.dumps(
                    {"choices": [{"message": {"content": "测试回复"}}]},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            content = chat_completion(
                f"http://127.0.0.1:{server.server_port}/v1",
                "sk-test",
                "test-model",
                [{"role": "user", "content": "hello"}],
            )
            chat_completion(
                f"http://127.0.0.1:{server.server_port}/v1",
                "sk-test",
                "test-model",
                [{"role": "user", "content": "hello"}],
                disable_thinking=True,
            )
            fallback_chunks = []
            fallback_content = chat_completion(
                f"http://127.0.0.1:{server.server_port}/v1",
                "sk-test",
                "test-model",
                [{"role": "user", "content": "hello"}],
                timeout=None,
                stream=True,
                on_chunk=fallback_chunks.append,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(content, "测试回复")
        self.assertEqual(fallback_content, "测试回复")
        self.assertEqual(fallback_chunks, ["测试回复"])
        self.assertEqual(captured["path"], "/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer sk-test")
        self.assertEqual(captured["payload"]["model"], "test-model")
        self.assertEqual(
            captured["payload"]["messages"],
            [{"role": "user", "content": "hello"}],
        )
        self.assertNotIn("reasoning_effort", payloads[0])
        self.assertNotIn("stream", payloads[0])
        self.assertEqual(payloads[1]["reasoning_effort"], "none")
        self.assertTrue(payloads[2]["stream"])

    def test_streaming_chat_completion_parses_sse_deltas(self):
        captured = {}
        chunks = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                captured["payload"] = json.loads(
                    self.rfile.read(length).decode("utf-8")
                )
                captured["accept"] = self.headers.get("Accept")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in ("你", "好", "世界"):
                    self.wfile.write(
                        (
                            "data: "
                            + json.dumps(
                                {
                                    "choices": [
                                        {"delta": {"content": piece}}
                                    ]
                                },
                                ensure_ascii=False,
                            )
                            + "\n\n"
                        ).encode("utf-8")
                    )
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

            def log_message(self, fmt, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            content = chat_completion(
                f"http://127.0.0.1:{server.server_port}/v1",
                "sk-test",
                "test-model",
                [{"role": "user", "content": "hello"}],
                timeout=None,
                disable_thinking=True,
                stream=True,
                on_chunk=chunks.append,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(content, "你好世界")
        self.assertEqual(chunks, ["你", "好", "世界"])
        self.assertTrue(captured["payload"]["stream"])
        self.assertEqual(captured["payload"]["reasoning_effort"], "none")
        self.assertIn("text/event-stream", captured["accept"])

    def test_streaming_stop_event_raises_after_partial_chunk(self):
        stop_event = threading.Event()
        chunks = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    self.wfile.write(
                        b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                    )
                    self.wfile.flush()
                    time.sleep(0.25)
                    self.wfile.write(
                        b'data: {"choices":[{"delta":{"content":"late"}}]}\n\n'
                    )
                    self.wfile.flush()
                except OSError:
                    pass

            def log_message(self, fmt, *args):
                return

        def on_chunk(text):
            chunks.append(text)
            stop_event.set()

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(LLMStopped):
                chat_completion(
                    f"http://127.0.0.1:{server.server_port}/v1",
                    "sk-test",
                    "test-model",
                    [{"role": "user", "content": "hello"}],
                    timeout=None,
                    stream=True,
                    on_chunk=on_chunk,
                    stop_event=stop_event,
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(chunks, ["partial"])


class TestMouseController(unittest.TestCase):
    def test_coordinate_mapping(self):
        # Mock window geometry: win_x=100, win_y=100, win_w=800, win_h=860, status_h=60, board_h=800, flipped=False
        def mock_geometry():
            return 100, 100, 800, 860, 60, 800, False

        mc = MouseController(mock_geometry)
        # Square size = 800 / 8 = 100
        # a1 (file 0, rank 0 -> grid col 0, row 7):
        # center_x = 100 + (0 + 0.5)*100 = 150
        # center_y = 100 + 60 + (7 - 0 + 0.5)*100 = 160 + 750 = 910
        coords = mc.square_to_screen_coords("a1")
        self.assertEqual(coords, (150, 910))

        # e4 (file 4, rank 3 -> grid col 4, row 4):
        # center_x = 100 + (4 + 0.5)*100 = 550
        # center_y = 100 + 60 + (7 - 3 + 0.5)*100 = 160 + 450 = 610
        coords = mc.square_to_screen_coords("e4")
        self.assertEqual(coords, (550, 610))

    def test_flipped_coordinate_mapping(self):
        # Flipped geometry (Black on bottom)
        def mock_geometry_flipped():
            return 100, 100, 800, 860, 60, 800, True

        mc = MouseController(mock_geometry_flipped)
        # In flipped view:
        # a1 (file 0, rank 0) is at top right:
        # center_x = 100 + (7 - 0 + 0.5)*100 = 850
        # center_y = 100 + 60 + (0 + 0.5)*100 = 210
        coords_a1 = mc.square_to_screen_coords("a1")
        self.assertEqual(coords_a1, (850, 210))

        # e7 (file 4, rank 6) in flipped view:
        # center_x = 100 + (7 - 4 + 0.5)*100 = 450
        # center_y = 100 + 60 + (6 + 0.5)*100 = 810
        coords_e7 = mc.square_to_screen_coords("e7")
        self.assertEqual(coords_e7, (450, 810))


class TestEngineWorker(unittest.TestCase):
    def test_stockfish_analysis(self):
        if not os.path.exists(STOCKFISH_PATH):
            self.skipTest("Stockfish binary not found")

        results = []
        def on_result(best_move, eval_str, from_sq, to_sq):
            results.append((best_move, eval_str, from_sq, to_sq))

        worker = EngineWorker(callback=on_result)
        self.assertTrue(worker.start())

        # Test initial position analysis
        bs = BoardState()
        worker.request_analysis(bs.get_fen(), is_bottom_turn=True)

        import time
        for _ in range(20):
            if results:
                break
            time.sleep(0.1)

        worker.stop()
        self.assertTrue(len(results) > 0)
        best_move, eval_str, from_sq, to_sq = results[-1]
        self.assertIsNotNone(best_move)
        self.assertIsNotNone(from_sq)
        self.assertIsNotNone(to_sq)
        print(f"Engine test passed! Best move: {best_move}, Eval: {eval_str}")

    def test_move_scores_for_selected_piece(self):
        if not os.path.exists(STOCKFISH_PATH):
            self.skipTest("Stockfish binary not found")

        results = []
        worker = EngineWorker(move_score_callback=lambda *args: results.append(args))
        self.assertTrue(worker.start())

        bs = BoardState()
        moves = [
            move.uci()
            for move in bs.get_board_copy().legal_moves
            if move.from_square == chess.G1
        ]
        worker.request_move_scores(bs.get_fen(), "g1", moves, 77)

        import time
        for _ in range(100):
            if results:
                break
            time.sleep(0.05)

        worker.stop()
        self.assertTrue(results, "move-score callback was not called")
        request_id, fen, from_sq, scores, error = results[-1]
        self.assertEqual(request_id, 77)
        self.assertEqual(fen, bs.get_fen())
        self.assertEqual(from_sq, "g1")
        self.assertIsNone(error)
        self.assertEqual(set(scores.keys()), {chess.F3, chess.H3})
        for square, score in scores.items():
            self.assertEqual(score.to_square, square)
            self.assertTrue(score.cp is not None or score.mate is not None)
            self.assertIn(score.san, {"Nf3", "Nh3"})
            self.assertTrue(score.pv)
            self.assertTrue(score.pv_san)
        print(
            "Move score test passed:",
            {chess.square_name(k): v.label for k, v in scores.items()},
        )

    def test_best_move_available_regardless_of_bottom_flag(self):
        """The UI gates hint visibility itself (sandbox switches / F flip)."""
        if not os.path.exists(STOCKFISH_PATH):
            self.skipTest("Stockfish binary not found")

        results = []
        worker = EngineWorker(callback=lambda *args: results.append(args))
        self.assertTrue(worker.start())
        bs = BoardState()
        # False used to mean "don't calculate a best move"; now the worker
        # always reports the side-to-move best move and the UI decides whether
        # to display it.
        worker.request_analysis(bs.get_fen(), False)

        import time
        for _ in range(100):
            if results:
                break
            time.sleep(0.05)

        worker.stop()
        self.assertTrue(results, "analysis callback was not called")
        best_move, _eval_str, from_sq, to_sq = results[-1]
        self.assertIsNotNone(best_move)
        self.assertIsNotNone(from_sq)
        self.assertIsNotNone(to_sq)


class TestEngineQueuePolicy(unittest.TestCase):
    @staticmethod
    def _tasks(worker):
        return list(worker._queue.queue)

    def test_score_request_keeps_pending_analysis(self):
        worker = EngineWorker()
        worker.request_analysis("fen-1", True)
        worker.request_move_scores("fen-1", "g1", ["g1f3"], 1)
        self.assertEqual([task[0] for task in self._tasks(worker)], ["analysis", "move_scores"])

        # A newer score request replaces the old one but keeps the analysis.
        worker.request_move_scores("fen-1", "g1", ["g1h3"], 2)
        tasks = self._tasks(worker)
        self.assertEqual([task[0] for task in tasks], ["analysis", "move_scores"])
        self.assertEqual(tasks[-1][-1], 2)

        worker.cancel_move_scores()
        self.assertEqual([task[0] for task in self._tasks(worker)], ["analysis"])

        # A new position makes any pending score request stale.
        worker.request_move_scores("fen-2", "g2", ["g2g3"], 3)
        worker.request_analysis("fen-2", False)
        tasks = self._tasks(worker)
        self.assertEqual([task[0] for task in tasks], ["analysis"])
        self.assertEqual(tasks[0][1], "fen-2")

    def test_strength_change_survives_analysis_refresh(self):
        worker = EngineWorker()
        worker.set_strength(True, 3500)
        worker.request_analysis("fen-1", True)
        self.assertEqual(
            [task[0] for task in self._tasks(worker)],
            ["set_strength", "analysis"],
        )

        # A second strength change must still be applied before the fresh
        # analysis, even though the older pending strength task is replaced.
        worker.set_strength(False, 2000)
        worker.request_analysis("fen-2", True)
        self.assertEqual(
            [task[0] for task in self._tasks(worker)],
            ["set_strength", "analysis"],
        )
        self.assertEqual(worker.ai_elo, 2000)
        self.assertFalse(worker.ai_unlimited)


class TestAIStrength(unittest.TestCase):
    def test_unlimited_disables_limit_strength(self):
        self.assertEqual(
            strength_options(True, 3500, 1320, 3190),
            {"UCI_LimitStrength": False},
        )

    def test_elo_is_clamped_to_engine_bounds(self):
        self.assertEqual(
            strength_options(False, 3500, 1320, 3190)["UCI_Elo"], 3190
        )
        self.assertEqual(
            strength_options(False, 500, 1320, 3190)["UCI_Elo"], 1320
        )

    def test_elo_in_range_is_preserved(self):
        self.assertEqual(
            strength_options(False, 2000, 1320, 3190)["UCI_Elo"], 2000
        )

    def test_defaults_match_requested_3500(self):
        from config import DEFAULT_AI_ELO, DEFAULT_AI_UNLIMITED

        self.assertEqual(DEFAULT_AI_ELO, 3500)
        self.assertFalse(DEFAULT_AI_UNLIMITED)

    def test_analysis_search_profiles_are_fixed(self):
        limited = analysis_limit(False)
        self.assertEqual((limited.depth, limited.time), (15, 0.5))
        unlimited = analysis_limit(True)
        self.assertEqual((unlimited.depth, unlimited.time), (30, 1.0))

    def test_move_score_search_profiles_have_time_cap(self):
        limited = move_eval_limit(False)
        self.assertEqual((limited.depth, limited.time), (12, 1.0))
        unlimited = move_eval_limit(True)
        self.assertEqual((unlimited.depth, unlimited.time), (16, 1.0))


if __name__ == "__main__":
    unittest.main()
