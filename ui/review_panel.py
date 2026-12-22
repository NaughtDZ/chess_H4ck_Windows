"""Right-side game review panel: source buttons, move list and navigation."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import chess

import config
from core.review import ReviewGame


BG = config.COLOR_STATUS_BG
FG = config.COLOR_STATUS_TEXT
MUTED = config.COLOR_STATUS_MUTED
ACCENT = config.COLOR_STATUS_ACCENT
WARNING = config.COLOR_STATUS_WARNING
EDIT_BG = "#111827"
BORDER = "#3f3f46"


class ReviewPanel(tk.Toplevel):
    """A companion window showing the loaded game's move list and controls."""

    PANEL_WIDTH = 390

    def __init__(
        self,
        parent,
        on_recent: Callable,
        on_import_pgn: Callable,
        on_import_fen: Callable,
        on_jump: Callable[[int], None],
        on_flip: Callable,
        on_exit: Callable,
        on_copy_fen: Callable,
        on_export_pgn: Callable,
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
        self.on_flip = on_flip
        self.on_exit = on_exit
        self.on_copy_fen = on_copy_fen
        self.on_export_pgn = on_export_pgn

        self._visible = False
        self._panel_height = 700
        self._game: Optional[ReviewGame] = None
        self._game_token: Optional[int] = None
        self._ply = 0

        self.var_source = tk.StringVar(value="尚未载入棋局")
        self.var_step = tk.StringVar(value="第 0 / 0 步")
        self.var_status = tk.StringVar(value="")
        self.var_jump = tk.StringVar(value="0")

        self._build_ui()
        self.withdraw()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _make_button(self, parent, text: str, command) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=("Microsoft YaHei UI", 8),
            fg=FG,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=FG,
            disabledforeground="#71717a",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=7,
            pady=3,
            cursor="hand2",
            takefocus=0,
        )

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            header,
            text="复盘模式",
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

        list_frame = tk.Frame(self, bg=BG)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))
        scroll = tk.Scrollbar(list_frame, orient=tk.VERTICAL)
        self.move_list = tk.Listbox(
            list_frame,
            bg=EDIT_BG,
            fg=FG,
            selectbackground="#b45309",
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
        self.move_list.bind("<Double-Button-1>", self._on_list_click)

        nav = tk.Frame(self, bg=BG)
        nav.pack(fill=tk.X, padx=12, pady=(0, 5))
        self.btn_start = self._make_button(nav, "⏮ 开头", lambda: self._jump_edge(0))
        self.btn_start.pack(side=tk.LEFT)
        self.btn_prev = self._make_button(nav, "◀ 上一步", lambda: self._step(-1))
        self.btn_prev.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_next = self._make_button(nav, "下一步 ▶", lambda: self._step(1))
        self.btn_next.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_end = self._make_button(nav, "末尾 ⏭", self._jump_end)
        self.btn_end.pack(side=tk.LEFT, padx=(4, 0))
        self._make_button(nav, "翻转", self.on_flip).pack(side=tk.RIGHT)

        tools = tk.Frame(self, bg=BG)
        tools.pack(fill=tk.X, padx=12, pady=(0, 4))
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
        if game is None:
            self._game_token = None
            self.var_source.set("尚未载入棋局，请点「复盘最近」或导入 PGN / FEN")
            self.move_list.delete(0, tk.END)
            self.var_step.set("第 0 / 0 步")
            self._update_controls(0, 0)
            return
        token = id(game)
        if token != self._game_token:
            self._game_token = token
            self.var_source.set(self._source_text(game))
            self._populate_moves(game)
        self.set_ply(ply)

    @staticmethod
    def _source_text(game: ReviewGame) -> str:
        kind_label = {
            "recent": "最近对局",
            "pgn": "导入的 PGN",
            "fen": "导入的 FEN 局面",
        }.get(game.source_kind, "棋局")
        result = game.result or "*"
        return f"{kind_label} · {game.title} · 共 {game.total_plies} 步 · 结果 {result}"

    def _populate_moves(self, game: ReviewGame) -> None:
        self.move_list.delete(0, tk.END)
        if game.source_kind == "fen":
            self.move_list.insert(tk.END, "0. FEN 起始局面")
        else:
            self.move_list.insert(tk.END, "0. 起始局面")
        for index, move in enumerate(game.moves, 1):
            fullmove = (index + 1) // 2
            if move.color == chess.WHITE:
                text = f"{fullmove}. {move.san}"
            else:
                text = f"{fullmove}... {move.san}"
            self.move_list.insert(tk.END, text)

    def set_ply(self, ply: int) -> None:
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
        start_state = "normal" if ply > 0 and total > 0 else "disabled"
        prev_state = "normal" if ply > 0 and total > 0 else "disabled"
        next_state = "normal" if ply < total else "disabled"
        self.btn_start.configure(state=start_state)
        self.btn_prev.configure(state=prev_state)
        self.btn_next.configure(state=next_state)
        self.btn_end.configure(state=next_state)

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

    def _jump_edge(self, ply: int) -> None:
        if self._game is not None:
            self.on_jump(ply)

    def _jump_end(self) -> None:
        if self._game is not None:
            self.on_jump(self._game.total_plies)

    def _step(self, delta: int) -> None:
        if self._game is None:
            return
        self.on_jump(max(0, min(self._game.total_plies, self._ply + delta)))
