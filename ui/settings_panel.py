"""Floating settings panel for AI strength and engine search budgets."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Callable, Dict, Optional, Tuple

import config
from core.engine_settings import (
    DEFAULTS,
    SETTINGS,
    SPEC_BY_KEY,
    normalize_engine_settings,
)


PANEL_BG = "#0b1220"
CARD_BG = "#111827"
HEADER_BG = "#0b0f16"
BORDER = "#334155"
TEXT = "#e5e7eb"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
SUCCESS = "#4ade80"
WARN = "#fca5a5"
ENTRY_BG = "#0b1220"

PANEL_WIDTH = 700


class SettingsPanel(tk.Toplevel):
    """A reusable two-column settings overlay with per-field help tooltips."""

    def __init__(
        self,
        parent,
        current: Optional[Dict[str, Any]] = None,
        on_apply: Optional[Callable[[Dict[str, Any]], Any]] = None,
        on_close: Optional[Callable[[], None]] = None,
        elo_bounds: Optional[Tuple[int, int]] = None,
    ):
        super().__init__(parent)
        self.parent = parent
        self.on_apply = on_apply
        self.on_close = on_close
        self.current = normalize_engine_settings(current or DEFAULTS)
        self._elo_bounds = elo_bounds or (
            int(config.ENGINE_ELO_MIN),
            int(config.ENGINE_ELO_MAX),
        )
        self.vars: Dict[str, tk.StringVar] = {}
        self.entries: Dict[str, tk.Entry] = {}
        self.help_labels: Dict[str, tk.Label] = {}
        self._tooltip_window: Optional[tk.Toplevel] = None
        self._tooltip_text = ""
        self._drag_offset: Optional[Tuple[int, int]] = None
        self._shown = False
        self._placed = False
        self._panel_height = 520
        self.var_unlimited = tk.BooleanVar(value=bool(self.current["ai_unlimited"]))

        self.title("引擎与棋力设置")
        self.configure(bg=BORDER)
        self.overrideredirect(True)
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass

        self._build_ui()
        self.bind("<Escape>", self._on_escape)
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.update_idletasks()
        self._panel_height = max(420, int(self.winfo_reqheight()))
        self.geometry(f"{PANEL_WIDTH}x{self._panel_height}")
        self.withdraw()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        shell = tk.Frame(self, bg=BORDER)
        shell.pack(fill=tk.BOTH, expand=True)
        container = tk.Frame(shell, bg=PANEL_BG)
        container.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        header = tk.Frame(container, bg=HEADER_BG, height=48)
        header.pack(fill=tk.X)
        header.pack_propagate(False)
        self.lbl_title = tk.Label(
            header,
            text="⚙ 引擎与棋力设置",
            font=("Microsoft YaHei UI", 11, "bold"),
            fg=TEXT,
            bg=HEADER_BG,
        )
        self.lbl_title.pack(side=tk.LEFT, padx=(14, 8), pady=8)
        self.lbl_subtitle = tk.Label(
            header,
            text="默认值为内置推荐值 · 悬停 ? 查看参数说明",
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=HEADER_BG,
        )
        self.lbl_subtitle.pack(side=tk.LEFT, pady=(11, 6))
        close_btn = tk.Button(
            header,
            text="×",
            command=self.hide,
            font=("Segoe UI", 12),
            fg=TEXT,
            bg=HEADER_BG,
            activebackground="#334155",
            activeforeground=TEXT,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            padx=8,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        close_btn.pack(side=tk.RIGHT, padx=(0, 8), pady=(2, 0))
        for widget in (header, self.lbl_title, self.lbl_subtitle):
            widget.bind("<Button-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)

        tk.Frame(container, bg="#1f2937", height=1).pack(fill=tk.X)

        body = tk.Frame(container, bg=PANEL_BG)
        body.pack(fill=tk.BOTH, expand=True, padx=14, pady=(10, 4))
        body.grid_columnconfigure(0, weight=1, uniform="settings")
        body.grid_columnconfigure(2, weight=1, uniform="settings")
        body.grid_rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=PANEL_BG)
        left.grid(row=0, column=0, sticky="nsew")
        divider = tk.Frame(body, bg="#1f2937", width=1)
        divider.grid(row=0, column=1, sticky="ns", padx=12, pady=4)
        right = tk.Frame(body, bg=PANEL_BG)
        right.grid(row=0, column=2, sticky="nsew")

        self._build_column(left, "left")
        self._build_column(right, "right")

        tk.Frame(container, bg="#1f2937", height=1).pack(
            fill=tk.X, padx=14, pady=(2, 6)
        )
        footer = tk.Frame(container, bg=PANEL_BG)
        footer.pack(fill=tk.X, padx=14, pady=(0, 10))
        self.lbl_status = tk.Label(
            footer,
            text="",
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=PANEL_BG,
            anchor="w",
        )
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_close = self._make_button(footer, "关闭", self.hide, primary=False)
        self.btn_close.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_apply = self._make_button(footer, "应用", self._on_apply, primary=True)
        self.btn_apply.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_reset = self._make_button(
            footer, "恢复默认", self._on_reset, primary=False
        )
        self.btn_reset.pack(side=tk.RIGHT, padx=(6, 0))

    def _build_column(self, parent, column: str) -> None:
        groups = []
        for spec in SETTINGS:
            if spec.column == column and spec.group not in groups:
                groups.append(spec.group)
        for group in groups:
            specs = [
                spec
                for spec in SETTINGS
                if spec.column == column and spec.group == group
            ]
            self._build_group(parent, group, specs)

    def _build_group(self, parent, group: str, specs) -> None:
        card = tk.Frame(
            parent,
            bg=CARD_BG,
            highlightbackground="#1f2937",
            highlightthickness=1,
        )
        card.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            card,
            text=group,
            font=("Microsoft YaHei UI", 9, "bold"),
            fg=ACCENT,
            bg=CARD_BG,
        ).pack(anchor="w", padx=8, pady=(6, 2))
        for spec in specs:
            self._build_row(card, spec)

    def _build_row(self, parent, spec) -> None:
        row = tk.Frame(parent, bg=CARD_BG)
        row.pack(fill=tk.X, padx=8, pady=2)
        if spec.kind == "bool":
            check = tk.Checkbutton(
                row,
                text=spec.label,
                variable=self.var_unlimited,
                command=self._on_unlimited_toggle,
                font=("Microsoft YaHei UI", 8),
                fg=TEXT,
                bg=CARD_BG,
                activebackground=CARD_BG,
                activeforeground=TEXT,
                selectcolor="#334155",
                highlightthickness=0,
                bd=0,
                padx=0,
                pady=0,
                cursor="hand2",
                takefocus=0,
            )
            check.pack(side=tk.LEFT)
            self._add_help(row, spec.key)
            return

        tk.Label(
            row,
            text=spec.label,
            font=("Microsoft YaHei UI", 8),
            fg=TEXT,
            bg=CARD_BG,
            width=13,
            anchor="w",
        ).pack(side=tk.LEFT)
        var = tk.StringVar(value=str(self.current[spec.key]))
        self.vars[spec.key] = var
        vcmd = self.register(self._validate_numeric)
        entry = tk.Entry(
            row,
            textvariable=var,
            width=7,
            font=("Consolas", 9),
            bg=ENTRY_BG,
            fg=TEXT,
            insertbackground=TEXT,
            justify="center",
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground="#334155",
            highlightcolor=ACCENT,
            disabledbackground=ENTRY_BG,
            disabledforeground="#64748b",
            bd=0,
            validate="key",
            validatecommand=(vcmd, "%P"),
        )
        entry.pack(side=tk.LEFT, padx=(2, 2))
        entry.bind("<Return>", self._on_entry_return)
        entry.bind("<KP_Enter>", self._on_entry_return)
        self.entries[spec.key] = entry
        tk.Label(
            row,
            text=spec.unit.strip(),
            font=("Microsoft YaHei UI", 8),
            fg=MUTED,
            bg=CARD_BG,
            width=4,
            anchor="w",
        ).pack(side=tk.LEFT)
        self._add_help(row, spec.key)

    def _add_help(self, parent, key: str) -> None:
        label = tk.Label(
            parent,
            text="?",
            font=("Segoe UI", 8, "bold"),
            fg="#e2e8f0",
            bg="#334155",
            width=2,
            cursor="question_arrow",
            takefocus=0,
        )
        label.pack(side=tk.LEFT, padx=(3, 0))
        label.bind("<Enter>", lambda event, k=key: self._show_help(k))
        label.bind("<Leave>", lambda event: self._hide_tooltip())
        label.bind("<Button-1>", lambda event, k=key: self._show_help(k))
        self.help_labels[key] = label

    @staticmethod
    def _make_button(parent, text: str, command, primary: bool):
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=("Microsoft YaHei UI", 8),
            fg="#ffffff" if primary else TEXT,
            bg="#2563eb" if primary else "#334155",
            activebackground="#1d4ed8" if primary else "#475569",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            padx=10,
            pady=3,
            cursor="hand2",
            takefocus=0,
        )

    # ------------------------------------------------------------------
    # Tooltips / help
    # ------------------------------------------------------------------

    def tooltip_for(self, key: str) -> str:
        spec = SPEC_BY_KEY[key]
        text = spec.tooltip
        if key == "ai_elo":
            lo, hi = self._elo_bounds
            text += f"\n当前 Stockfish 实际 UCI_Elo 范围：{lo}–{hi}。"
        return text

    def _show_help(self, key: str) -> None:
        label = self.help_labels.get(key)
        if label is not None:
            self._show_tooltip(label, self.tooltip_for(key))

    def _show_tooltip(self, widget, text: str) -> None:
        self._hide_tooltip()
        if not text:
            return
        tip = tk.Toplevel(self)
        tip.overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        tip.configure(bg=BORDER)
        tk.Label(
            tip,
            text=text,
            font=("Microsoft YaHei UI", 9),
            fg=TEXT,
            bg="#1f2937",
            justify=tk.LEFT,
            wraplength=360,
            padx=9,
            pady=7,
        ).pack(padx=1, pady=1)
        tip.update_idletasks()
        width = tip.winfo_reqwidth()
        height = tip.winfo_reqheight()
        x = widget.winfo_rootx() + widget.winfo_width() + 8
        y = widget.winfo_rooty() + 4
        screen_w = tip.winfo_screenwidth()
        screen_h = tip.winfo_screenheight()
        if x + width > screen_w - 8:
            x = max(8, screen_w - width - 8)
        if y + height > screen_h - 8:
            y = max(8, widget.winfo_rooty() - height - 8)
        tip.geometry(f"+{int(x)}+{int(y)}")
        self._tooltip_window = tip
        self._tooltip_text = text

    def _hide_tooltip(self) -> None:
        tip = self._tooltip_window
        self._tooltip_window = None
        self._tooltip_text = ""
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    def set_elo_bounds(self, elo_min: int, elo_max: int) -> None:
        self._elo_bounds = (int(elo_min), int(elo_max))
        self._hide_tooltip()

    # ------------------------------------------------------------------
    # State / actions
    # ------------------------------------------------------------------

    def _validate_numeric(self, proposed: str) -> bool:
        if proposed == "":
            return True
        return len(proposed) <= 6 and proposed.isascii() and proposed.isdigit()

    def _on_entry_return(self, event=None):
        self._on_apply()
        return "break"

    def _on_unlimited_toggle(self) -> None:
        self._update_elo_entry_state()
        self._set_status("", "info")

    def _update_elo_entry_state(self) -> None:
        entry = self.entries.get("ai_elo")
        if entry is None:
            return
        entry.config(state="disabled" if bool(self.var_unlimited.get()) else "normal")

    def _set_status(self, text: str, tone: str = "info") -> None:
        colors = {"info": MUTED, "success": SUCCESS, "error": WARN}
        self.lbl_status.config(text=text, fg=colors.get(tone, MUTED))

    def _show_field_error(self, key: str, message: str) -> None:
        self._set_status(message, "error")
        entry = self.entries.get(key)
        if entry is not None:
            try:
                entry.focus_set()
                entry.selection_range(0, tk.END)
            except tk.TclError:
                pass

    def _collect(self) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[str, str]]]:
        values: Dict[str, Any] = {"ai_unlimited": bool(self.var_unlimited.get())}
        for spec in SETTINGS:
            if spec.kind == "bool":
                continue
            raw = self.vars[spec.key].get().strip()
            try:
                number = int(raw)
            except (TypeError, ValueError):
                return None, (spec.key, f"{spec.label} 必须是整数")
            if spec.minimum is not None and number < spec.minimum:
                return None, (
                    spec.key,
                    f"{spec.label} 需在 {spec.minimum}–{spec.maximum}{spec.unit}",
                )
            if spec.maximum is not None and number > spec.maximum:
                return None, (
                    spec.key,
                    f"{spec.label} 需在 {spec.minimum}–{spec.maximum}{spec.unit}",
                )
            values[spec.key] = number
        return values, None

    def _on_apply(self):
        values, error = self._collect()
        if error is not None:
            self._show_field_error(*error)
            return "break"
        normalized = normalize_engine_settings(values)
        if self.on_apply is None:
            self.current = normalized
            self._set_status("已应用", "success")
            return "break"
        try:
            result = self.on_apply(normalized)
        except Exception as exc:  # keep the panel usable on unexpected errors
            self._set_status(f"应用失败：{exc}", "error")
            return "break"
        ok = True
        message = "已应用并保存"
        if isinstance(result, tuple) and len(result) == 2:
            ok = bool(result[0])
            message = str(result[1])
        elif isinstance(result, str):
            message = result
        self.current = normalized
        self._set_status(message, "success" if ok else "error")
        return "break"

    def _on_reset(self) -> None:
        for key, var in self.vars.items():
            var.set(str(DEFAULTS[key]))
        self.var_unlimited.set(bool(DEFAULTS["ai_unlimited"]))
        self._update_elo_entry_state()
        self._set_status("已填入默认值，点击“应用”生效", "info")

    # ------------------------------------------------------------------
    # Visibility / placement
    # ------------------------------------------------------------------

    def show(self, settings: Optional[Dict[str, Any]] = None) -> None:
        if settings is not None:
            self.current = normalize_engine_settings(settings)
        for key, var in self.vars.items():
            var.set(str(self.current[key]))
        self.var_unlimited.set(bool(self.current["ai_unlimited"]))
        self._update_elo_entry_state()
        self._set_status("", "info")
        self._hide_tooltip()
        if not self._placed:
            self._place_near_parent()
            self._placed = True
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.update_idletasks()
        self._shown = True
        try:
            self.focus_set()
        except tk.TclError:
            pass

    def hide(self) -> None:
        self._hide_tooltip()
        self._shown = False
        try:
            self.withdraw()
        except tk.TclError:
            pass
        if self.on_close is not None:
            self.on_close()

    def is_visible(self) -> bool:
        try:
            return bool(self._shown and self.winfo_exists())
        except tk.TclError:
            return False

    def _on_escape(self, event=None):
        self.hide()
        return "break"

    def _place_near_parent(self) -> None:
        try:
            self.update_idletasks()
            x = self.parent.winfo_rootx() + self.parent.winfo_width() + 14
            y = self.parent.winfo_rooty()
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            if x + PANEL_WIDTH > screen_w - 8:
                x = self.parent.winfo_rootx() - PANEL_WIDTH - 14
            if x < 8:
                x = max(8, (screen_w - PANEL_WIDTH) // 2)
            if y + self._panel_height > screen_h - 8:
                y = max(8, screen_h - self._panel_height - 8)
            if y < 8:
                y = 8
            self.geometry(f"{PANEL_WIDTH}x{self._panel_height}+{int(x)}+{int(y)}")
        except tk.TclError:
            self.geometry(f"{PANEL_WIDTH}x{self._panel_height}")

    def _start_drag(self, event) -> None:
        try:
            self._drag_offset = (
                event.x_root - self.winfo_x(),
                event.y_root - self.winfo_y(),
            )
        except tk.TclError:
            self._drag_offset = None

    def _on_drag(self, event) -> None:
        if self._drag_offset is None:
            return
        try:
            x = event.x_root - self._drag_offset[0]
            y = event.y_root - self._drag_offset[1]
            self.geometry(f"+{int(x)}+{int(y)}")
        except tk.TclError:
            pass
