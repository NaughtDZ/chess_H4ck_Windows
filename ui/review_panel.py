"""Right-side game review panel: source buttons, move list and navigation."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import chess

import config
from core.game_record import MoveRecord, record_move_numbers, format_record_window
from core.review import ReviewGame


BG = "#101a2a"
FG = config.COLOR_STATUS_TEXT
MUTED = "#acbdd1"
ACCENT = "#5eead4"
WARNING = config.COLOR_STATUS_WARNING
EDIT_BG = "#111827"
BORDER = "#334963"


class ReviewPanel(tk.Toplevel):
    """A companion window showing the loaded game's move list and controls."""

    PANEL_WIDTH = 416

    def __init__(
        self,
        parent,
        on_recent: Callable,
        on_import_pgn: Callable,
        on_import_fen: Callable,
        on_jump: Callable[[int], None],
        on_nav: Callable[[str], None],
        on_variation_jump: Callable[[int], None],
        on_return_mainline: Callable,
        on_analyze_all: Callable,
        on_cancel_analysis: Callable,
        on_flip: Callable,
        on_exit: Callable,
        on_copy_fen: Callable,
        on_export_pgn: Callable,
        on_suggestion_click: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(parent)
        self.parent = parent
        self.title("Chess Assistant — 复盘模式")
        self.configure(bg=BG)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        if hasattr(parent, "iconbitmap"):
            try:
                icon = config.LOGO_ICO_PATH
                if icon:
                    self.iconbitmap(icon)
            except Exception:
                pass
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", self._on_close)

        self.on_recent = on_recent
        self.on_import_pgn = on_import_pgn
        self.on_import_fen = on_import_fen
        self.on_jump = on_jump
        self.on_nav = on_nav
        self.on_variation_jump = on_variation_jump
        self.on_return_mainline = on_return_mainline
        self.on_analyze_all = on_analyze_all
        self.on_cancel_analysis = on_cancel_analysis
        self.on_flip = on_flip
        self.on_exit = on_exit
        self.on_copy_fen = on_copy_fen
        self.on_export_pgn = on_export_pgn
        self.on_suggestion_click = on_suggestion_click

        self._visible = False
        self._panel_height = 700
        self._game: Optional[ReviewGame] = None
        self._game_token: Optional[int] = None
        self._ply = 0
        self._variation_active = False
        self._variation_records: list[MoveRecord] = []
        self._variation_index = 0
        self._variation_anchor = 0
        self._variation_signature = None
        self._analysis_running = False
        self._mainline_move_numbers = {}
        self._suggestion_moves: list[str] = []

        self.var_source = tk.StringVar(value="尚未载入棋局")
        self.var_step = tk.StringVar(value="第 0 / 0 步")
        self.var_status = tk.StringVar(value="")
        self.var_jump = tk.StringVar(value="0")
        self.var_variation_title = tk.StringVar(value="")
        self.var_analysis = tk.StringVar(value="")
        self.var_suggestions_status = tk.StringVar(value="")

        self._build_ui()
        self.withdraw()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _make_button(self, parent, text: str, command) -> tk.Button:
        primary = text in {"分析当前局面", "全流程分析", "发送", "下一步 ▶"}
        return tk.Button(
            parent, text=text, command=command, font=("Microsoft YaHei UI", 8),
            bg="#126966" if primary else "#28394f", fg="#f1f5f9",
            activebackground="#0f857d" if primary else "#385572",
            activeforeground="white", disabledforeground="#92a3b8",
            relief="flat", bd=0, highlightthickness=0,
            padx=6, pady=3, cursor="hand2", takefocus=0,
        )

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            header,
            text="棋局复盘",
            font=("Segoe UI", 12, "bold"),
            fg=FG,
            bg=BG,
        ).pack(side=tk.LEFT)
        self._make_button(header, "退出复盘", self.on_exit).pack(side=tk.RIGHT)

        tk.Label(
            self,
            textvariable=self.var_source,
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
            anchor="w",
            justify="left",
            wraplength=self.PANEL_WIDTH - 28,
        ).pack(fill=tk.X, padx=12, pady=(0, 6))

        source_row = tk.Frame(self, bg=BG)
        source_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        self._make_button(source_row, "复盘最近", self.on_recent).pack(
            side=tk.LEFT, padx=(0, 5)
        )
        self._make_button(source_row, "导入 PGN", self.on_import_pgn).pack(
            side=tk.LEFT, padx=(0, 5)
        )
        self._make_button(source_row, "导入 FEN", self.on_import_fen).pack(
            side=tk.LEFT
        )

        jump_row = tk.Frame(self, bg=BG)
        jump_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        tk.Label(
            jump_row,
            text="跳到第",
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(side=tk.LEFT)
        self.entry_jump = tk.Entry(
            jump_row,
            textvariable=self.var_jump,
            width=6,
            font=("Segoe UI", 9),
            bg=EDIT_BG,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            justify="center",
        )
        self.entry_jump.pack(side=tk.LEFT, padx=5, ipady=2)
        self.entry_jump.bind("<Return>", self._on_jump_entry)
        tk.Label(
            jump_row,
            text="步",
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(side=tk.LEFT)
        self._make_button(jump_row, "跳转", self._on_jump_entry).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        tk.Label(
            jump_row,
            textvariable=self.var_step,
            font=("Segoe UI", 9, "bold"),
            fg=ACCENT,
            bg=BG,
        ).pack(side=tk.RIGHT)

        analysis_row = tk.Frame(self, bg=BG)
        analysis_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        self.btn_analyze_all = self._make_button(
            analysis_row, "全流程分析", self.on_analyze_all
        )
        self.btn_analyze_all.configure(state="disabled")
        self.btn_analyze_all.pack(side=tk.LEFT)
        self.btn_cancel_analysis = self._make_button(
            analysis_row, "停止分析", self.on_cancel_analysis
        )
        self.btn_cancel_analysis.configure(state="disabled")
        self.btn_cancel_analysis.pack(side=tk.LEFT, padx=(5, 0))
        tk.Label(
            analysis_row,
            textvariable=self.var_analysis,
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))

        track = tk.Frame(self, height=4, bg="#263852")
        track.pack(fill=tk.X, padx=12, pady=(0, 8))
        self.progress = tk.Frame(track, bg=ACCENT)
        self.progress.place(x=0, y=0, relwidth=0, relheight=1)

        # Three clickable engine suggestion lines for the current position.
        suggestion_frame = tk.Frame(self, bg=BG)
        suggestion_frame.pack(fill=tk.X, padx=12, pady=(0, 7))
        suggestion_header = tk.Frame(suggestion_frame, bg=BG)
        suggestion_header.pack(fill=tk.X, pady=(0, 2))
        tk.Label(
            suggestion_header,
            text="引擎建议变式 · 点击走第一步",
            font=("Microsoft YaHei UI", 8, "bold"),
            fg=ACCENT,
            bg=BG,
        ).pack(side=tk.LEFT)
        tk.Label(
            suggestion_header,
            textvariable=self.var_suggestions_status,
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(side=tk.RIGHT)
        self.suggestion_buttons = []
        for index in range(3):
            button = tk.Button(
                suggestion_frame,
                text="—",
                state="disabled",
                command=lambda i=index: self._on_suggestion_click(i),
                anchor="w",
                justify="left",
                wraplength=self.PANEL_WIDTH - 36,
                font=("Microsoft YaHei UI", 8),
                fg=FG,
                bg=EDIT_BG,
                activebackground="#173247",
                activeforeground="#ffffff",
                disabledforeground="#6b7f98",
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=5,
                pady=2,
                cursor="hand2",
                takefocus=0,
            )
            button.pack(fill=tk.X, pady=1)
            self.suggestion_buttons.append(button)
        self.var_suggestions_status.set("等待引擎计算…")

        list_frame = tk.Frame(self, bg=BG)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))
        self.list_frame = list_frame
        scroll = tk.Scrollbar(list_frame, orient=tk.VERTICAL)
        self.move_list = tk.Listbox(
            list_frame, height=2,
            bg=EDIT_BG,
            fg=FG,
            selectbackground="#136963",
            selectforeground="#ffffff",
            font=("Consolas", 10),
            activestyle="none",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            yscrollcommand=scroll.set,
            exportselection=False,
        )
        scroll.config(command=self.move_list.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.move_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.move_list.bind("<ButtonRelease-1>", self._on_list_click)
        self.move_list.bind("<Return>", self._on_list_click)

        # Variation branch (shown only while studying a deviation from mainline).
        self.variation_frame = tk.Frame(self, bg=BG)
        var_header = tk.Frame(self.variation_frame, bg=BG)
        var_header.pack(fill=tk.X, pady=(0, 2))
        tk.Label(
            var_header,
            textvariable=self.var_variation_title,
            font=("Microsoft YaHei UI", 9, "bold"),
            fg="#f87171",
            bg=BG,
            anchor="w",
        ).pack(side=tk.LEFT)
        self.btn_return_mainline = tk.Button(
            var_header,
            text="返回主线",
            command=self.on_return_mainline,
            font=("Microsoft YaHei UI", 8),
            fg="#fecaca",
            bg="#7f1d1d",
            activebackground="#991b1b",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=7,
            pady=1,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_return_mainline.pack(side=tk.RIGHT)
        var_list_frame = tk.Frame(self.variation_frame, bg=BG)
        var_list_frame.pack(fill=tk.BOTH, expand=True)
        var_scroll = tk.Scrollbar(var_list_frame, orient=tk.VERTICAL)
        self.variation_list = tk.Listbox(
            var_list_frame,
            height=3,
            bg="#1c1115",
            fg="#fecaca",
            selectbackground="#b91c1c",
            selectforeground="#ffffff",
            font=("Consolas", 10),
            activestyle="none",
            relief="flat",
            highlightthickness=1,
            highlightbackground="#7f1d1d",
            highlightcolor="#f87171",
            yscrollcommand=var_scroll.set,
            exportselection=False,
        )
        var_scroll.config(command=self.variation_list.yview)
        var_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.variation_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.variation_list.bind("<ButtonRelease-1>", self._on_variation_click)

        nav = tk.Frame(self, bg=BG)
        nav.pack(fill=tk.X, padx=12, pady=(0, 5))
        self.btn_start = self._make_button(nav, "⏮ 开头", lambda: self.on_nav("start"))
        self.btn_start.pack(side=tk.LEFT)
        self.btn_prev = self._make_button(nav, "◀ 上一步", lambda: self.on_nav("prev"))
        self.btn_prev.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_next = self._make_button(nav, "下一步 ▶", lambda: self.on_nav("next"))
        self.btn_next.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_end = self._make_button(nav, "末尾 ⏭", lambda: self.on_nav("end"))
        self.btn_end.pack(side=tk.LEFT, padx=(4, 0))
        for button in (self.btn_start, self.btn_prev, self.btn_next, self.btn_end):
            button.pack_configure(fill=tk.X, expand=True)

        tools = tk.Frame(self, bg=BG)
        tools.pack(fill=tk.X, padx=12, pady=(0, 4))
        self._make_button(tools, "翻转", self.on_flip).pack(side=tk.LEFT, padx=(0, 5))
        self._make_button(tools, "下个失误", self._jump_mistake).pack(side=tk.RIGHT)
        self._make_button(tools, "复制 FEN", self.on_copy_fen).pack(side=tk.LEFT)
        self._make_button(tools, "导出 PGN", self.on_export_pgn).pack(
            side=tk.LEFT, padx=(5, 0)
        )

        tk.Label(
            self,
            textvariable=self.var_status,
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=BG,
            anchor="w",
            justify="left",
            wraplength=self.PANEL_WIDTH - 24,
        ).pack(fill=tk.X, padx=12, pady=(0, 8))

    # ------------------------------------------------------------------
    # Visibility / placement
    # ------------------------------------------------------------------
    def is_visible(self) -> bool:
        return bool(self._visible)

    def show(self) -> None:
        self._visible = True
        try:
            self._panel_height = min(
                max(int(self.parent.winfo_height()), 640),
                max(500, self.winfo_screenheight() - 100),
            )
        except tk.TclError:
            pass
        self._ensure_space_right()
        self.reposition_right_of_main()
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.after(60, self.parent.focus_set)
        except tk.TclError:
            pass

    def hide(self) -> None:
        self._visible = False
        try:
            self.withdraw()
        except tk.TclError:
            pass

    def reposition_right_of_main(self) -> None:
        try:
            main_x = int(self.parent.winfo_rootx())
            main_y = int(self.parent.winfo_rooty())
            main_w = int(self.parent.winfo_width())
            screen_w = int(self.winfo_screenwidth())
            screen_h = int(self.winfo_screenheight())
        except tk.TclError:
            return
        width = self.PANEL_WIDTH
        height = self._panel_height
        x = main_x + main_w + 24
        if x + width > screen_w:
            x = max(0, screen_w - width)
        y = max(0, min(main_y, max(0, screen_h - height - 50)))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _ensure_space_right(self) -> None:
        """Shift the main overlay left when the right panel would leave screen."""
        try:
            main_x = int(self.parent.winfo_rootx())
            main_y = int(self.parent.winfo_rooty())
            parent_w = int(self.parent.winfo_width())
            parent_h = int(self.parent.winfo_height())
            screen_w = int(self.winfo_screenwidth())
        except tk.TclError:
            return
        needed = self.PANEL_WIDTH + 24
        if main_x + parent_w + needed <= screen_w:
            return
        new_x = max(0, screen_w - parent_w - needed)
        if new_x == main_x:
            return
        try:
            self.parent.win_x = new_x
            self.parent.win_y = main_y
            self.parent.geometry(
                f"{parent_w}x{parent_h}+{new_x}+{main_y}"
            )
            self.parent.update_idletasks()
        except Exception:
            pass

    def _on_close(self, event=None):
        self.on_exit()
        return "break"

    # ------------------------------------------------------------------
    # State / move list
    # ------------------------------------------------------------------
    def set_game(self, game: Optional[ReviewGame], ply: int = 0) -> None:
        self._game = game
        self._ply = ply
        self._clear_variation_state()
        if game is None:
            self._game_token = None
            self.var_source.set("尚未载入棋局，请点「复盘最近」或导入 PGN / FEN")
            self.move_list.delete(0, tk.END)
            self.var_step.set("第 0 / 0 步")
            self.var_analysis.set("")
            self.set_suggestions([], "尚未载入棋局")
            self._analysis_running = False
            self.btn_analyze_all.configure(state="disabled")
            self.btn_cancel_analysis.configure(state="disabled")
            self._update_controls(0, 0)
            return
        token = id(game)
        if token != self._game_token:
            self._game_token = token
            self.var_source.set(self._source_text(game))
            self._populate_moves(game)
        self.set_ply(ply)
        self.set_suggestions([], "正在计算…")

    def set_suggestions(
        self,
        lines: list[tuple[str, str]],
        status: str = "",
    ) -> None:
        """Show up to three clickable engine lines: (display_text, first_uci)."""
        items = list(lines or [])[:3]
        self._suggestion_moves = []
        for index, button in enumerate(self.suggestion_buttons):
            if index < len(items):
                item = items[index]
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    text, move = str(item[0]), str(item[1])
                else:
                    text, move = str(item), ""
                self._suggestion_moves.append(move)
                button.configure(
                    text=text or f"变式 {index + 1}",
                    state="normal" if move else "disabled",
                )
            else:
                self._suggestion_moves.append("")
                button.configure(text="—", state="disabled")
        if not status:
            status = f"{len(items)} 条候选" if items else ""
        self.var_suggestions_status.set(status)

    def _on_suggestion_click(self, index: int) -> None:
        if not (0 <= index < len(self._suggestion_moves)):
            return
        uci = self._suggestion_moves[index]
        if not uci:
            return
        try:
            self.parent.focus_set()
        except Exception:
            pass
        if self.on_suggestion_click is not None:
            self.on_suggestion_click(uci)

    @staticmethod
    def _source_text(game: ReviewGame) -> str:
        kind_label = {
            "recent": "最近对局",
            "sandbox": "沙盒记录",
            "pgn": "导入的 PGN",
            "fen": "导入的 FEN 局面",
        }.get(game.source_kind, "棋局")
        result = game.result or "*"
        title = game.title.strip() if game.title else ""
        if title and title != kind_label:
            source_line = f"{kind_label} · {title}"
        else:
            source_line = kind_label
        return f"{source_line} · 共 {game.total_plies} 步 · 结果 {result}"

    def _populate_moves(self, game: ReviewGame) -> None:
        self.move_list.delete(0, tk.END)
        self._mainline_move_numbers = {}
        if game.source_kind == "fen":
            self.move_list.insert(tk.END, "0. FEN 起始局面")
        else:
            self.move_list.insert(tk.END, "0. 起始局面")
        numbers = record_move_numbers(game.records_at(game.total_plies))
        for index, move in enumerate(game.moves, 1):
            fullmove = numbers.get(index - 1)
            self._mainline_move_numbers[index] = fullmove
            self.move_list.insert(
                tk.END, self._move_notation(index, move, fullmove=fullmove)
            )
            self._tint(index)

    def set_progress(self, done, total):
        self.progress.place_configure(relwidth=done / total if total else 0)

    def _jump_mistake(self):
        if not self._game:
            self.set_status("请先载入棋谱")
            return
        if self._variation_active:
            self.set_status("请先返回主线，以免丢失当前变体")
            return
        errors = [i for i, m in enumerate(self._game.moves, 1) if m.annotation in ("?", "??")]
        if not errors:
            self.set_status("暂未发现失误标记，可先运行全流程分析")
            return
        self.on_jump(next((i for i in errors if i > self._ply), errors[0]))

    def _tint(self, ply):
        move = self._game.moves[ply - 1]
        colors = {"!!": "#5eead4", "!": "#86efac", "?": "#fdba74", "??": "#ff8595"}
        color = colors.get(move.annotation, MUTED if move.is_edit else FG)
        self.move_list.itemconfigure(ply, fg=color, bg="#17253a" if ply % 2 else "#132035")

    @staticmethod
    def _move_notation(index: int, move, fullmove=None) -> str:
        if getattr(move, "is_edit", False):
            return f"— {getattr(move, 'san', '') or '编辑局面'}"
        if fullmove is None:
            fullmove = (index + 1) // 2
        prefix = f"{fullmove}. " if move.color == chess.WHITE else f"{fullmove}... "
        return f"{prefix}{move.san}{getattr(move, 'annotation', '') or ''}"

    def refresh_move_list(self) -> None:
        """Rebuild the mainline list (e.g. after annotations or a re-analysis)."""
        if self._game is None:
            return
        top = self.move_list.yview()[0]
        self._populate_moves(self._game)
        self.move_list.yview_moveto(top)
        if 0 <= self._ply < self.move_list.size():
            self.move_list.selection_clear(0, tk.END)
            self.move_list.selection_set(self._ply)
            self.move_list.activate(self._ply)
        self._update_controls(
            self._ply,
            self._game.total_plies if self._game is not None else 0,
        )

    def update_move_annotation(self, ply: int) -> None:
        """Update one mainline row in place as pre-analysis progresses."""
        if self._game is None or not (1 <= ply <= len(self._game.moves)):
            return
        if ply >= self.move_list.size():
            return
        text = self._move_notation(
            ply,
            self._game.moves[ply - 1],
            fullmove=self._mainline_move_numbers.get(ply),
        )
        if self.move_list.get(ply) == text:
            return
        top = self.move_list.yview()[0]
        selected = self.move_list.selection_includes(ply)
        self.move_list.delete(ply)
        self.move_list.insert(ply, text)
        self._tint(ply)
        if selected:
            self.move_list.selection_set(ply)
            self.move_list.activate(ply)
        self.move_list.yview_moveto(top)

    def set_analysis_state(self, running: bool, text: str = "") -> None:
        """Reflect background full-game analysis progress in the panel."""
        self._analysis_running = bool(running)
        has_moves = self._game is not None and bool(self._game.moves)
        try:
            self.btn_analyze_all.configure(
                state="normal" if has_moves and not running else "disabled"
            )
            self.btn_cancel_analysis.configure(
                state="normal" if running else "disabled"
            )
            self.var_analysis.set(text)
        except tk.TclError:
            pass

    def set_ply(self, ply: int) -> None:
        if self._variation_active:
            self._clear_variation_state()
        total = self._game.total_plies if self._game is not None else 0
        ply = max(0, min(total, int(ply)))
        self._ply = ply
        self.var_step.set(f"第 {ply} / {total} 步")
        self.var_jump.set(str(ply))
        if self.move_list.size() > ply:
            self.move_list.selection_clear(0, tk.END)
            self.move_list.selection_set(ply)
            self.move_list.activate(ply)
            self.move_list.see(ply)
        self._update_controls(ply, total)

    def _update_controls(self, ply: int, total: int) -> None:
        if self._variation_active:
            index = self._variation_index
            line_total = len(self._variation_records)
        else:
            index = ply
            line_total = total
        edge_state = "normal" if index > 0 and line_total > 0 else "disabled"
        forward_state = "normal" if index < line_total else "disabled"
        self.btn_start.configure(state=edge_state)
        self.btn_prev.configure(state=edge_state)
        self.btn_next.configure(state=forward_state)
        self.btn_end.configure(state=forward_state)

    def _clear_variation_state(self) -> None:
        self._variation_active = False
        self._variation_records = []
        self._variation_index = 0
        self._variation_anchor = 0
        self._variation_signature = None
        try:
            if self.variation_frame.winfo_manager():
                self.variation_frame.pack_forget()
            self.variation_list.delete(0, tk.END)
        except tk.TclError:
            pass

    def _populate_variation(self) -> None:
        self.variation_list.delete(0, tk.END)
        anchor = self._variation_anchor
        prefix = self._game.records_at(anchor) if self._game else []
        line = prefix + list(self._variation_records)
        for text in format_record_window(line, range(len(prefix), len(line))):
            self.variation_list.insert(tk.END, text)

    def set_variation(
        self,
        records: list[MoveRecord],
        index: int,
        anchor: int,
    ) -> None:
        """Show a variation line branching from mainline ply ``anchor``."""
        self._variation_records = list(records or [])
        self._variation_index = max(0, min(len(self._variation_records), int(index)))
        self._variation_anchor = max(0, int(anchor))
        self._variation_active = True
        total = len(self._variation_records)
        self.var_variation_title.set(
            f"变体 · 主线第 {self._variation_anchor} 步起 · {total} 步"
        )
        signature = (
            id(self._game),
            self._variation_anchor,
            tuple(record.uci for record in self._variation_records),
        )
        if signature != self._variation_signature:
            self._variation_signature = signature
            self._populate_variation()
        if not self.variation_frame.winfo_manager():
            self.variation_frame.pack(
                fill=tk.X,
                padx=12,
                pady=(0, 6),
                after=self.list_frame,
            )
        try:
            self.variation_list.selection_clear(0, tk.END)
            if self._variation_index >= 1:
                row = self._variation_index - 1
                self.variation_list.selection_set(row)
                self.variation_list.activate(row)
                self.variation_list.see(row)
        except tk.TclError:
            pass
        self.var_step.set(f"变体 {self._variation_index} / {total} 步")
        self.var_jump.set(str(self._variation_anchor))
        self._update_controls(
            self._ply,
            self._game.total_plies if self._game is not None else 0,
        )

    def set_status(self, text: str, color: Optional[str] = None) -> None:
        self.var_status.set(text)
        # The label isn't stored separately; it reads var_status only, so
        # colouring is intentionally left to the global status bar.

    # ------------------------------------------------------------------
    # Control callbacks
    # ------------------------------------------------------------------
    def _on_list_click(self, event=None):
        try:
            selection = self.move_list.curselection()
        except tk.TclError:
            return
        if not selection:
            return
        ply = int(selection[0])
        try:
            self.parent.focus_set()
        except Exception:
            pass
        self.on_jump(ply)

    def _on_variation_click(self, event=None):
        if not self._variation_active:
            return
        try:
            selection = self.variation_list.curselection()
        except tk.TclError:
            return
        if not selection:
            return
        try:
            self.parent.focus_set()
        except Exception:
            pass
        self.on_variation_jump(int(selection[0]) + 1)

    def _on_jump_entry(self, event=None):
        if self._game is None:
            self.set_status("请先载入一个对局或 FEN")
            return "break"
        raw = (self.var_jump.get() or "").strip()
        try:
            value = int(raw)
        except Exception:
            self.set_status("步数请输入整数")
            return "break"
        value = max(0, min(self._game.total_plies, value))
        try:
            self.parent.focus_set()
        except Exception:
            pass
        self.on_jump(value)
        return "break"
