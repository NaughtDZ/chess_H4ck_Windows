"""
Main Application Window for Chess Assistant.
Manages window lifecycle, frameless top-level overlay, dragging, resizing,
keyboard shortcut dispatch, transparency control, and links UI with the core
engine analysis workers and mouse controller.
"""
import copy
import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog
from typing import Optional, Tuple

import chess

import config
from core import analysis
from core.board_state import BoardState, PIECE_NAMES_ZH
from core.deep_analysis import DeepAnalysisWorker
from core.engine import EngineWorker
from core.engine_settings import (
    DEEP_KEYS,
    MAIN_KEYS,
    REVIEW_KEYS,
    apply_engine_settings,
    get_engine_settings_path,
    load_engine_settings,
    save_engine_settings,
)
from core.game_record import (
    build_record_text,
    describe_last_moves,
    format_move_text,
    format_record_window,
)
from core.llm_assist import board_ascii
from core.llm_config import DEFAULTS as LLM_DEFAULTS
from core.mouse_controller import MouseController
from core.review import (
    ReviewError,
    ReviewGame,
    get_last_game_path,
    load_last_game,
    record_from_board_move,
    records_to_review_game,
    review_game_from_fen,
    review_game_from_pgn,
    review_game_to_pgn,
    save_last_game,
)
from core.review_analysis import analyze_game_for_annotations
from core.tablebase import (
    SyzygyTablebase,
    TablebaseResult,
    load_tablebase_path,
    save_tablebase_path,
)
from ui.status_bar import StatusBar
from ui.board_canvas import BoardCanvas
from ui.settings_panel import SettingsPanel


DEFAULT_RISK_HINT = "风险: 数字=敌方攻击子数 · 越红越危险"
DEFAULT_GAIN_HINT = "收益: ×吃子 +将 #杀 叉/牵/胁 !风险 · 悬停落点看对手应手"


class ChessOverlayApp(tk.Tk):
    def __init__(self):
        super().__init__()

        # Load persisted engine/strength settings before any analysis worker
        # is created, so the first search already uses the saved budgets.
        self.engine_settings_path = get_engine_settings_path()
        self.engine_settings = apply_engine_settings(
            load_engine_settings(self.engine_settings_path)
        )

        # Window geometry
        self.win_x = 300
        self.win_y = 150
        self.board_size = config.DEFAULT_BOARD_HEIGHT
        self.status_height = config.STATUS_BAR_HEIGHT
        self.win_width = self.board_size
        self.win_height = self.status_height + self.board_size

        # Frameless, top-most, translucent window
        self.window_alpha = config.DEFAULT_WINDOW_ALPHA
        self.overrideredirect(True)
        self.attributes('-topmost', True)
        self.attributes('-alpha', self.window_alpha)
        self.geometry(f"{self.win_width}x{self.win_height}+{self.win_x}+{self.win_y}")
        self.configure(bg=config.COLOR_BOARD_BG)

        # Set App / Taskbar Icon
        if os.path.exists(config.LOGO_ICO_PATH):
            try:
                self.iconbitmap(config.LOGO_ICO_PATH)
            except Exception:
                pass
        elif os.path.exists(config.LOGO_PNG_PATH):
            try:
                from PIL import Image, ImageTk
                self._app_icon_photo = ImageTk.PhotoImage(Image.open(config.LOGO_PNG_PATH))
                self.iconphoto(False, self._app_icon_photo)
            except Exception:
                pass

        # Dragging state
        self._drag_start_x = 0
        self._drag_start_y = 0

        # Resizing state
        self._resize_start_x = 0
        self._resize_start_y = 0
        self._initial_board_size = self.board_size

        # Core logic instances
        self.board_state = BoardState(bottom_color=chess.WHITE)
        self.mouse_controller = MouseController(self._get_geometry_info)
        self.tablebase = SyzygyTablebase()
        self._tablebase_result: Optional[TablebaseResult] = None
        self._tablebase_fen: Optional[str] = None

        # Thread-safe bridge: the engine worker only pushes events here, the
        # Tk main thread drains them in _poll_engine_events().
        self._engine_events: "queue.Queue[tuple]" = queue.Queue()
        self.engine_worker = EngineWorker(
            callback=self._on_engine_result,
            move_score_callback=self._on_move_score_result,
        )
        self.engine_worker.ai_unlimited = bool(
            self.engine_settings["ai_unlimited"]
        )
        self.engine_worker.ai_elo = int(self.engine_settings["ai_elo"])
        self.deep_analysis_worker = DeepAnalysisWorker(
            on_progress=self._on_deep_progress,
            on_done=self._on_deep_done,
            on_error=self._on_deep_error,
            on_cancelled=self._on_deep_cancelled,
        )
        self._deep_analysis_job: Optional[int] = None
        self._deep_analysis_fen: Optional[str] = None
        self._deep_analysis_result_fen: Optional[str] = None
        self._deep_analysis_running = False

        # Analysis-layer request bookkeeping
        self._score_request_id = 0
        self._active_score_request_id: Optional[int] = None
        self._active_score_key: Optional[Tuple[str, str]] = None
        # Latest main analysis for the current position.  Storing it lets the
        # sandbox-hint switches and F flip show/hide the hint instantly without
        # another engine search.
        self._analysis_cache: Optional[tuple] = None
        # Continuation PV for the Shift arrows and the MultiPV lines used by
        # the review suggestion panel: (fen, payload).
        self._analysis_pv_cache: Optional[tuple] = None
        self._analysis_lines_cache: Optional[tuple] = None
        # Created lazily by the AI点评 button; hidden by default.
        self.llm_panel = None
        self._shortcut_override = False
        # Review mode keeps the live game untouched in a separate BoardState.
        self._review_mode = False
        self._review_game: Optional[ReviewGame] = None
        self._review_current_ply = 0
        self._review_board_state: Optional[BoardState] = None
        self._review_live_state: Optional[BoardState] = None
        self._review_live_flip = False
        self._review_variation: list = []
        self._review_variation_index = 0
        self._review_variation_anchor: Optional[int] = None
        self._review_analysis_job_id = 0
        self._review_analysis_stop: Optional[threading.Event] = None
        self._review_analysis_running = False
        self._review_analysis_thread: Optional[threading.Thread] = None
        self.review_panel = None
        self.settings_panel = None

        # Build UI Components
        self.status_bar = StatusBar(
            self,
            on_drag_start=self._on_drag_start,
            on_drag_motion=self._on_drag_motion,
            on_alpha_change=self._set_window_alpha,
            initial_alpha=self.window_alpha,
            on_sandbox_change=self._on_sandbox_switch_change,
            on_sandbox_turn_change=self._on_sandbox_turn_change,
            on_deep_analysis=self._on_deep_analysis_click,
            on_tablebase=self._on_tablebase_click,
            on_tablebase_clear=self._on_tablebase_clear,
            on_player_color_change=self._on_player_color_change,
            on_ai_panel_toggle=self._toggle_llm_panel,
            on_export_record=self._export_move_record,
            on_review_toggle=self._on_review_toggle,
            on_import_pgn=self._on_import_pgn_click,
            on_import_fen=self._on_import_fen_click,
            on_settings=self._open_settings,
        )
        self.status_bar.pack(side=tk.TOP, fill=tk.X)
        self.status_bar.set_ai_strength_state(
            self.engine_settings["ai_unlimited"],
            self.engine_settings["ai_elo"],
        )

        self.canvas = BoardCanvas(
            self,
            self.board_state,
            on_move_callback=self._on_user_move,
            on_selection_change=self._on_selection_change,
            on_board_edit=self._on_sandbox_board_edited,
            on_move_hover=self._on_move_hover,
        )
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._sync_sandbox_switches_to_canvas(redraw=False)

        # Bottom Resize Grip Handle
        self._create_resize_grip()

        # Keyboard Bindings
        self._bind_shortcuts()
        self._bind_input_focus_handling()
        self._initialize_tablebase()

        # Start Stockfish Engine
        engine_ok = self.engine_worker.start()
        self.canvas.gain_layer_enabled = engine_ok
        if engine_ok:
            self.status_bar.set_ai_engine_bounds(*self.engine_worker.get_elo_bounds())
            self._set_overlay_hint(DEFAULT_RISK_HINT)
        else:
            self._set_overlay_hint(
                "引擎未就绪 · 仅显示风险层", config.COLOR_STATUS_WARNING
            )

        self._poll_engine_events()
        self._trigger_analysis()

    # ------------------------------------------------------------------
    # Transparency slider
    # ------------------------------------------------------------------

    def _set_window_alpha(self, alpha: float) -> None:
        """Apply a new whole-window transparency value (clamped for safety)."""
        try:
            value = float(alpha)
        except (TypeError, ValueError):
            return
        value = max(config.MIN_WINDOW_ALPHA, min(config.MAX_WINDOW_ALPHA, value))
        self.window_alpha = value
        try:
            self.attributes('-alpha', value)
        except Exception:
            pass

    def _create_resize_grip(self) -> None:
        """Create a draggable resize grip at the bottom-right corner."""
        self.grip = tk.Label(
            self,
            text="◢",
            font=("Segoe UI", 10),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_BOARD_BG,
            cursor="size_nw_se"
        )
        self.grip.place(relx=1.0, rely=1.0, anchor="se", x=-2, y=-2)
        self.grip.bind("<Button-1>", self._on_resize_start)
        self.grip.bind("<B1-Motion>", self._on_resize_motion)

    def _get_geometry_info(self) -> Tuple[int, int, int, int, int, int, bool]:
        """Returns (win_x, win_y, win_w, win_h, status_h, board_h, flipped)."""
        return (
            self.win_x,
            self.win_y,
            self.win_width,
            self.win_height,
            self.status_height,
            self.board_size,
            self.canvas.flipped
        )

    # ------------------------------------------------------------------
    # Window Dragging
    # ------------------------------------------------------------------

    def _on_drag_start(self, event) -> None:
        self._drag_start_x = event.x_root - self.win_x
        self._drag_start_y = event.y_root - self.win_y

    def _on_drag_motion(self, event) -> None:
        self.win_x = event.x_root - self._drag_start_x
        self.win_y = event.y_root - self._drag_start_y
        self.geometry(f"{self.win_width}x{self.win_height}+{self.win_x}+{self.win_y}")
        panel = getattr(self, "llm_panel", None)
        if panel is not None and panel.is_visible():
            try:
                panel.reposition_left_of_main()
            except Exception:
                pass
        review_panel = getattr(self, "review_panel", None)
        if review_panel is not None and review_panel.is_visible():
            try:
                review_panel.reposition_right_of_main()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Window Resizing
    # ------------------------------------------------------------------

    def _on_resize_start(self, event) -> None:
        self._resize_start_x = event.x_root
        self._resize_start_y = event.y_root
        self._initial_board_size = self.board_size

    def _on_resize_motion(self, event) -> None:
        delta_x = event.x_root - self._resize_start_x
        delta_y = event.y_root - self._resize_start_y
        delta = max(delta_x, delta_y)

        new_size = int(self._initial_board_size + delta)
        new_size = max(config.MIN_BOARD_SIZE, min(config.MAX_BOARD_SIZE, new_size))

        self.board_size = new_size
        self.win_width = new_size
        self.win_height = self.status_height + new_size
        self.geometry(f"{self.win_width}x{self.win_height}+{self.win_x}+{self.win_y}")

    # ------------------------------------------------------------------
    # Keyboard Shortcuts
    # ------------------------------------------------------------------

    def _bind_shortcuts(self) -> None:
        """Bind global keyboard shortcuts."""
        self.bind_all("<Escape>", self._on_key_esc)
        self.bind_all("<Key-r>", self._on_key_reset)
        self.bind_all("<Key-R>", self._on_key_reset)
        self.bind_all("<Key-m>", self._on_key_sandbox)
        self.bind_all("<Key-M>", self._on_key_sandbox)
        self.bind_all("<Key-t>", self._on_key_toggle_turn)
        self.bind_all("<Key-T>", self._on_key_toggle_turn)
        self.bind_all("<Key-f>", self._on_key_flip_board)
        self.bind_all("<Key-F>", self._on_key_flip_board)
        self.bind_all("<Left>", self._on_key_undo)
        self.bind_all("<Right>", self._on_key_ai_move)
        self.bind_all("<Home>", self._on_key_home)
        self.bind_all("<End>", self._on_key_end)

    def _shortcut_blocked(self, event=None) -> bool:
        """Do not steal keys while the settings/LLM panel or an input is active."""
        if getattr(self, "_shortcut_override", False):
            return False
        settings_panel = getattr(self, "settings_panel", None)
        if settings_panel is not None:
            try:
                if settings_panel.is_visible():
                    return True
            except Exception:
                pass
        try:
            widget = self.focus_get()
        except Exception:
            return False
        if widget is None:
            return False
        try:
            panel = getattr(self, "llm_panel", None)
            if panel is not None and widget.winfo_toplevel() is panel:
                return True
            if (
                settings_panel is not None
                and widget.winfo_toplevel() is settings_panel
            ):
                return True
            if widget.winfo_class() in {
                "Entry", "TEntry", "Text", "Spinbox", "TSpinbox"
            }:
                return True
        except Exception:
            return False
        return False

    def _bind_input_focus_handling(self) -> None:
        """Release stale input focus when clicking elsewhere in the overlay."""
        # Clicking anywhere outside an input in the main overlay releases the
        # keyboard focus so subsequent shortcuts no longer go into the old
        # entry.  Clicks inside the LLM panel are deliberately excluded.
        self.bind_all("<Button-1>", self._on_global_main_click, add="+")
        self.bind_all("<Button-3>", self._on_global_main_click, add="+")

    def _on_global_main_click(self, event) -> None:
        """Release stale text-entry focus when clicking elsewhere in the main window."""
        try:
            widget = event.widget
            if widget is None or widget.winfo_toplevel() is not self:
                return
            if widget.winfo_class() in {
                "Entry", "TEntry", "Text", "Spinbox", "TSpinbox"
            }:
                return
            current = self.focus_get()
            if current is None:
                return
            try:
                if (
                    current.winfo_toplevel() is self
                    and current.winfo_class()
                    not in {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox"}
                ):
                    return
            except Exception:
                pass
            self.focus_set()
        except Exception:
            pass

    def _on_key_esc(self, event=None) -> None:
        """Exit application cleanly."""
        settings_panel = getattr(self, "settings_panel", None)
        if settings_panel is not None:
            try:
                if settings_panel.is_visible():
                    settings_panel.hide()
                    return
            except Exception:
                pass
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._exit_review_mode()
            return
        print("[App] Exiting application...")
        self._cancel_review_analysis(silent=True)
        self._cancel_deep_analysis(silent=True)
        tablebase = getattr(self, "tablebase", None)
        if tablebase is not None:
            try:
                tablebase.close()
            except Exception:
                pass
        panel = getattr(self, "llm_panel", None)
        if panel is not None:
            try:
                panel.save_config()
            except Exception as exc:
                print(f"[App] LLM config save error: {exc}")
        self.engine_worker.stop()
        self.destroy()
        sys.exit(0)

    def _on_key_reset(self, event=None) -> None:
        """Reset board to start position."""
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._review_message("复盘模式：请用开头/上一步/下一步/末尾或列表切换；退出复盘后再重置")
            return
        self._archive_last_game()
        self.board_state.reset()
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        self.status_bar.update_turn(self.board_state.get_turn_name(), self.board_state.is_bottom_turn())
        self.status_bar.show_key_action("R", "已重置棋盘为开局状态")
        self._trigger_analysis()

    def _on_key_sandbox(self, event=None) -> None:
        """Toggle sandbox edit mode."""
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._review_message("复盘模式：请先退出复盘，再切换沙盒模式")
            return
        is_sandbox = self.board_state.toggle_sandbox()
        # The four per-color switches are only shown in sandbox mode.
        self.status_bar.set_sandbox_controls_visible(is_sandbox)
        self._sync_sandbox_switches_to_canvas(redraw=False)
        self.canvas.clear_selection()
        self.canvas.redraw()
        self.status_bar.update_mode(is_sandbox, is_review=False)
        mode_text = (
            "开启自由沙盒编辑 (右键删子/空格加兵 · 滚轮换子)"
            if is_sandbox
            else "关闭沙盒，进入对局模式"
        )
        self.status_bar.show_key_action("M", mode_text)
        self._trigger_analysis()
        self._render_analysis_ui()

    def _on_key_toggle_turn(self, event=None) -> None:
        """Force toggle active turn (White <-> Black)."""
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._review_message("复盘模式：不能强制切换走棋方；请用 ← / → 浏览对局")
            return
        self.board_state.toggle_turn()
        self.canvas.clear_selection()
        self.canvas.redraw()
        turn_name = self.board_state.get_turn_name()
        self.status_bar.update_turn(turn_name, self.board_state.is_bottom_turn())
        self.status_bar.show_key_action("T", f"强制切换回合为: {turn_name}")
        self.canvas.clear_ai_recommendation()
        self._trigger_analysis()

    def _on_key_flip_board(self, event=None) -> None:
        """Flip board orientation only; our player color is independent."""
        if self._shortcut_blocked(event):
            return
        is_flipped = self.canvas.toggle_flip()
        flipped_text = "黑棋在下" if is_flipped else "白棋在下"
        self.status_bar.show_key_action("F", f"已翻转棋盘: {flipped_text}")

    def _on_player_color_change(self, is_black: bool) -> None:
        """Normal-mode '我执黑' checkbox: choose which side counts as ours."""
        if self._review_mode:
            self.status_bar.set_player_color(
                self.board_state.player_color == chess.BLACK
            )
            return
        if self.board_state.sandbox_mode:
            self.status_bar.set_player_color(
                self.board_state.player_color == chess.BLACK
            )
            return
        color = chess.BLACK if is_black else chess.WHITE
        if color == self.board_state.player_color:
            return
        self._apply_player_color(color)

    def _apply_player_color(self, color: chess.Color) -> None:
        """Set which color the player controls, without touching turn/orientation."""
        self.board_state.player_color = color
        self.status_bar.set_player_color(color == chess.BLACK)
        turn_name = self.board_state.get_turn_name()
        self.status_bar.update_turn(turn_name, self.board_state.is_player_turn())
        side_text = "我方执黑" if color == chess.BLACK else "我方执白"
        self.status_bar.show_key_action("我方", f"已切换: {side_text}")
        # The side to move did not change, so cached analysis is still valid;
        # only the hint visibility and the turn label need refreshing.
        self._render_analysis_ui()

    # ------------------------------------------------------------------
    # Score export and optional LLM commentary panel
    # ------------------------------------------------------------------

    def _current_result_text(self) -> Optional[str]:
        try:
            board = chess.Board(self.board_state.get_fen())
            if board.is_game_over():
                return board.result()
        except Exception:
            pass
        return None

    def _export_move_record(self) -> None:
        """Export the current game record as a UTF-8 .txt file."""
        if self._review_mode:
            self._review_message("复盘模式下请用复盘面板的「导出 PGN」")
            return
        records = self.board_state.get_active_records()
        if not records:
            self.status_bar.show_key_action("导出", "当前还没有可导出的走法")
            self._set_overlay_hint(
                "当前还没有可导出的走法", config.COLOR_STATUS_WARNING
            )
            return
        result = self._current_result_text()
        text = build_record_text(
            records,
            self.board_state.get_fen(),
            result=result or "未终局",
            exported_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        filename = filedialog.asksaveasfilename(
            parent=self,
            title="导出棋谱",
            defaultextension=".txt",
            initialfile=f"chess_record_{datetime.now():%Y%m%d_%H%M%S}.txt",
            filetypes=[("文本棋谱", "*.txt"), ("所有文件", "*.*")],
        )
        if not filename:
            return
        try:
            with open(filename, "w", encoding="utf-8") as handle:
                handle.write(text)
        except Exception as exc:
            messagebox.showerror(
                "导出失败", f"无法写入文件：{exc}", parent=self
            )
            return
        self.status_bar.show_key_action(
            "导出", f"棋谱已导出: {os.path.basename(filename)}"
        )
        self._set_overlay_hint(
            f"棋谱已导出（{len(records)} 步）", config.COLOR_STATUS_SUCCESS
        )

    def _get_llm_context(self) -> dict:
        """Snapshot everything the built-in prompts need."""
        b = self.board_state
        records = self._current_review_records()
        fen = b.get_fen()
        before_limit, after_limit = self._llm_context_limits()
        full_line, current_index, window_mode = self._llm_window_source(records)
        include_window_annotations = window_mode == "review"
        if window_mode == "review":
            selected_index = current_index - 1 if current_index > 0 else None
            if selected_index is not None and before_limit > 0:
                before_indices = list(
                    range(max(0, selected_index - before_limit), selected_index)
                )
            else:
                before_indices = []
            if after_limit > 0:
                after_indices = list(
                    range(
                        current_index,
                        min(len(full_line), current_index + after_limit),
                    )
                )
            else:
                after_indices = []
            selected_move = (
                format_record_window(
                    full_line,
                    [selected_index],
                    include_annotations=True,
                )[0]
                if selected_index is not None
                else None
            )
        else:
            selected_move = None
            if before_limit > 0:
                before_indices = list(
                    range(max(0, current_index - before_limit), current_index)
                )
            else:
                before_indices = []
            after_indices = []
        before_moves = format_record_window(
            full_line,
            before_indices,
            include_annotations=include_window_annotations,
        )
        after_moves = format_record_window(
            full_line,
            after_indices,
            include_annotations=include_window_annotations,
        )
        game_over = False
        result_text = "未终局"
        try:
            board = chess.Board(fen)
            game_over = bool(board.is_game_over())
            if game_over:
                result_text = board.result()
        except Exception:
            pass
        best_move = None
        eval_str = "尚未给出"
        cache = self._analysis_cache
        if cache is not None and cache[0] == fen:
            best_move = cache[1]
            eval_str = cache[2] or "尚未给出"
        last = describe_last_moves(records)
        try:
            current_board = chess.Board(fen)
            starting_board = chess.Board()
            is_initial_position = (
                current_board.board_fen() == starting_board.board_fen()
                and current_board.turn == starting_board.turn
                and current_board.castling_rights == starting_board.castling_rights
                and current_board.ep_square == starting_board.ep_square
            )
        except Exception:
            is_initial_position = False
        if self._review_mode:
            player_color_text = "未指定（复盘）"
        else:
            player_color_text = "黑方" if b.player_color == chess.BLACK else "白方"
        review_source_kind = (
            self._review_game.source_kind
            if self._review_mode and self._review_game is not None
            else None
        )
        return {
            "fen": fen,
            "side_to_move": "白方" if b.turn == chess.WHITE else "黑方",
            "player_color": player_color_text,
            "board_ascii": board_ascii(fen),
            "last_white": last.get(chess.WHITE),
            "last_black": last.get(chess.BLACK),
            "engine_best_move": best_move,
            "engine_eval": eval_str,
            "move_count": len(records),
            "moves_text": format_move_text(
                records, include_annotations=bool(self._review_mode)
            ),
            "result_text": result_text,
            "game_over": game_over,
            "is_sandbox": b.sandbox_mode,
            "is_review": bool(self._review_mode),
            "is_initial_position": is_initial_position,
            "window_mode": window_mode,
            "variation_anchor": self._review_variation_anchor if self._review_mode else None,
            "window_start_fen": (
                full_line[before_indices[0]].fen_before if before_indices
                else full_line[current_index - 1].fen_before if selected_move else None
            ),
            "context_before_limit": before_limit,
            "context_after_limit": after_limit,
            "window_before_moves": before_moves,
            "window_after_moves": after_moves,
            "window_selected_move": selected_move,
            "window_current_ply": current_index,
            "window_total_plies": len(full_line),
            "review_source_kind": review_source_kind,
        }

    def _llm_context_limits(self) -> tuple[int, int]:
        panel = getattr(self, "llm_panel", None)
        if panel is not None and hasattr(panel, "get_context_steps"):
            try:
                before, after = panel.get_context_steps()
                return max(0, int(before)), max(0, int(after))
            except Exception:
                pass
        return (
            int(LLM_DEFAULTS["context_before"]),
            int(LLM_DEFAULTS["context_after"]),
        )

    def _llm_window_source(self, prefix_records):
        """Return (full line, current index, mode) for the AI context window."""
        if not self._review_mode or self._review_game is None:
            full_line = list(prefix_records)
            return full_line, len(full_line), "live"
        game = self._review_game
        if self._in_review_variation():
            anchor = self._review_variation_anchor or 0
            full_line = game.records_at(anchor) + list(self._review_variation)
            current_index = anchor + self._review_variation_index
        else:
            full_line = game.records_at(game.total_plies)
            current_index = self._review_current_ply
        current_index = max(0, min(int(current_index), len(full_line)))
        return full_line, current_index, "review"

    def _current_review_records(self):
        """Return the exact mainline/variation prefix for LLM context.

        ReviewMove objects are annotated asynchronously by pre-analysis, so
        the BoardState snapshot loaded earlier may not have the latest
        annotation strings.  Build the prefix from the review model instead
        of relying on the cached BoardState.move_history.
        """
        game = self._review_game
        if not self._review_mode or game is None:
            # Live normal play uses the normal game record; live sandbox uses
            # its separate move/edit record.
            return self.board_state.get_active_records()
        if self._in_review_variation():
            anchor = self._review_variation_anchor or 0
            return game.records_at(anchor) + list(
                self._review_variation[: self._review_variation_index]
            )
        return game.records_at(self._review_current_ply)

    def _toggle_llm_panel(self) -> None:
        """One-click show/hide for the left-side LLM commentary panel."""
        panel = getattr(self, "llm_panel", None)
        if panel is None:
            from ui.llm_panel import LLMPanel
            panel = LLMPanel(
                self,
                context_provider=self._get_llm_context,
                on_visibility_change=self._on_llm_visibility_change,
            )
            self.llm_panel = panel
        if panel.is_visible():
            panel.hide()
        else:
            panel.show()

    def _on_llm_visibility_change(self, is_open: bool) -> None:
        self.status_bar.set_ai_panel_open(is_open)

    def _notify_llm_analysis_updated(self) -> None:
        panel = getattr(self, "llm_panel", None)
        if (
            panel is None
            or not hasattr(panel, "is_visible")
            or not panel.is_visible()
        ):
            return
        try:
            panel.notify_analysis_updated()
        except Exception as exc:
            print(f"[App] LLM notify error: {exc}")

    # ------------------------------------------------------------------
    # Manual deep analysis (separate full-strength engine)
    # ------------------------------------------------------------------

    def _on_deep_analysis_click(self) -> None:
        if getattr(self, "_deep_analysis_running", False):
            self._cancel_deep_analysis(silent=False)
            self.status_bar.show_key_action("深度", "已停止深度分析")
            return
        fen = self.board_state.get_fen()
        try:
            board = chess.Board(fen)
            if not board.is_valid():
                self.status_bar.show_key_action(
                    "深度", "当前局面不合法，无法深度分析"
                )
                return
            if board.is_game_over():
                self.status_bar.show_key_action(
                    "深度", "当前对局已经结束"
                )
                return
        except Exception:
            self.status_bar.show_key_action("深度", "当前局面无法解析")
            return
        self._cancel_deep_analysis(silent=True)
        seconds = config.DEEP_ANALYSIS_TIME_LIMIT_MS / 1000.0
        try:
            job_id = self.deep_analysis_worker.start(
                fen, time_limit_s=seconds
            )
        except Exception as exc:
            self.status_bar.show_key_action(
                "深度", f"无法启动深度分析：{exc}"
            )
            return
        self._deep_analysis_job = job_id
        self._deep_analysis_fen = fen
        self._deep_analysis_result_fen = None
        self._deep_analysis_running = True
        self.status_bar.set_deep_analysis_running(True)
        self.status_bar.show_key_action(
            "深度", f"开始深度分析（最多 {seconds:.0f} 秒，可随时停止）"
        )

    def _cancel_deep_analysis(self, *, silent: bool = True) -> None:
        worker = getattr(self, "deep_analysis_worker", None)
        if worker is not None:
            try:
                worker.stop()
            except Exception:
                pass
        self._deep_analysis_job = None
        self._deep_analysis_fen = None
        self._deep_analysis_result_fen = None
        self._deep_analysis_running = False
        status_bar = getattr(self, "status_bar", None)
        if status_bar is not None and hasattr(
            status_bar, "set_deep_analysis_running"
        ):
            try:
                status_bar.set_deep_analysis_running(False)
            except Exception:
                pass

    def _on_deep_progress(self, job_id: int, result: dict) -> None:
        self._engine_events.put(("deep_progress", job_id, result))

    def _on_deep_done(self, job_id: int, result: dict) -> None:
        self._engine_events.put(("deep_done", job_id, result))

    def _on_deep_error(self, job_id: int, message: str) -> None:
        self._engine_events.put(("deep_error", job_id, message))

    def _on_deep_cancelled(self, job_id: int) -> None:
        self._engine_events.put(("deep_cancelled", job_id))

    def _apply_deep_result(self, result: dict, *, final: bool) -> None:
        fen = result.get("fen")
        if not fen or fen != self.board_state.get_fen():
            return
        depth = result.get("depth")
        eval_str = result.get("eval_str") or "分析中"
        if depth is not None:
            eval_str = f"{eval_str} · d{depth}"
        best_move = result.get("best_move")
        from_sq = result.get("from_sq")
        to_sq = result.get("to_sq")
        self._analysis_cache = (
            fen,
            best_move,
            eval_str,
            from_sq,
            to_sq,
        )
        pv = [str(uci) for uci in (result.get("pv") or []) if uci]
        self._analysis_pv_cache = (fen, tuple(pv)) if pv else None
        if self.__dict__.get("_review_mode", False) and pv:
            # Manual deep analysis can own the display while the shallow
            # MultiPV result is ignored; still show its line rather than an
            # endless "calculating" state when no 3-line cache exists yet.
            lines_cache = self.__dict__.get("_analysis_lines_cache")
            if lines_cache is None or lines_cache[0] != fen:
                self._analysis_lines_cache = (
                    fen,
                    (
                        {
                            "pv": pv,
                            "white_cp": result.get("white_cp"),
                            "white_mate": result.get("white_mate"),
                        },
                    ),
                )
        self._render_analysis_ui()
        elapsed = result.get("elapsed")
        elapsed_label = f"{elapsed:.1f}s" if elapsed is not None else "—"
        verb = "完成" if final else "中"
        self.status_bar.show_key_action(
            "深度",
            f"深度分析{verb}：{eval_str} · 用时{elapsed_label}",
        )
        if final:
            self._notify_llm_analysis_updated()

    # ------------------------------------------------------------------
    # Syzygy endgame tablebases
    # ------------------------------------------------------------------

    def _initialize_tablebase(self) -> None:
        path = load_tablebase_path()
        if not path:
            self.engine_worker.set_tablebase_path(None)
            self.status_bar.set_tablebase_status(False)
            return
        info = self.tablebase.load(path)
        if info is None:
            self.engine_worker.set_tablebase_path(None)
            self.status_bar.set_tablebase_status(False)
            print(
                f"[Tablebase] Saved Syzygy path unavailable: "
                f"{self.tablebase.last_reason}"
            )
            return
        self.engine_worker.set_tablebase_path(self.tablebase.path)
        self.status_bar.set_tablebase_status(True)
        print(
            f"[Tablebase] Syzygy loaded: max {info.max_pieces} pieces, "
            f"WDL {info.wdl_files}, DTZ {info.dtz_files}"
        )

    def _on_tablebase_click(self) -> None:
        initial = self.tablebase.path or os.path.expanduser("~")
        folder = filedialog.askdirectory(
            parent=self,
            title="选择 Syzygy 残局库文件夹",
            initialdir=initial,
            mustexist=True,
        )
        if not folder:
            return
        info = self.tablebase.load(folder)
        if info is None:
            messagebox.showerror(
                "残局库无效",
                "未找到可用的 Syzygy 残局库文件。\n"
                "请选择包含 .rtbw 文件（通常也包含 .rtbz）的文件夹。\n\n"
                f"原因：{self.tablebase.last_reason}",
                parent=self,
            )
            return
        save_tablebase_path(self.tablebase.path or folder)
        self.engine_worker.set_tablebase_path(self.tablebase.path)
        self.status_bar.set_tablebase_status(True)
        self.status_bar.show_key_action(
            "残局库",
            f"已加载 Syzygy：最多 {info.max_pieces} 子，"
            f"WDL {info.wdl_files} / DTZ {info.dtz_files} 个文件",
        )
        self._trigger_analysis()

    def _on_tablebase_clear(self) -> None:
        self.tablebase.clear()
        save_tablebase_path("")
        self.engine_worker.set_tablebase_path(None)
        self.status_bar.set_tablebase_status(False)
        self._tablebase_result = None
        self._tablebase_fen = None
        self.status_bar.show_key_action("残局库", "已清除 Syzygy 残局库设置")
        self._trigger_analysis()

    # ------------------------------------------------------------------
    # Review mode
    # ------------------------------------------------------------------

    def _archive_last_game(self) -> None:
        """Persist the latest non-empty normal game for later review."""
        if self._review_mode:
            return
        state = self.board_state
        if state.sandbox_mode:
            return
        records = state.get_move_history()
        if not records:
            return
        try:
            result = self._current_result_text() or "*"
            save_last_game(get_last_game_path(), records, result=result)
        except Exception as exc:
            print(f"[App] last-game archive error: {exc}")

    def _on_review_toggle(self) -> None:
        if self._review_mode:
            self._exit_review_mode()
        else:
            self._review_load_recent()

    def _ensure_review_panel(self):
        if self.review_panel is None:
            from ui.review_panel import ReviewPanel

            self.review_panel = ReviewPanel(
                self,
                on_recent=self._review_load_recent,
                on_import_pgn=self._on_import_pgn_click,
                on_import_fen=self._on_import_fen_click,
                on_jump=self._set_review_ply,
                on_nav=self._review_navigate,
                on_variation_jump=self._set_review_variation_index,
                on_return_mainline=self._return_to_mainline,
                on_analyze_all=self._on_analyze_all_click,
                on_cancel_analysis=self._on_cancel_review_analysis_click,
                on_flip=self._on_review_flip,
                on_exit=self._exit_review_mode,
                on_copy_fen=self._review_copy_fen,
                on_export_pgn=self._review_export_pgn,
                on_suggestion_click=self._on_review_suggestion_click,
            )
        return self.review_panel

    def _on_review_flip(self) -> None:
        try:
            self.focus_set()
        except tk.TclError:
            pass
        is_flipped = self.canvas.toggle_flip()
        flipped_text = "黑棋在下" if is_flipped else "白棋在下"
        self._review_message(f"已翻转棋盘: {flipped_text}")

    def _review_message(self, text: str) -> None:
        self.status_bar.show_key_action("复盘", text)
        if self.review_panel is not None:
            self.review_panel.set_status(text)

    def _review_load_recent(self) -> None:
        """Load the live game if it has moves, otherwise the archived last game."""
        if self._review_mode and self._review_live_state is not None:
            source_state = self._review_live_state
        else:
            source_state = self.board_state
        game: Optional[ReviewGame] = None
        normal_records = source_state.get_move_history()
        sandbox_records = source_state.get_sandbox_history()
        if source_state.sandbox_mode:
            if sandbox_records:
                try:
                    game = records_to_review_game(
                        sandbox_records,
                        title="沙盒记录",
                        source_kind="sandbox",
                    )
                except ReviewError as exc:
                    print(f"[Review] sandbox game conversion error: {exc}")
            elif normal_records:
                try:
                    game = records_to_review_game(normal_records, title="最近对局")
                except ReviewError as exc:
                    print(f"[Review] live game conversion error: {exc}")
        else:
            if normal_records:
                try:
                    game = records_to_review_game(normal_records, title="最近对局")
                except ReviewError as exc:
                    print(f"[Review] live game conversion error: {exc}")
            elif sandbox_records:
                try:
                    game = records_to_review_game(
                        sandbox_records,
                        title="最近沙盒记录",
                        source_kind="sandbox",
                    )
                except ReviewError as exc:
                    print(f"[Review] sandbox game conversion error: {exc}")
        if game is None:
            game = load_last_game(get_last_game_path())
        if game is None:
            if self._review_mode:
                self._review_message(
                    "没有可用的最近对局；可继续当前复盘或导入 PGN / FEN"
                )
                return
            panel = self._ensure_review_panel()
            panel.set_game(None)
            panel.set_status("还没有可复盘的最近对局；请先走几步，或导入 PGN / FEN")
            panel.show()
            self.status_bar.set_review_summary("复盘: 暂无最近对局，可导入 PGN / FEN")
            self.status_bar.show_key_action("复盘", "暂无最近对局，可导入 PGN 或 FEN")
            return
        self._enter_review_game(game, 0)

    def _enter_review_game(self, game: ReviewGame, start_ply: int = 0) -> None:
        self._cancel_review_analysis(silent=True)
        first_entry = not self._review_mode
        if first_entry:
            live = self.board_state
            self._review_live_state = live
            self._review_live_flip = bool(self.canvas.flipped)
            self._review_mode = True
            self._review_board_state = BoardState(bottom_color=live.player_color)
            self.status_bar.set_review_active(True)
            self.status_bar.update_mode(False, is_review=True)
        self._review_game = game
        self._review_current_ply = 0
        self._set_review_ply(start_ply)
        panel = self._ensure_review_panel()
        panel.set_game(game, self._review_current_ply)
        panel.set_progress(0, 0)
        panel.set_analysis_state(
            False,
            "可点「全流程分析」"
            if game.moves
            else "FEN 局面无主线走法",
        )
        panel.show()
        self._review_message("复盘就绪：←/→ 切换，或点击步数列表")

    def _clear_review_variation(self) -> None:
        self._review_variation = []
        self._review_variation_index = 0
        self._review_variation_anchor = None

    def _in_review_variation(self) -> bool:
        return self._review_variation_anchor is not None

    def _apply_review_position(
        self,
        fen: str,
        records,
        overlay_text: str,
    ) -> None:
        """Load one review/variation position without touching the live game."""
        live = self._review_live_state
        state = self._review_board_state
        if state is None:
            state = BoardState(bottom_color=live.player_color if live else chess.WHITE)
            self._review_board_state = state
        if live is not None:
            state.player_color = live.player_color
        state.load_position(fen, records)
        self.board_state = state
        self.canvas.board_state = state
        self._analysis_cache = None
        self._analysis_pv_cache = None
        self._analysis_lines_cache = None
        self._active_score_request_id = None
        self._active_score_key = None
        self.engine_worker.cancel_move_scores()
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        self.status_bar.set_sandbox_turn(state.turn == chess.WHITE)
        self.status_bar.update_turn(state.get_turn_name(), state.is_bottom_turn())
        self._set_overlay_hint(overlay_text, config.COLOR_STATUS_MUTED)
        self._trigger_analysis()

    def _set_review_ply(self, ply: int) -> None:
        """Show the immutable mainline position after ``ply`` moves.

        Any active variation is discarded: clicking/jumping to a mainline move
        immediately returns to ordinary review mode.
        """
        game = self._review_game
        if game is None:
            return
        try:
            ply = int(ply)
        except Exception:
            return
        ply = max(0, min(game.total_plies, ply))
        self._clear_review_variation()
        self._review_current_ply = ply
        last = game.move_at(ply)
        if last is not None:
            overlay_text = (
                f"复盘: 上一步 {last.san} · 第 {ply}/{game.total_plies} 步"
            )
        else:
            overlay_text = "复盘: 起始局面（← / → 切换着法；可直接走子研究变体）"
        try:
            self._apply_review_position(
                game.fen_at(ply), game.records_at(ply), overlay_text
            )
        except Exception as exc:
            self._review_message(f"无法载入复盘局面：{exc}")
            return
        self.status_bar.set_review_summary(
            f"复盘: {game.title} · 第 {ply}/{game.total_plies} 步"
        )
        if self.review_panel is not None:
            self.review_panel.set_game(game, ply)
            self.review_panel.set_status(
                f"主线第 {ply} / {game.total_plies} 步"
            )

    def _variation_position_fen(self, index: int) -> str:
        game = self._review_game
        anchor = self._review_variation_anchor
        if game is None or anchor is None:
            raise ReviewError("当前没有活动的变体")
        board = chess.Board(game.fen_at(anchor))
        for record in self._review_variation[:index]:
            move = chess.Move.from_uci(record.uci)
            if move not in board.legal_moves:
                raise ReviewError(f"变体走法不合法：{record.text}")
            board.push(move)
        return board.fen()

    def _set_review_variation_index(self, index: int) -> None:
        """Show a position inside the current variation line."""
        game = self._review_game
        anchor = self._review_variation_anchor
        if game is None or anchor is None:
            return
        try:
            index = max(0, min(len(self._review_variation), int(index)))
        except Exception:
            return
        if index == self._review_variation_index:
            return
        self._review_variation_index = index
        try:
            fen = self._variation_position_fen(index)
        except Exception as exc:
            self._review_message(f"无法载入变体局面：{exc}")
            return
        records = game.records_at(anchor) + list(self._review_variation[:index])
        if index > 0:
            last = self._review_variation[index - 1]
            overlay_text = (
                f"变体: 上一步 {last.text} · {index}/{len(self._review_variation)} 步"
            )
        else:
            overlay_text = (
                f"变体: 主线第 {anchor} 步（点击主线走子或「返回主线」退出）"
            )
        try:
            self._apply_review_position(fen, records, overlay_text)
        except Exception as exc:
            self._review_message(f"无法载入变体局面：{exc}")
            return
        self.status_bar.set_review_summary(
            f"复盘变体: 主线第 {anchor} 步 · {index}/{len(self._review_variation)} 步"
        )
        if self.review_panel is not None:
            self.review_panel.set_variation(
                self._review_variation, index, anchor
            )
            self.review_panel.set_status(
                f"变体第 {index} / {len(self._review_variation)} 步 · "
                "点击主线着法或「返回主线」退出"
            )

    def _review_navigate(self, action: str) -> None:
        """Panel navigation buttons: operate on variation if active, else mainline."""
        if not self._review_mode or self._review_game is None:
            return
        if self._in_review_variation():
            total = len(self._review_variation)
            if action == "start":
                self._set_review_variation_index(0)
            elif action == "prev":
                self._set_review_variation_index(self._review_variation_index - 1)
            elif action == "next":
                self._set_review_variation_index(self._review_variation_index + 1)
            elif action == "end":
                self._set_review_variation_index(total)
            return
        if action == "start":
            self._set_review_ply(0)
        elif action == "prev":
            self._set_review_ply(self._review_current_ply - 1)
        elif action == "next":
            self._set_review_ply(self._review_current_ply + 1)
        elif action == "end":
            self._set_review_ply(self._review_game.total_plies)

    def _return_to_mainline(self) -> None:
        """Discard the variation and return to its anchor on the mainline."""
        anchor = self._review_variation_anchor
        if anchor is None:
            return
        self._set_review_ply(anchor)
        self._review_message(f"已返回主线第 {anchor} 步")

    # ------------------------------------------------------------------
    # Review full-game pre-analysis (annotations)
    # ------------------------------------------------------------------

    def _on_analyze_all_click(self) -> None:
        self._start_review_analysis(auto=False)

    def _on_cancel_review_analysis_click(self) -> None:
        if not self._review_analysis_running:
            return
        self._cancel_review_analysis(message="预分析已停止")
        self._review_message("已停止全流程预分析")

    def _cancel_review_analysis(
        self,
        *,
        silent: bool = False,
        message: str = "预分析已停止",
    ) -> None:
        stop_event = self._review_analysis_stop
        if stop_event is not None:
            stop_event.set()
        self._review_analysis_job_id += 1
        was_running = self._review_analysis_running
        self._review_analysis_stop = None
        self._review_analysis_running = False
        self._review_analysis_thread = None
        if self.review_panel is not None and (was_running or not silent):
            self.review_panel.set_analysis_state(
                False, "" if silent else message
            )

    def _review_analysis_summary(self, game: Optional[ReviewGame]) -> str:
        if game is None or not game.moves:
            return ""
        counts = {"!!": 0, "!": 0, "?": 0, "??": 0}
        analyzed = 0
        for move in game.moves:
            if move.eval_best_cp is not None:
                analyzed += 1
            annotation = getattr(move, "annotation", "") or ""
            if annotation in counts:
                counts[annotation] += 1
        if analyzed == 0:
            return "无可分析着法"
        return (
            f"完成 !!{counts['!!']} !{counts['!']} "
            f"?{counts['?']} ??{counts['??']}"
        )

    def _start_review_analysis(self, auto: bool = False) -> None:
        game = self._review_game
        if not self._review_mode or game is None:
            if not auto:
                self._review_message("请先载入一个复盘对局")
            return
        if not game.moves:
            if self.review_panel is not None:
                self.review_panel.set_analysis_state(False, "FEN 局面无主线走法")
            if not auto:
                self._review_message("当前 FEN 局面没有主线走法可预分析")
            return
        if self._review_analysis_running:
            if not auto:
                self._review_message("全流程分析正在进行…")
            return
        self._cancel_review_analysis(silent=True)
        self._review_analysis_job_id += 1
        job_id = self._review_analysis_job_id
        stop_event = threading.Event()
        self._review_analysis_stop = stop_event
        self._review_analysis_running = True
        for move in game.moves:
            move.annotation = move.imported_annotation
            move.eval_best_cp = None
            move.eval_played_cp = None
            move.eval_loss_cp = None
        panel = self._ensure_review_panel()
        panel.set_progress(0, len(game.moves))
        panel.refresh_move_list()
        panel.set_analysis_state(True, f"预分析 0/{len(game.moves)}")
        self._review_message("正在后台预分析全流程…")
        worker = threading.Thread(
            target=self._review_analysis_worker,
            args=(job_id, copy.deepcopy(game), stop_event),
            daemon=True,
        )
        self._review_analysis_thread = worker
        worker.start()

    def _review_analysis_worker(
        self,
        job_id: int,
        game: ReviewGame,
        stop_event: threading.Event,
    ) -> None:
        def on_progress(index: int, total: int, annotation: str, loss_cp) -> None:
            self._engine_events.put(
                (
                    "review_analysis_progress",
                    job_id,
                    index,
                    total,
                    game.moves[index - 1],
                )
            )

        try:
            analyze_game_for_annotations(
                game,
                on_progress=on_progress,
                stop_event=stop_event,
            )
            self._engine_events.put(
                ("review_analysis_done", job_id, bool(stop_event.is_set()))
            )
        except Exception as exc:
            self._engine_events.put(
                ("review_analysis_error", job_id, str(exc))
            )

    def _play_review_move(self, move: Optional[chess.Move]) -> bool:
        """Play one legal move from the selected review position as a variation."""
        if not self._review_mode or self._review_game is None:
            return False
        board = self.board_state.get_board_copy()
        if move is None or move not in board.legal_moves:
            self.canvas.clear_selection()
            self.canvas.clear_ai_recommendation()
            self.canvas.redraw()
            self._set_overlay_hint(
                "变体只能走合法着法；请重新选择棋子",
                config.COLOR_STATUS_WARNING,
            )
            self._review_message("变体只能走合法着法；请重新选择棋子")
            return False

        if self._review_variation_anchor is None:
            self._review_variation_anchor = self._review_current_ply
            self._review_variation = []
            self._review_variation_index = 0
        if self._review_variation_index < len(self._review_variation):
            del self._review_variation[self._review_variation_index:]
        try:
            record = record_from_board_move(board, move)
        except Exception as exc:
            self._review_message(f"无法记录变体走法：{exc}")
            return False
        self._review_variation.append(record)
        self._set_review_variation_index(len(self._review_variation))
        self._review_message(
            f"变体: {record.text} · 点击主线任意着法或「返回主线」"
        )
        return True

    def _play_review_variation_move(
        self,
        from_sq: Tuple[int, int],
        to_sq: Tuple[int, int],
    ) -> None:
        """Build and play a board-selected legal move in review mode."""
        if not self._review_mode or self._review_game is None:
            return
        board = self.board_state.get_board_copy()
        from_alg = BoardState.coords_to_algebraic(*from_sq)
        to_alg = BoardState.coords_to_algebraic(*to_sq)
        piece = board.piece_at(chess.square(from_sq[0], from_sq[1]))
        promotion = None
        if (
            piece is not None
            and piece.piece_type == chess.PAWN
            and to_sq[1] in (0, 7)
        ):
            promotion = "q"
        try:
            move = chess.Move.from_uci(f"{from_alg}{to_alg}{promotion or ''}")
        except Exception:
            move = None
        self._play_review_move(move)

    def _on_review_suggestion_click(self, uci: str) -> None:
        """Play the first move of a clicked engine suggestion line."""
        if not self._review_mode or self._review_game is None:
            return
        fen = self.board_state.get_fen()
        cache = getattr(self, "_analysis_lines_cache", None)
        if cache is None or cache[0] != fen:
            self._review_message("引擎建议正在更新，请稍候…")
            return
        try:
            move = chess.Move.from_uci(str(uci))
        except Exception:
            move = None
        allowed = {
            str(line.get("pv")[0])
            for line in cache[1]
            if line.get("pv")
        }
        if (
            move is None
            or str(uci) not in allowed
            or move not in self.board_state.get_board_copy().legal_moves
        ):
            self._review_message("该建议已过期，正在重新计算…")
            self._trigger_analysis()
            return
        self._play_review_move(move)

    def _render_review_suggestions(self) -> None:
        """Format the cached MultiPV lines into the three review panel rows."""
        panel = getattr(self, "review_panel", None)
        if panel is None or not self._review_mode:
            return
        fen = self.board_state.get_fen()
        cache = getattr(self, "_analysis_lines_cache", None)
        if cache is None or cache[0] != fen:
            panel.set_suggestions([], "正在计算引擎建议变式…")
            return
        board = self.board_state.get_board_copy()
        if board.is_game_over():
            panel.set_suggestions([], "对局已结束")
            return
        max_plies = max(1, int(getattr(config, "REVIEW_SUGGESTION_PLIES", 8)))
        suggestions = []
        for line in list(cache[1] or [])[:3]:
            pv = list(line.get("pv") or [])
            if not pv:
                continue
            san_line = analysis.format_pv_san_line(board, pv, max_plies)
            if not san_line:
                continue
            eval_text = analysis.format_score(
                line.get("white_cp"), line.get("white_mate"), 2
            )
            suggestions.append((f"白 {eval_text}  {san_line}", str(pv[0])))
        if suggestions:
            panel.set_suggestions(suggestions, "点击任一条走第一步")
        else:
            panel.set_suggestions([], "暂无可用建议")

    def _review_step(self, delta: int) -> None:
        if not self._review_mode or self._review_game is None:
            return
        if self._in_review_variation():
            self._set_review_variation_index(self._review_variation_index + delta)
        else:
            self._set_review_ply(self._review_current_ply + delta)

    def _on_key_home(self, event=None) -> None:
        if self._shortcut_blocked(event):
            return
        if not self._review_mode or self._review_game is None:
            return
        if self._in_review_variation():
            self._set_review_variation_index(0)
        else:
            self._set_review_ply(0)

    def _on_key_end(self, event=None) -> None:
        if self._shortcut_blocked(event):
            return
        if not self._review_mode or self._review_game is None:
            return
        if self._in_review_variation():
            self._set_review_variation_index(len(self._review_variation))
        else:
            self._set_review_ply(self._review_game.total_plies)

    def _exit_review_mode(self) -> None:
        self._cancel_review_analysis(silent=True)
        if not self._review_mode:
            if self.review_panel is not None:
                self.review_panel.hide()
            return
        live = self._review_live_state
        self._review_mode = False
        self._review_game = None
        self._review_current_ply = 0
        self._review_board_state = None
        self._review_live_state = None
        self._clear_review_variation()
        if live is not None:
            self.board_state = live
            self.canvas.board_state = live
        self.canvas.flipped = self._review_live_flip
        if self.review_panel is not None:
            self.review_panel.hide()
        self.status_bar.set_review_active(False)
        self.status_bar.set_sandbox_controls_visible(self.board_state.sandbox_mode)
        self.status_bar.update_mode(self.board_state.sandbox_mode, is_review=False)
        self.status_bar.set_review_summary(
            "复盘: 点击「复盘」查看最近对局，或导入 PGN / FEN"
        )
        self.status_bar.set_sandbox_turn(self.board_state.turn == chess.WHITE)
        self.status_bar.set_player_color(self.board_state.player_color == chess.BLACK)
        self.status_bar.update_turn(
            self.board_state.get_turn_name(), self.board_state.is_bottom_turn()
        )
        self._sync_sandbox_switches_to_canvas(redraw=False)
        self._analysis_cache = None
        self._analysis_pv_cache = None
        self._analysis_lines_cache = None
        self._active_score_request_id = None
        self._active_score_key = None
        self.engine_worker.cancel_move_scores()
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        self._trigger_analysis()
        self.status_bar.show_key_action("复盘", "已退出复盘，返回之前对局")
        try:
            self.focus_set()
        except tk.TclError:
            pass

    def _on_import_pgn_click(self) -> None:
        filename = filedialog.askopenfilename(
            parent=self,
            title="导入 PGN 对局",
            filetypes=[("PGN 棋谱", "*.pgn"), ("所有文件", "*.*")],
        )
        if not filename:
            return
        try:
            with open(filename, "r", encoding="utf-8-sig", errors="replace") as handle:
                raw = handle.read()
            title = os.path.splitext(os.path.basename(filename))[0]
            game = review_game_from_pgn(raw, title=title)
        except (OSError, ReviewError) as exc:
            messagebox.showerror("导入 PGN 失败", str(exc), parent=self)
            return
        self._enter_review_game(game, 0)
        self._start_review_analysis(auto=True)

    def _on_import_fen_click(self) -> None:
        initial = self.board_state.get_fen() if self._review_mode else ""
        fen = simpledialog.askstring(
            "导入 FEN 局面",
            "请输入 FEN（可包含走棋方、易位、吃过路兵等字段）：",
            initialvalue=initial,
            parent=self,
        )
        if fen is None:
            return
        try:
            game = review_game_from_fen(fen)
        except ReviewError as exc:
            messagebox.showerror("导入 FEN 失败", str(exc), parent=self)
            return
        self._enter_review_game(game, 0)
        self._review_message("已导入 FEN；可选中棋子查看引擎评分与战术标签")

    def _review_copy_fen(self) -> None:
        if not self._review_mode:
            self._review_message("请先载入棋局后再复制 FEN")
            return
        fen = self.board_state.get_fen()
        try:
            self.clipboard_clear()
            self.clipboard_append(fen)
            self.update_idletasks()
        except tk.TclError as exc:
            self._review_message(f"复制 FEN 失败：{exc}")
            return
        self._review_message("已复制当前 FEN 到剪贴板")

    def _review_export_pgn(self) -> None:
        game = self._review_game
        if game is None:
            self._review_message("请先载入棋局")
            return
        if game.source_kind == "sandbox" or any(
            move.is_edit for move in game.moves
        ):
            messagebox.showinfo(
                "无法导出 PGN",
                "沙盒记录包含自由移动、删除/放置或换边步骤，无法用标准 PGN 表示。"
                "可退出复盘到沙盒，用主界面的「导出棋谱」保存文本记录。",
                parent=self,
            )
            return
        filename = filedialog.asksaveasfilename(
            parent=self,
            title="导出复盘 PGN",
            defaultextension=".pgn",
            initialfile=f"chess_review_{datetime.now():%Y%m%d_%H%M%S}.pgn",
            filetypes=[("PGN 棋谱", "*.pgn"), ("所有文件", "*.*")],
        )
        if not filename:
            return
        try:
            text = review_game_to_pgn(game)
            with open(filename, "w", encoding="utf-8") as handle:
                handle.write(text)
        except Exception as exc:
            messagebox.showerror("导出 PGN 失败", str(exc), parent=self)
            return
        note = "（只导出主线，不含当前变体）" if self._in_review_variation() else ""
        self._review_message(f"PGN 已导出：{os.path.basename(filename)}{note}")

    def _on_key_undo(self, event=None) -> None:
        """Undo last move / previous state."""
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._review_step(-1)
            return
        if self.board_state.undo():
            self.canvas.clear_selection()
            self.canvas.clear_ai_recommendation()
            self.canvas.redraw()
            self.status_bar.update_turn(self.board_state.get_turn_name(), self.board_state.is_bottom_turn())
            self.status_bar.show_key_action("←", "已撤销上一步操作")
            self._trigger_analysis()
            self._archive_last_game()
        else:
            self.status_bar.show_key_action("←", "无更多历史操作可撤销")

    def _on_key_ai_move(self, event=None) -> None:
        """Execute the AI best move for the current side (white or black)."""
        if self._shortcut_blocked(event):
            return
        if self._review_mode:
            self._review_step(1)
            return

        from_sq = self.engine_worker.latest_from_sq
        to_sq = self.engine_worker.latest_to_sq

        if not from_sq or not to_sq:
            self.status_bar.show_key_action("→", "AI 仍在分析中，请稍候...")
            return
        # With the longer unlimited-strength budget an analysis can take up to
        # one second; never replay a move that belongs to an older position.
        if self.engine_worker.latest_analysis_fen != self.board_state.get_fen():
            self.status_bar.show_key_action(
                "→", "AI 仍在分析当前局面，请稍候..."
            )
            return

        self.status_bar.show_key_action("→", f"AI 正在执行底层走子: {from_sq} -> {to_sq}")

        hwnd = self.winfo_id()
        # Find root hwnd if needed
        try:
            parent_hwnd = ctypes.windll.user32.GetParent(hwnd)
            target_hwnd = parent_hwnd if parent_hwnd != 0 else hwnd
        except Exception:
            target_hwnd = hwnd

        self.mouse_controller.execute_move(
            hwnd=target_hwnd,
            from_sq=from_sq,
            to_sq=to_sq,
            on_complete_callback=self._on_ai_move_completed
        )

    def _on_ai_move_completed(self, from_sq: str, to_sq: str) -> None:
        """Callback (worker thread) when mouse automation finishes the move."""
        self._engine_events.put(("ai_move_done", from_sq, to_sq))

    def _apply_ai_move_to_state(self, from_coords, to_coords, from_sq, to_sq) -> None:
        next_turn = self._next_turn_after_move(from_coords)
        if not self.board_state.move_piece(
            from_coords, to_coords, auto_switch_turn=True, next_turn=next_turn
        ):
            self.canvas.redraw()
            self.status_bar.show_key_action("→", "AI 落子同步失败，请检查局面")
            return
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        turn_name = self.board_state.get_turn_name()
        self.status_bar.update_turn(turn_name, self.board_state.is_bottom_turn())
        self.status_bar.show_key_action("→", f"AI 已落子: {from_sq} -> {to_sq}")
        self._trigger_analysis()
        self._archive_last_game()

    # ------------------------------------------------------------------
    # Board & Engine Coordination
    # ------------------------------------------------------------------

    def _next_turn_after_move(self, from_sq) -> Optional[chess.Color]:
        """Normal play: the turn follows the color of the piece that moved."""
        if self.board_state.sandbox_mode:
            return None
        piece = self.board_state.get_piece(*from_sq)
        if not piece:
            return None
        return chess.BLACK if piece.isupper() else chess.WHITE

    def _on_user_move(self, from_sq: Tuple[int, int], to_sq: Tuple[int, int]) -> None:
        """Triggered when player drags and drops any piece on the board."""
        if self._review_mode:
            self._play_review_variation_move(from_sq, to_sq)
            return
        from_alg = BoardState.coords_to_algebraic(*from_sq)
        to_alg = BoardState.coords_to_algebraic(*to_sq)

        piece = self.board_state.get_piece(*from_sq)
        next_turn = self._next_turn_after_move(from_sq)
        moved = self.board_state.move_piece(
            from_sq, to_sq, auto_switch_turn=True, next_turn=next_turn
        )
        if not moved:
            # Friendly captures are forbidden (sandbox deletes with right-click).
            self.canvas.selected_square = None
            self.canvas.clear_move_scores(redraw=False)
            self.canvas.redraw()
            target = self.board_state.get_piece(*to_sq)
            if piece and target and piece.isupper() == target.isupper():
                message = "不能吃自己的棋子"
                if self.board_state.sandbox_mode:
                    message += "；删除请用右键"
            else:
                message = "该步无法执行"
            self.status_bar.show_key_action("移动", message)
            self._set_overlay_hint(message, config.COLOR_STATUS_WARNING)
            return
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        turn_name = self.board_state.get_turn_name()
        self.status_bar.update_turn(turn_name, self.board_state.is_bottom_turn())
        self.status_bar.show_key_action("移动", f"{from_alg} -> {to_alg}")
        self._trigger_analysis()
        if not self.board_state.sandbox_mode:
            self._archive_last_game()

    def _trigger_analysis(self) -> None:
        """Send current FEN to Stockfish background worker."""
        self._cancel_deep_analysis(silent=True)
        fen = self.board_state.get_fen()
        self._analysis_pv_cache = None
        self._analysis_lines_cache = None
        review_mode = bool(self.__dict__.get("_review_mode", False))
        canvas = getattr(self, "canvas", None)
        if canvas is not None:
            canvas.set_pv_preview(None, [], redraw=False)
        if review_mode:
            self._render_review_suggestions()
        self._tablebase_result = None
        self._tablebase_fen = None
        try:
            tb_result = (
                self.tablebase.probe(fen)
                if self.tablebase.is_loaded
                else None
            )
        except Exception as exc:
            print(f"[Tablebase] probe error: {exc}")
            tb_result = None
        if tb_result is not None:
            self._tablebase_result = tb_result
            self._tablebase_fen = fen
            self._analysis_cache = (fen, None, tb_result.text, None, None)
            self._render_analysis_ui()
            self.status_bar.show_key_action("残局库", tb_result.detail)
        else:
            cache = self.__dict__.get("_analysis_cache")
            if cache is not None and str(cache[2]).startswith("TB "):
                self._analysis_cache = (fen, None, "分析中", None, None)
                self._render_analysis_ui()
                self.canvas.clear_ai_recommendation()
        # Keep the sandbox White/Black-to-move radio in sync with the actual
        # turn after T, R, undo, sandbox moves, etc.
        self.status_bar.set_sandbox_turn(self.board_state.turn == chess.WHITE)
        is_bottom = self.board_state.is_bottom_turn()
        self.engine_worker.request_analysis(
            fen, is_bottom, multipv=3 if review_mode else 1
        )

    # ------------------------------------------------------------------
    # Overlay layer orchestration
    # ------------------------------------------------------------------

    def _set_overlay_hint(self, text: str, color: Optional[str] = None) -> None:
        self.status_bar.update_overlay_hint(text, color)

    # ------------------------------------------------------------------
    # Sandbox-only per-color switches
    # ------------------------------------------------------------------

    def _sandbox_switches(self) -> dict:
        return self.status_bar.get_sandbox_switches()

    def _sandbox_layers_map(self) -> dict:
        switches = self._sandbox_switches()
        return {
            chess.WHITE: switches["layers_white"],
            chess.BLACK: switches["layers_black"],
        }

    def _sync_sandbox_switches_to_canvas(self, redraw: bool = False) -> None:
        self.canvas.set_sandbox_layers(self._sandbox_layers_map(), redraw=redraw)

    def _hint_visible_for_current_state(self) -> bool:
        if self._review_mode:
            return True
        if self.board_state.sandbox_mode:
            switches = self._sandbox_switches()
            if self.board_state.turn == chess.WHITE:
                return switches["hint_white"]
            return switches["hint_black"]
        return self.board_state.is_bottom_turn()

    def _layers_enabled_for_current_state(self) -> bool:
        if self._review_mode:
            return True
        if self.board_state.sandbox_mode:
            switches = self._sandbox_switches()
            if self.board_state.turn == chess.WHITE:
                return switches["layers_white"]
            return switches["layers_black"]
        return True

    def _render_analysis_ui(self) -> None:
        """Refresh the AI hint/status from the cached analysis of this FEN."""
        cache = self._analysis_cache
        if cache is None:
            return
        fen, best_move, eval_str, from_sq, to_sq = cache
        if fen != self.board_state.get_fen():
            return

        hint_visible = self._hint_visible_for_current_state()
        pv_cache = self.__dict__.get("_analysis_pv_cache")
        pv_moves: tuple = ()
        if pv_cache is not None and pv_cache[0] == fen:
            pv_moves = tuple(pv_cache[1] or ())
        # Shift continuation arrows belong to live/sandbox play; review mode
        # uses the three engine-suggestion lines instead.
        review_mode = bool(self.__dict__.get("_review_mode", False))
        show_pv = bool(hint_visible and not review_mode)
        self.canvas.set_pv_preview(
            fen if show_pv else None,
            list(pv_moves) if show_pv else [],
            redraw=False,
        )
        self.status_bar.update_ai_analysis(
            best_move,
            eval_str,
            self.board_state.is_bottom_turn(),
            sandbox=self.board_state.sandbox_mode,
            hint_enabled=hint_visible,
        )
        if hint_visible and best_move and from_sq and to_sq:
            self.canvas.set_ai_recommendation(from_sq, to_sq)
        else:
            self.canvas.clear_ai_recommendation()
        if review_mode:
            self._render_review_suggestions()

    def _on_sandbox_switch_change(self) -> None:
        """One of the four sandbox checkboxes changed."""
        if not self.board_state.sandbox_mode:
            return
        self._sync_sandbox_switches_to_canvas(redraw=True)
        self._render_analysis_ui()
        # Refresh the selected piece's gain request (or the off-layer hint).
        self._on_selection_change(self.canvas.selected_square)

    def _on_sandbox_board_edited(
        self, square, action: str = "delete", piece: Optional[str] = None
    ) -> None:
        """React to a sandbox right-click/wheel edit."""
        try:
            sq_name = BoardState.coords_to_algebraic(*square)
            if action == "add":
                color_name = "白" if piece and piece.isupper() else "黑"
                piece_name = PIECE_NAMES_ZH.get((piece or "").upper(), "兵")
                self.status_bar.show_key_action(
                    "右键", f"已添加{color_name}{piece_name} {sq_name}"
                )
            elif action == "cycle":
                records = self.board_state.get_sandbox_history()
                label = (
                    records[-1].san
                    if records and records[-1].is_edit and records[-1].san
                    else f"切换 {sq_name}"
                )
                self.status_bar.show_key_action("滚轮", label)
            else:
                self.status_bar.show_key_action("删除", f"已移除 {sq_name}")
        except Exception:
            pass
        self.canvas.clear_ai_recommendation()
        self._trigger_analysis()
        if self.canvas.selected_square is not None:
            # A different selected piece may still have stale gain scores.
            self._on_selection_change(self.canvas.selected_square)

    def _on_sandbox_turn_change(self, is_white: bool) -> None:
        """Sandbox radio: explicitly choose which side is to move."""
        if not self.board_state.sandbox_mode:
            return
        desired = chess.WHITE if is_white else chess.BLACK
        if self.board_state.turn == desired:
            return

        self.board_state.set_turn(desired)
        self.canvas.clear_selection()
        self.canvas.clear_ai_recommendation()
        self.canvas.redraw()
        self.status_bar.update_turn(
            self.board_state.get_turn_name(), self.board_state.is_bottom_turn()
        )
        # Re-run analysis so the recommendation arrow and the risk/gain layers
        # are recalculated for the newly selected side to move.
        self._trigger_analysis()

    def _open_settings(self) -> None:
        """Show the floating engine/strength settings overlay."""
        if self.settings_panel is None:
            self.settings_panel = SettingsPanel(
                self,
                current=self.engine_settings,
                on_apply=self._apply_engine_settings_from_panel,
                on_close=self._on_settings_closed,
            )
        try:
            self.settings_panel.set_elo_bounds(
                *self.engine_worker.get_elo_bounds()
            )
        except Exception:
            pass
        self.settings_panel.show(self.engine_settings)
        self.status_bar.show_key_action("设置", "引擎与棋力设置已打开")

    def _on_settings_closed(self) -> None:
        try:
            self.focus_set()
        except tk.TclError:
            pass

    def _apply_engine_settings_from_panel(self, settings):
        """Validate, persist and apply settings from the settings panel.

        Returns ``(ok, message)``.  Main-analysis settings immediately refresh
        the current position; deep/review budgets take effect on their next
        run because those jobs launch their own Stockfish processes.
        """
        old = dict(self.engine_settings)
        try:
            normalized = save_engine_settings(
                settings, self.engine_settings_path
            )
        except Exception as exc:
            return False, f"保存设置失败：{exc}"
        normalized = apply_engine_settings(normalized)
        self.engine_settings = normalized

        ai_changed = any(
            old.get(key) != normalized[key]
            for key in ("ai_unlimited", "ai_elo")
        )
        resources_changed = (
            old.get("engine_threads") != normalized["engine_threads"]
            or old.get("engine_hash_mb") != normalized["engine_hash_mb"]
        )
        main_changed = any(
            old.get(key) != normalized[key] for key in MAIN_KEYS
        )
        deep_changed = any(
            old.get(key) != normalized[key] for key in DEEP_KEYS
        )
        review_changed = any(
            old.get(key) != normalized[key] for key in REVIEW_KEYS
        )

        if ai_changed:
            self.engine_worker.set_strength(
                normalized["ai_unlimited"], normalized["ai_elo"]
            )
        if resources_changed:
            self.engine_worker.set_resources(
                normalized["engine_threads"], normalized["engine_hash_mb"]
            )
        self.status_bar.set_ai_strength_state(
            normalized["ai_unlimited"], normalized["ai_elo"]
        )

        if main_changed:
            # The cached result belongs to the old strength/budget settings.
            self._analysis_cache = None
            self.canvas.clear_ai_recommendation()
            self._trigger_analysis()
            # Re-score the selected piece (if any) under the new budget.
            self._on_selection_change(self.canvas.selected_square)
            message = "已应用并保存，当前局面已按新设置重新分析"
        elif deep_changed or review_changed:
            if deep_changed and getattr(
                self, "_deep_analysis_running", False
            ):
                self._cancel_deep_analysis(silent=True)
            parts = []
            if deep_changed:
                parts.append("深度分析")
            if review_changed:
                parts.append("复盘预分析")
            message = (
                f"已应用并保存；{'、'.join(parts)}将在下次运行时使用新设置"
            )
        else:
            message = "已应用并保存"
        self.status_bar.show_key_action("设置", message)
        return True, message

    def _on_selection_change(self, square: Optional[Tuple[int, int]]) -> None:
        """React to a piece being selected/deselected on the board."""
        # Invalidate any in-flight score request and discard cached scores.
        self._active_score_request_id = None
        self._active_score_key = None
        self.engine_worker.cancel_move_scores()
        self.canvas.clear_move_scores(redraw=False)

        if self.board_state.sandbox_mode and not self._layers_enabled_for_current_state():
            self._set_overlay_hint(
                "沙盒: 该方风险/收益已关闭", config.COLOR_STATUS_MUTED
            )
            return

        if not self.engine_worker.is_running:
            self._set_overlay_hint(
                "引擎未就绪 · 仅显示风险层", config.COLOR_STATUS_WARNING
            )
            return

        if square is None:
            self._set_overlay_hint(DEFAULT_RISK_HINT)
            return

        board = self.board_state.get_board_copy()
        piece = board.piece_at(chess.square(square[0], square[1]))
        if piece is None:
            self._set_overlay_hint(DEFAULT_RISK_HINT)
            return

        if piece.color != board.turn:
            self._set_overlay_hint(
                "风险: 该棋子不是当前走棋方", config.COLOR_STATUS_MUTED
            )
            return

        if not board.is_valid():
            self._set_overlay_hint(
                "局面不合法 · 未计算落点收益", config.COLOR_STATUS_WARNING
            )
            return

        moves = analysis.get_legal_moves_from(board, square)
        if not moves:
            self._set_overlay_hint(
                "风险: 该棋子没有合法落点", config.COLOR_STATUS_MUTED
            )
            return

        from_alg = BoardState.coords_to_algebraic(*square)
        fen = self.board_state.get_fen()

        self._score_request_id += 1
        request_id = self._score_request_id
        self._active_score_request_id = request_id
        self._active_score_key = (fen, from_alg)

        self._set_overlay_hint(
            f"收益: 正在分析 {from_alg} 的落点…", config.COLOR_STATUS_ACCENT
        )
        self.engine_worker.request_move_scores(
            fen, from_alg, [move.uci() for move in moves], request_id
        )

    def _on_move_hover(self, square: Optional[Tuple[int, int]]) -> None:
        """Show tactical details for the hovered legal destination."""
        if self.board_state.sandbox_mode and not self._layers_enabled_for_current_state():
            return
        self._update_gain_hint(square)

    def _update_gain_hint(
        self, hover_square: Optional[Tuple[int, int]] = None
    ) -> bool:
        selected = self.canvas.selected_square
        if selected is None:
            return False
        from_alg = BoardState.coords_to_algebraic(*selected)
        key = (self.board_state.get_fen(), from_alg)
        if self.canvas.move_scores_key != key or not self.canvas.move_scores:
            return False
        scores = self.canvas.move_scores
        candidate = None
        if hover_square is not None:
            try:
                candidate = scores.get(chess.square(hover_square[0], hover_square[1]))
            except Exception:
                candidate = None
        if candidate is not None:
            self._set_overlay_hint(
                analysis.format_move_hint(candidate, prefix="落点"),
                config.COLOR_STATUS_ACCENT,
            )
        else:
            best = max(scores.values(), key=lambda item: item.sort_key)
            self._set_overlay_hint(
                analysis.format_move_hint(best, prefix="最佳"),
                config.COLOR_STATUS_SUCCESS,
            )
        return True

    def _apply_move_scores(
        self,
        request_id: int,
        fen: str,
        from_square: str,
        scores: dict,
        error: Optional[str],
    ) -> None:
        """Apply a completed score result if it still matches the selection."""
        if request_id != self._active_score_request_id:
            return
        if (fen, from_square) != self._active_score_key:
            return

        selected = self.canvas.selected_square
        if selected is None:
            return
        if BoardState.coords_to_algebraic(*selected) != from_square:
            return
        if self.board_state.get_fen() != fen:
            return

        if error or not scores:
            self.canvas.set_move_scores(fen, from_square, {})
            self._set_overlay_hint(
                "收益: 落点评分暂不可用", config.COLOR_STATUS_WARNING
            )
            return

        self.canvas.set_move_scores(fen, from_square, scores)
        if not self._update_gain_hint(self.canvas.hover_square):
            self._set_overlay_hint(
                DEFAULT_GAIN_HINT, config.COLOR_STATUS_SUCCESS
            )

    # ------------------------------------------------------------------
    # Engine event bridge
    # ------------------------------------------------------------------

    def _on_engine_result(
        self,
        best_move: Optional[str],
        eval_str: str,
        from_sq: Optional[str],
        to_sq: Optional[str],
    ) -> None:
        """Called on the worker thread: enqueue for the Tk main thread."""
        pv = list(getattr(self.engine_worker, "latest_pv", []) or [])
        lines = [
            dict(line)
            for line in (
                getattr(self.engine_worker, "latest_analysis_lines", []) or []
            )
        ]
        self._engine_events.put(
            (
                "analysis",
                best_move,
                eval_str,
                from_sq,
                to_sq,
                self.engine_worker.latest_analysis_fen,
                pv,
                lines,
            )
        )

    def _on_move_score_result(
        self,
        request_id: int,
        fen: str,
        from_square: str,
        scores: dict,
        error: Optional[str],
    ) -> None:
        """Called on the worker thread: enqueue for the Tk main thread."""
        self._engine_events.put(
            ("move_scores", request_id, fen, from_square, scores, error)
        )

    def _poll_engine_events(self) -> None:
        """Drain worker events on the Tk main thread (thread-safe UI updates)."""
        try:
            while True:
                try:
                    event = self._engine_events.get_nowait()
                except queue.Empty:
                    break

                kind = event[0]
                if kind == "analysis":
                    if len(event) >= 8:
                        (
                            _,
                            best_move,
                            eval_str,
                            from_sq,
                            to_sq,
                            fen,
                            pv,
                            lines,
                        ) = event[:8]
                    else:
                        (
                            _,
                            best_move,
                            eval_str,
                            from_sq,
                            to_sq,
                            fen,
                        ) = event[:6]
                        pv = []
                        lines = []
                    # Ignore results for a position we have already left.
                    if fen is not None and fen != self.board_state.get_fen():
                        continue
                    # A manual deep search owns the displayed evaluation for
                    # this position; do not let a shallow result replace it.
                    if (
                        getattr(self, "_deep_analysis_running", False)
                        or getattr(self, "_deep_analysis_result_fen", None)
                        == self.board_state.get_fen()
                    ):
                        continue
                    display_eval = eval_str
                    tb_result = getattr(self, "_tablebase_result", None)
                    if (
                        getattr(self, "_tablebase_fen", None)
                        == self.board_state.get_fen()
                        and tb_result is not None
                    ):
                        display_eval = tb_result.text
                    self._analysis_pv_cache = (
                        (fen, tuple(pv)) if pv else None
                    )
                    self._analysis_lines_cache = (
                        (fen, tuple(lines)) if lines else None
                    )
                    self._update_ui_with_analysis(
                        best_move, display_eval, from_sq, to_sq
                    )
                elif kind == "move_scores":
                    _, request_id, fen, from_square, scores, error = event
                    self._apply_move_scores(
                        request_id, fen, from_square, scores, error
                    )
                elif kind == "ai_move_done":
                    _, from_sq, to_sq = event
                    if self._review_mode:
                        continue
                    from_coords = BoardState.algebraic_to_coords(from_sq)
                    to_coords = BoardState.algebraic_to_coords(to_sq)
                    if from_coords and to_coords:
                        self._apply_ai_move_to_state(
                            from_coords, to_coords, from_sq, to_sq
                        )
                elif kind == "deep_progress":
                    _, job_id, result = event
                    if (
                        job_id != getattr(self, "_deep_analysis_job", None)
                        or not getattr(self, "_deep_analysis_running", False)
                        or result.get("fen") != self.board_state.get_fen()
                    ):
                        continue
                    self._apply_deep_result(result, final=False)
                elif kind == "deep_done":
                    _, job_id, result = event
                    if job_id != getattr(self, "_deep_analysis_job", None):
                        continue
                    self._deep_analysis_running = False
                    self._deep_analysis_job = None
                    status_bar = getattr(self, "status_bar", None)
                    if status_bar is not None and hasattr(
                        status_bar, "set_deep_analysis_running"
                    ):
                        status_bar.set_deep_analysis_running(False)
                    if result.get("fen") != self.board_state.get_fen():
                        continue
                    self._deep_analysis_result_fen = result.get("fen")
                    self._apply_deep_result(result, final=True)
                elif kind == "deep_error":
                    _, job_id, message = event
                    if job_id != getattr(self, "_deep_analysis_job", None):
                        continue
                    self._deep_analysis_running = False
                    self._deep_analysis_job = None
                    self._deep_analysis_result_fen = None
                    status_bar = getattr(self, "status_bar", None)
                    if status_bar is not None:
                        if hasattr(status_bar, "set_deep_analysis_running"):
                            status_bar.set_deep_analysis_running(False)
                        status_bar.show_key_action(
                            "深度", f"深度分析失败：{message}"
                        )
                elif kind == "deep_cancelled":
                    _, job_id = event
                    if job_id != getattr(self, "_deep_analysis_job", None):
                        continue
                    self._deep_analysis_running = False
                    self._deep_analysis_job = None
                    status_bar = getattr(self, "status_bar", None)
                    if status_bar is not None and hasattr(
                        status_bar, "set_deep_analysis_running"
                    ):
                        status_bar.set_deep_analysis_running(False)
                elif kind == "review_analysis_progress":
                    _, job_id, index, total, result = event
                    if (
                        job_id != self._review_analysis_job_id
                        or not self._review_mode
                        or self._review_game is None
                    ):
                        continue
                    if result.imported_annotation:
                        result.annotation = result.imported_annotation
                    self._review_game.moves[index - 1] = result
                    if self.review_panel is not None:
                        self.review_panel.set_progress(index, total)
                        self.review_panel.update_move_annotation(index)
                        self.review_panel.set_analysis_state(
                            True, f"预分析 {index}/{total}"
                        )
                elif kind == "review_analysis_done":
                    _, job_id, stopped = event
                    if (
                        job_id != self._review_analysis_job_id
                        or not self._review_mode
                    ):
                        continue
                    self._review_analysis_running = False
                    self._review_analysis_stop = None
                    self._review_analysis_thread = None
                    if self.review_panel is not None:
                        if stopped:
                            self.review_panel.set_analysis_state(
                                False, "预分析已停止"
                            )
                        else:
                            summary = self._review_analysis_summary(self._review_game)
                            self.review_panel.set_analysis_state(False, summary)
                            self._review_message(f"预分析{summary}")
                elif kind == "review_analysis_error":
                    _, job_id, error = event
                    if (
                        job_id != self._review_analysis_job_id
                        or not self._review_mode
                    ):
                        continue
                    self._review_analysis_running = False
                    self._review_analysis_stop = None
                    self._review_analysis_thread = None
                    if self.review_panel is not None:
                        self.review_panel.set_analysis_state(
                            False, "预分析失败（可重试）"
                        )
                    self._review_message(f"预分析失败：{error}")
        except Exception as exc:
            print(f"[App] Engine event handling error: {exc}")

        try:
            self.after(40, self._poll_engine_events)
        except tk.TclError:
            pass

    def _update_ui_with_analysis(
        self,
        best_move: Optional[str],
        eval_str: str,
        from_sq: Optional[str],
        to_sq: Optional[str],
    ) -> None:
        self._analysis_cache = (
            self.board_state.get_fen(),
            best_move,
            eval_str,
            from_sq,
            to_sq,
        )
        self._render_analysis_ui()
        self._notify_llm_analysis_updated()
