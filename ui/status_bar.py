"""
Top status bar component.
Displays game turn, key press feedback, AI evaluation/recommendation, the
window transparency slider, the active overlay-layer hint, and acts as the
draggable handle to move the window.
"""
import tkinter as tk
from typing import Callable, Optional
import os
from PIL import Image, ImageTk
import config


class StatusBar(tk.Frame):
    def __init__(
        self,
        parent,
        on_drag_start: Callable,
        on_drag_motion: Callable,
        on_alpha_change: Optional[Callable[[float], None]] = None,
        initial_alpha: float = config.DEFAULT_WINDOW_ALPHA,
        on_sandbox_change: Optional[Callable[[], None]] = None,
        on_sandbox_turn_change: Optional[Callable[[bool], None]] = None,
        on_ai_strength_change: Optional[Callable[[bool, int], None]] = None,
        on_deep_analysis: Optional[Callable[[], None]] = None,
        on_tablebase: Optional[Callable[[], None]] = None,
        on_tablebase_clear: Optional[Callable[[], None]] = None,
        on_player_color_change: Optional[Callable[[bool], None]] = None,
        on_ai_panel_toggle: Optional[Callable[[], None]] = None,
        on_export_record: Optional[Callable[[], None]] = None,
        on_review_toggle: Optional[Callable[[], None]] = None,
        on_import_pgn: Optional[Callable[[], None]] = None,
        on_import_fen: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent, height=config.STATUS_BAR_HEIGHT, bg=config.COLOR_STATUS_BG)
        self.pack_propagate(False)

        self.on_drag_start = on_drag_start
        self.on_drag_motion = on_drag_motion
        self.on_alpha_change = on_alpha_change
        self.on_sandbox_change = on_sandbox_change
        self.on_sandbox_turn_change = on_sandbox_turn_change
        self.on_ai_strength_change = on_ai_strength_change
        self.on_deep_analysis = on_deep_analysis
        self.on_tablebase = on_tablebase
        self.on_tablebase_clear = on_tablebase_clear
        self._tablebase_loaded = False
        self.on_player_color_change = on_player_color_change
        self.on_ai_panel_toggle = on_ai_panel_toggle
        self.on_export_record = on_export_record
        self.on_review_toggle = on_review_toggle
        self.on_import_pgn = on_import_pgn
        self.on_import_fen = on_import_fen
        self._review_active = False
        self._initial_alpha = initial_alpha
        self.logo_img = None
        # Strength state applied to the engine (not necessarily the text
        # currently sitting in the ELO entry before Apply is pressed).
        self._ai_engine_elo_min = int(config.ENGINE_ELO_MIN)
        self._ai_engine_elo_max = int(config.ENGINE_ELO_MAX)
        self._applied_ai_unlimited = bool(config.DEFAULT_AI_UNLIMITED)
        self._applied_ai_elo = int(config.DEFAULT_AI_ELO)

        # String variables for dynamic updates
        self.var_turn = tk.StringVar(value="♙ 白棋 · 我方")
        self.var_mode = tk.StringVar(value="[对局]")
        self.var_ai_move = tk.StringVar(value="AI: 计算中...")
        self.var_eval = tk.StringVar(value="白评: 0.00")
        self.var_key_log = tk.StringVar(value="ESC退出 | R重置 | M沙盒 | T切回合 | F翻转 | ←撤销 | →AI代走")
        self.var_alpha = tk.StringVar(value=f"{int(round(initial_alpha * 100))}%")
        self.var_overlay = tk.StringVar(value="风险: 数字=敌方攻击子数 · 越红越危险")
        self.var_review_info = tk.StringVar(
            value="复盘: 点击「复盘」或导入 PGN / FEN"
        )
        # Sandbox-only switches: each side can show/hide its next-move hint
        # and its attack-risk / move-gain layers.
        self.var_sandbox_white_hint = tk.BooleanVar(value=True)
        self.var_sandbox_white_layers = tk.BooleanVar(value=True)
        self.var_sandbox_black_hint = tk.BooleanVar(value=True)
        self.var_sandbox_black_layers = tk.BooleanVar(value=True)
        # 1 = White to move, 0 = Black to move.
        self.var_sandbox_turn = tk.IntVar(value=1)
        # Normal-mode player color: checked means "I am Black".
        self.var_player_black = tk.BooleanVar(value=False)
        # AI strength controls
        self.var_ai_unlimited = tk.BooleanVar(value=config.DEFAULT_AI_UNLIMITED)
        self.var_ai_elo = tk.StringVar(value=str(config.DEFAULT_AI_ELO))
        self.var_ai_strength_status = tk.StringVar(value="")

        self._build_ui()
        self._bind_drag_events()

    def _build_ui(self) -> None:
        """Create structured status bar layout."""
        # Top row: Turn info, mode badge, and AI evaluation
        top_row = tk.Frame(self, bg=config.COLOR_STATUS_BG)
        top_row.pack(fill=tk.X, padx=10, pady=(4, 2))

        # Mini App Logo Icon
        if os.path.exists(config.LOGO_PNG_PATH):
            try:
                pil_img = Image.open(config.LOGO_PNG_PATH)
                pil_img = pil_img.resize((22, 22), Image.Resampling.LANCZOS)
                self.logo_img = ImageTk.PhotoImage(pil_img)
                self.lbl_logo = tk.Label(top_row, image=self.logo_img, bg=config.COLOR_STATUS_BG)
                self.lbl_logo.pack(side=tk.LEFT, padx=(0, 6))
            except Exception as e:
                print(f"[StatusBar] Logo load error: {e}")

        # Turn indicator
        self.lbl_turn = tk.Label(
            top_row,
            textvariable=self.var_turn,
            font=("Segoe UI", 10, "bold"),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG
        )
        self.lbl_turn.pack(side=tk.LEFT)

        # Mode indicator (Sandbox / Normal)
        self.lbl_mode = tk.Label(
            top_row,
            textvariable=self.var_mode,
            font=("Segoe UI", 9, "bold"),
            fg=config.COLOR_STATUS_ACCENT,
            bg=config.COLOR_STATUS_BG
        )
        self.lbl_mode.pack(side=tk.LEFT, padx=(10, 0))

        # AI commentary panel toggle.  Kept on the status bar so the main
        # window stays visually light; the panel itself is hidden by default.
        self.btn_ai_panel = tk.Button(
            top_row,
            text="AI点评",
            command=self._on_ai_panel_click,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=config.COLOR_STATUS_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=6,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_ai_panel.pack(side=tk.RIGHT, padx=(0, 0))

        # AI Recommendation & Eval (Right side)
        self.lbl_eval = tk.Label(
            top_row,
            textvariable=self.var_eval,
            font=("Segoe UI", 9, "bold"),
            fg=config.COLOR_STATUS_WARNING,
            bg=config.COLOR_STATUS_BG
        )
        self.lbl_eval.pack(side=tk.RIGHT, padx=(6, 0))

        self.lbl_ai_move = tk.Label(
            top_row,
            textvariable=self.var_ai_move,
            font=("Segoe UI", 10, "bold"),
            fg=config.COLOR_STATUS_SUCCESS,
            bg=config.COLOR_STATUS_BG
        )
        self.lbl_ai_move.pack(side=tk.RIGHT, padx=(0, 6))

        # Review row: always-visible entry point for game review / imports.
        review_row = tk.Frame(self, bg=config.COLOR_STATUS_BG)
        review_row.pack(fill=tk.X, padx=10, pady=(0, 2))
        self.review_row = review_row

        def _review_button(text: str, command) -> tk.Button:
            return tk.Button(
                review_row,
                text=text,
                command=command,
                font=("Segoe UI", 8),
                fg=config.COLOR_STATUS_TEXT,
                bg="#3f3f46",
                activebackground="#52525b",
                activeforeground=config.COLOR_STATUS_TEXT,
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=6,
                pady=1,
                cursor="hand2",
                takefocus=0,
            )

        self.btn_review = _review_button("复盘", self._on_review_click)
        self.btn_review.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_review_pgn = _review_button("导入PGN", self._on_import_pgn_click)
        self.btn_review_pgn.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_review_fen = _review_button("导入FEN", self._on_import_fen_click)
        self.btn_review_fen.pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(
            review_row,
            textvariable=self.var_review_info,
            font=("Microsoft YaHei UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Bottom row: Key hints / latest pressed key action feedback
        bottom_row = tk.Frame(self, bg=config.COLOR_STATUS_BG)
        bottom_row.pack(fill=tk.X, padx=10, pady=(0, 4))
        self.bottom_row = bottom_row

        self.lbl_key_log = tk.Label(
            bottom_row,
            textvariable=self.var_key_log,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
            anchor="w",
        )

        # Normal-mode player-color control.  It is hidden together with the
        # key-hint label while the sandbox analysis switches are shown.
        self.chk_player_black = tk.Checkbutton(
            bottom_row,
            text="我执黑",
            variable=self.var_player_black,
            command=self._on_player_color_toggle,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG,
            activebackground=config.COLOR_STATUS_BG,
            activeforeground=config.COLOR_STATUS_TEXT,
            selectcolor="#3f3f46",
            highlightthickness=0,
            bd=0,
            padx=1,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.chk_player_black.pack(side=tk.RIGHT, padx=(6, 0))
        # Pack the checkbox first so a long key-action message shortens the
        # hint text instead of pushing the player-color toggle off-screen.
        self.lbl_key_log.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # The key-hint row is swapped for the four sandbox switches only while
        # sandbox mode is active.  Normal play mode never shows them.
        self.sandbox_frame = tk.Frame(bottom_row, bg=config.COLOR_STATUS_BG)
        self._create_sandbox_check(
            "白·提示", self.var_sandbox_white_hint
        )
        self._create_sandbox_check(
            "白·风险/收益", self.var_sandbox_white_layers
        )
        self._create_sandbox_check(
            "黑·提示", self.var_sandbox_black_hint
        )
        self._create_sandbox_check(
            "黑·风险/收益", self.var_sandbox_black_layers
        )
        self._create_sandbox_radio("白走", 1)
        self._create_sandbox_radio("黑走", 0)

        # AI strength row: unlimited switch + custom ELO
        strength_row = tk.Frame(self, bg=config.COLOR_STATUS_BG)
        strength_row.pack(fill=tk.X, padx=10, pady=(0, 2))
        self.strength_row = strength_row

        tk.Label(
            strength_row,
            text="AI棋力",
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.chk_ai_unlimited = tk.Checkbutton(
            strength_row,
            text="无限制",
            variable=self.var_ai_unlimited,
            command=self._on_ai_unlimited_toggle,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG,
            activebackground=config.COLOR_STATUS_BG,
            activeforeground=config.COLOR_STATUS_TEXT,
            selectcolor="#3f3f46",
            highlightthickness=0,
            bd=0,
            padx=1,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.chk_ai_unlimited.pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(
            strength_row,
            text="ELO",
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
        ).pack(side=tk.LEFT, padx=(0, 3))
        self._vcmd_ai_elo = (self.register(self._validate_ai_elo_input), "%P")
        self.entry_ai_elo = tk.Entry(
            strength_row,
            textvariable=self.var_ai_elo,
            width=5,
            font=("Segoe UI", 8),
            bg=config.COLOR_STATUS_BG,
            fg=config.COLOR_STATUS_TEXT,
            insertbackground=config.COLOR_STATUS_TEXT,
            justify="center",
            relief="flat",
            highlightthickness=0,
            bd=0,
            validate="key",
            validatecommand=self._vcmd_ai_elo,
        )
        self.entry_ai_elo.pack(side=tk.LEFT, padx=(0, 4))
        self.entry_ai_elo.bind("<Return>", self._on_ai_strength_apply_event)
        self.entry_ai_elo.bind("<KP_Enter>", self._on_ai_strength_apply_event)
        self.btn_ai_apply = tk.Button(
            strength_row,
            text="应用",
            command=self._on_ai_strength_apply,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=config.COLOR_STATUS_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=6,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_ai_apply.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_deep_analysis = tk.Button(
            strength_row,
            text="深度分析",
            command=self._on_deep_analysis_click,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=config.COLOR_STATUS_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=4,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_deep_analysis.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_tablebase = tk.Button(
            strength_row,
            text="残局库",
            command=self._on_tablebase_click,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=config.COLOR_STATUS_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=4,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_tablebase.pack(side=tk.LEFT, padx=(0, 6))
        self.lbl_ai_strength_status = tk.Label(
            strength_row,
            textvariable=self.var_ai_strength_status,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
        )
        self.lbl_ai_strength_status.pack(side=tk.LEFT)
        self.btn_export_record = tk.Button(
            strength_row,
            text="导出棋谱",
            command=self._on_export_record_click,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=config.COLOR_STATUS_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=3,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.btn_export_record.pack(side=tk.RIGHT, padx=(4, 0))

        # Fourth row: transparency slider + active overlay layer hint
        alpha_row = tk.Frame(self, bg=config.COLOR_STATUS_BG)
        alpha_row.pack(fill=tk.X, padx=10, pady=(0, 2))

        tk.Label(
            alpha_row,
            text="透明度",
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
        ).pack(side=tk.LEFT)

        min_pct = int(round(config.MIN_WINDOW_ALPHA * 100))
        max_pct = int(round(config.MAX_WINDOW_ALPHA * 100))
        self.alpha_scale = tk.Scale(
            alpha_row,
            from_=min_pct,
            to=max_pct,
            orient=tk.HORIZONTAL,
            resolution=1,
            showvalue=False,
            length=104,
            width=9,
            sliderlength=16,
            bg=config.COLOR_STATUS_BG,
            troughcolor="#3f3f46",
            activebackground=config.COLOR_STATUS_ACCENT,
            highlightthickness=0,
            bd=0,
            relief=tk.FLAT,
            cursor="hand2",
            command=self._on_alpha_scale,
        )
        self.alpha_scale.set(int(round(self._initial_alpha * 100)))
        self.alpha_scale.pack(side=tk.LEFT, padx=(6, 4))

        self.lbl_alpha = tk.Label(
            alpha_row,
            textvariable=self.var_alpha,
            font=("Segoe UI", 8, "bold"),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG,
            width=4,
            anchor="w",
        )
        self.lbl_alpha.pack(side=tk.LEFT, padx=(0, 8))

        self.lbl_overlay = tk.Label(
            alpha_row,
            textvariable=self.var_overlay,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_MUTED,
            bg=config.COLOR_STATUS_BG,
            anchor="w",
        )
        self.lbl_overlay.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._update_ai_strength_widget_state()
        self._refresh_ai_strength_status()

    def _create_sandbox_check(self, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        cb = tk.Checkbutton(
            self.sandbox_frame,
            text=text,
            variable=variable,
            command=self._on_sandbox_toggle,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG,
            activebackground=config.COLOR_STATUS_BG,
            activeforeground=config.COLOR_STATUS_TEXT,
            selectcolor="#3f3f46",
            highlightthickness=0,
            bd=0,
            padx=1,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        cb.pack(side=tk.LEFT, padx=(0, 4))
        return cb

    def _create_sandbox_radio(self, text: str, value: int) -> tk.Radiobutton:
        rb = tk.Radiobutton(
            self.sandbox_frame,
            text=text,
            variable=self.var_sandbox_turn,
            value=value,
            command=self._on_sandbox_turn_radio,
            font=("Segoe UI", 8),
            fg=config.COLOR_STATUS_TEXT,
            bg=config.COLOR_STATUS_BG,
            activebackground=config.COLOR_STATUS_BG,
            activeforeground=config.COLOR_STATUS_TEXT,
            selectcolor="#3f3f46",
            highlightthickness=0,
            bd=0,
            padx=1,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        rb.pack(side=tk.LEFT, padx=(0, 2))
        return rb

    def _on_sandbox_turn_radio(self) -> None:
        if self.on_sandbox_turn_change:
            self.on_sandbox_turn_change(bool(self.var_sandbox_turn.get()))

    def set_sandbox_turn(self, is_white: bool) -> None:
        """Sync the sandbox White/Black-to-move radio without firing callbacks."""
        self.var_sandbox_turn.set(1 if is_white else 0)

    def _on_sandbox_toggle(self) -> None:
        if self.on_sandbox_change:
            self.on_sandbox_change()

    def set_sandbox_controls_visible(self, visible: bool) -> None:
        """Show the four sandbox switches instead of the key-hint line."""
        if visible:
            if self.lbl_key_log.winfo_manager():
                self.lbl_key_log.pack_forget()
            if self.chk_player_black.winfo_manager():
                self.chk_player_black.pack_forget()
            # Export is now useful in sandbox too: the separate sandbox
            # record (moves + edit events) can be saved as a text score.
            if not self.btn_export_record.winfo_manager():
                self.btn_export_record.pack(side=tk.RIGHT, padx=(4, 0))
            if not self.sandbox_frame.winfo_manager():
                self.sandbox_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)
        else:
            if self.sandbox_frame.winfo_manager():
                self.sandbox_frame.pack_forget()
            if not self.chk_player_black.winfo_manager():
                self.chk_player_black.pack(side=tk.RIGHT, padx=(6, 0))
            if not self.lbl_key_log.winfo_manager():
                self.lbl_key_log.pack(side=tk.LEFT, fill=tk.X, expand=True)
            if not self.btn_export_record.winfo_manager():
                self.btn_export_record.pack(side=tk.RIGHT, padx=(4, 0))

    def _on_ai_panel_click(self) -> None:
        if self.on_ai_panel_toggle:
            self.on_ai_panel_toggle()

    def _on_deep_analysis_click(self) -> None:
        if self.on_deep_analysis:
            self.on_deep_analysis()

    def set_deep_analysis_running(self, running: bool) -> None:
        """Toggle the manual deep-analysis button between start and stop."""
        self.btn_deep_analysis.config(
            text="停止深度" if running else "深度分析",
            bg="#7c2d12" if running else "#3f3f46",
            activebackground="#991b1b" if running else "#52525b",
        )

    def _on_tablebase_click(self) -> None:
        if self._tablebase_loaded and self.on_tablebase_clear and self.on_tablebase:
            menu = tk.Menu(self, tearoff=0)
            menu.add_command(
                label="更换 Syzygy 残局库文件夹…", command=self.on_tablebase
            )
            menu.add_command(
                label="清除残局库设置", command=self.on_tablebase_clear
            )
            try:
                menu.tk_popup(
                    self.btn_tablebase.winfo_rootx(),
                    self.btn_tablebase.winfo_rooty()
                    + self.btn_tablebase.winfo_height(),
                )
            finally:
                try:
                    menu.grab_release()
                except tk.TclError:
                    pass
        elif self.on_tablebase:
            self.on_tablebase()

    def set_tablebase_status(self, loaded: bool) -> None:
        self._tablebase_loaded = bool(loaded)
        self.btn_tablebase.config(
            text="残局库✓" if loaded else "残局库",
            bg="#0f766e" if loaded else "#3f3f46",
            activebackground="#115e59" if loaded else "#52525b",
        )

    def _on_export_record_click(self) -> None:
        if self.on_export_record:
            self.on_export_record()

    def _on_review_click(self) -> None:
        if self.on_review_toggle:
            self.on_review_toggle()

    def _on_import_pgn_click(self) -> None:
        if self.on_import_pgn:
            self.on_import_pgn()

    def _on_import_fen_click(self) -> None:
        if self.on_import_fen:
            self.on_import_fen()

    def set_review_active(self, active: bool) -> None:
        """Switch the status bar between review controls and live-play controls."""
        self._review_active = bool(active)
        self.btn_review.config(
            text="退出复盘" if active else "复盘",
            bg="#7c2d12" if active else "#3f3f46",
        )
        if active:
            if self.sandbox_frame.winfo_manager():
                self.sandbox_frame.pack_forget()
            if self.chk_player_black.winfo_manager():
                self.chk_player_black.pack_forget()
            if self.btn_export_record.winfo_manager():
                self.btn_export_record.pack_forget()
            if not self.lbl_key_log.winfo_manager():
                self.lbl_key_log.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self.var_key_log.set(
                "复盘: ←上一步 | →下一步 | Home开头 | End末尾 | F翻转 | Esc退出复盘"
            )
            self.lbl_key_log.config(fg=config.COLOR_STATUS_MUTED)

    def set_review_summary(self, text: str) -> None:
        self.var_review_info.set(text)

    def set_ai_panel_open(self, is_open: bool) -> None:
        """Reflect the side panel visibility on the toggle button."""
        self.btn_ai_panel.config(
            text="收起AI" if is_open else "AI点评",
            bg="#075985" if is_open else "#3f3f46",
        )

    def _on_player_color_toggle(self) -> None:
        if self.on_player_color_change:
            self.on_player_color_change(bool(self.var_player_black.get()))

    def set_player_color(self, is_black: bool) -> None:
        """Sync the normal-mode player-color checkbox without firing callbacks."""
        self.var_player_black.set(bool(is_black))

    def get_sandbox_switches(self) -> dict:
        """Current state of the four sandbox switches."""
        return {
            "hint_white": bool(self.var_sandbox_white_hint.get()),
            "layers_white": bool(self.var_sandbox_white_layers.get()),
            "hint_black": bool(self.var_sandbox_black_hint.get()),
            "layers_black": bool(self.var_sandbox_black_layers.get()),
        }

    # ------------------------------------------------------------------
    # AI strength controls
    # ------------------------------------------------------------------

    def _parse_ai_elo(self) -> Optional[int]:
        try:
            value = int(str(self.var_ai_elo.get()).strip())
        except (TypeError, ValueError):
            return None
        if value < config.AI_ELO_MIN or value > config.AI_ELO_MAX:
            return None
        return value

    @staticmethod
    def _validate_ai_elo_input(proposed: str) -> bool:
        """Allow only an empty field or 1-5 ASCII digits while typing ELO."""
        if proposed == "":
            return True
        return (
            len(proposed) <= 5
            and proposed.isascii()
            and proposed.isdigit()
        )

    def _on_ai_strength_apply_event(self, event=None):
        self._on_ai_strength_apply()
        return "break"

    def _on_ai_strength_apply(self) -> None:
        elo = self._parse_ai_elo()
        if elo is None:
            self.var_ai_strength_status.set(
                f"ELO 需在 {config.AI_ELO_MIN}–{config.AI_ELO_MAX}"
            )
            return
        self.var_ai_elo.set(str(elo))
        self._apply_ai_strength(elo)
        self._release_focus_to_overlay()

    def _release_focus_to_overlay(self) -> None:
        """Return keyboard focus from the ELO field to the main overlay."""
        try:
            self.winfo_toplevel().focus_set()
        except tk.TclError:
            pass

    def _on_ai_unlimited_toggle(self) -> None:
        unlimited = bool(self.var_ai_unlimited.get())
        if not unlimited:
            elo = self._parse_ai_elo()
            if elo is None:
                # Revert the checkbox rather than silently using a bad ELO.
                self.var_ai_unlimited.set(True)
                self._update_ai_strength_widget_state()
                self.var_ai_strength_status.set(
                    f"ELO 需在 {config.AI_ELO_MIN}–{config.AI_ELO_MAX}"
                )
                return
        else:
            elo = None
        self._apply_ai_strength(elo)

    def _apply_ai_strength(self, elo: Optional[int]) -> None:
        unlimited = bool(self.var_ai_unlimited.get())
        if elo is None:
            elo = self._applied_ai_elo
        self._applied_ai_unlimited = unlimited
        self._applied_ai_elo = elo
        self._update_ai_strength_widget_state()
        self._refresh_ai_strength_status()
        if self.on_ai_strength_change:
            self.on_ai_strength_change(unlimited, elo)

    def _update_ai_strength_widget_state(self) -> None:
        state = "disabled" if bool(self.var_ai_unlimited.get()) else "normal"
        self.entry_ai_elo.config(state=state)
        self.btn_ai_apply.config(state=state)

    def _refresh_ai_strength_status(self) -> None:
        if self._applied_ai_unlimited:
            self.var_ai_strength_status.set("全强度")
            return
        effective = max(
            self._ai_engine_elo_min,
            min(self._ai_engine_elo_max, self._applied_ai_elo),
        )
        if effective != self._applied_ai_elo:
            self.var_ai_strength_status.set(f"限力 {effective}·上限")
        else:
            self.var_ai_strength_status.set(f"限力 {effective}")

    def set_ai_engine_bounds(self, elo_min: int, elo_max: int) -> None:
        """Update the engine's real UCI_Elo range and refresh the status text."""
        self._ai_engine_elo_min = int(elo_min)
        self._ai_engine_elo_max = int(elo_max)
        self._refresh_ai_strength_status()

    def _on_alpha_scale(self, value: str) -> None:
        """Called while the transparency slider is moved."""
        try:
            percent = int(round(float(value)))
        except (TypeError, ValueError):
            return
        self.var_alpha.set(f"{percent}%")
        if self.on_alpha_change:
            self.on_alpha_change(percent / 100.0)

    def update_overlay_hint(self, text: str, color: Optional[str] = None) -> None:
        """Describe the currently displayed analysis layer under the slider."""
        self.var_overlay.set(text)
        self.lbl_overlay.config(fg=color or config.COLOR_STATUS_MUTED)

    def _bind_drag_events(self) -> None:
        """Bind mouse drag events on all child widgets to drag the main window."""
        widgets = [self, self.lbl_turn, self.lbl_mode, self.lbl_ai_move, self.lbl_eval, self.lbl_key_log]
        if hasattr(self, 'lbl_logo'):
            widgets.append(self.lbl_logo)
        for w in widgets:
            w.bind("<Button-1>", self.on_drag_start)
            w.bind("<B1-Motion>", self.on_drag_motion)

    def update_turn(self, turn_name: str, is_bottom_turn: bool) -> None:
        """Update current turn display."""
        color_prefix = "♙ " if "白棋" in turn_name else "♟ "
        # Compact form so the turn + mode + AI hint + eval all fit the 560px
        # top row without labels colliding in sandbox/normal mode.
        # Board orientation is independent of which color the player controls,
        # so do not imply the player is always at the bottom.
        side_text = "我方" if is_bottom_turn else "对手"
        color_text = "白棋" if "白棋" in turn_name else "黑棋"
        self.var_turn.set(f"{color_prefix}{color_text} · {side_text}")
        if is_bottom_turn:
            self.lbl_turn.config(fg=config.COLOR_STATUS_TEXT)
        else:
            self.lbl_turn.config(fg=config.COLOR_STATUS_MUTED)

    def update_mode(self, is_sandbox: bool, is_review: bool = False) -> None:
        """Update normal/sandbox/review mode badge."""
        if is_review:
            self.var_mode.set("[复盘]")
            self.lbl_mode.config(fg="#c084fc")
        elif is_sandbox:
            # Keep the top row compact; the old 6-character badge squeezed the
            # AI hint/eval labels out of the 560px-wide window.
            self.var_mode.set("[沙盒]")
            self.lbl_mode.config(fg=config.COLOR_STATUS_WARNING)
        else:
            self.var_mode.set("[对局]")
            self.lbl_mode.config(fg=config.COLOR_STATUS_ACCENT)

    def update_ai_analysis(
        self,
        best_move: Optional[str],
        eval_str: str,
        is_bottom_turn: bool,
        sandbox: bool = False,
        hint_enabled: bool = True,
    ) -> None:
        """Update AI recommendation and evaluation text."""
        self.var_eval.set(self._format_eval(eval_str))
        if sandbox:
            if not hint_enabled:
                self.var_ai_move.set("AI: 提示关闭")
                self.lbl_ai_move.config(fg=config.COLOR_STATUS_MUTED)
            elif best_move:
                if len(best_move) >= 4:
                    move_display = f"{best_move[:2]}→{best_move[2:4]}"
                else:
                    move_display = best_move
                self.var_ai_move.set(f"AI {move_display}")
                self.lbl_ai_move.config(fg=config.COLOR_STATUS_SUCCESS)
            else:
                self.var_ai_move.set("AI: 计算中")
                self.lbl_ai_move.config(fg=config.COLOR_STATUS_MUTED)
            return

        if not is_bottom_turn:
            self.var_ai_move.set("AI: 等待对手")
            self.lbl_ai_move.config(fg=config.COLOR_STATUS_MUTED)
        elif best_move:
            if len(best_move) >= 4:
                move_display = f"{best_move[:2]}→{best_move[2:4]}"
            else:
                move_display = best_move
            self.var_ai_move.set(f"AI {move_display}")
            self.lbl_ai_move.config(fg=config.COLOR_STATUS_SUCCESS)
        else:
            self.var_ai_move.set("AI: 计算中")
            self.lbl_ai_move.config(fg=config.COLOR_STATUS_MUTED)

    @staticmethod
    def _format_eval(eval_str: str) -> str:
        """Keep the top row compact while preserving depth/mate meaning."""
        if eval_str.startswith("TB "):
            return eval_str
        if eval_str.startswith("杀棋 #"):
            rest = eval_str[4:]
            if rest.startswith("-"):
                return f"黑杀 #{rest[1:]}"
            return f"白杀 #{rest}"
        if eval_str[:1] in {"+", "-"} and eval_str[1:2].isdigit():
            return f"白 {eval_str}"
        return f"白评: {eval_str}"

    def show_key_action(self, key_name: str, action_desc: str) -> None:
        """Flash latest pressed hotkey and action description."""
        if self._review_active:
            suffix = "←上一步 →下一步 | F翻转 | Esc退出"
        else:
            suffix = "ESC:退出 R:重置 M:沙盒 T:切回合 F:翻转 ←:撤销 →:AI代走"
        self.var_key_log.set(f"最新操作: [{key_name}] {action_desc}  |  {suffix}")
        self.lbl_key_log.config(fg=config.COLOR_STATUS_ACCENT)
        # Reset color after 2 seconds
        self.after(2000, lambda: self.lbl_key_log.config(fg=config.COLOR_STATUS_MUTED))
