"""Floating AI commentary panel (OpenAI-compatible LLM)."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from typing import Any, Callable, Dict, List, Optional

import config
from core.llm_assist import (
    LLMError,
    LLMStopped,
    build_followup_messages,
    build_position_messages,
    build_summary_messages,
    chat_completion,
)
from core.llm_config import (
    CONTEXT_STEPS_MAX,
    CONTEXT_STEPS_MIN,
    DEFAULTS,
    get_llm_config_path,
    load_llm_config,
    save_llm_config,
)
from ui.markdown_render import configure_markdown_tags, render_markdown


BG = "#101a2a"
FG = config.COLOR_STATUS_TEXT
MUTED = "#acbdd1"
ACCENT = "#5eead4"
WARNING = config.COLOR_STATUS_WARNING
EDIT_BG = "#19283c"
BORDER = "#334963"

PLACEHOLDER_TEXT = """## 暂无 AI 输出

- 填写并修改 API 配置后，自动点评会在新的 Stockfish 分析到达时生成一页点评。
- 也可点「分析当前局面」手动请求；对局结束后点「总结全局棋谱」做完整复盘。
- 每次 AI 输出占用一页，用下方「◀ 上页」「下页 ▶」翻页；「清空」会删除所有页。
- AI 回复以流式输出实时显示；生成过程中可点「停止」结束本次请求（已收到的内容会保留）。
- AI 回复中的 Markdown（标题、粗体、列表、表格、代码块等）会自动渲染。
- 在下方「问 AI」输入问题并发送，提问与回答会保留在当前页；同一页的问答会作为上下文，不同页之间互不影响。
- 勾选「关闭思考」后，请求体会附加 `reasoning_effort: "none"`（需要服务端支持）。
- API 配置自动保存到程序目录下的 `.config.ini`（API Key 为明文，请注意本机安全）。
"""


class LLMPanel(tk.Toplevel):
    """A side panel that talks to an OpenAI-compatible chat API."""

    PANEL_WIDTH = 456

    def __init__(
        self,
        parent,
        context_provider: Callable[[], Dict[str, Any]],
        on_visibility_change: Optional[Callable[[bool], None]] = None,
    ):
        super().__init__(parent)
        self.parent = parent
        self.context_provider = context_provider
        self.on_visibility_change = on_visibility_change
        self.title("Chess Assistant — AI 棋局点评")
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
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.bind("<Escape>", self._on_escape)
        self._visible = False
        self._panel_height = 684
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._request_seq = 0
        self._busy = False
        self._current_request_id: Optional[int] = None
        self._current_request_info: Optional[Dict[str, Any]] = None
        self._pending_auto = False
        self._last_auto_signature: Optional[tuple] = None
        self._save_job: Optional[str] = None
        self._config_path = get_llm_config_path()
        try:
            loaded_config = load_llm_config(self._config_path)
        except Exception:
            loaded_config = dict(DEFAULTS)
        self._config_touched = (
            self._config_path.exists()
            and any(loaded_config[k] != DEFAULTS[k] for k in ("base_url", "model", "api_key", "proxy"))
            and bool(str(loaded_config.get("base_url", "")).strip())
            and bool(str(loaded_config.get("model", "")).strip())
        )

        # Each successful (or failed) AI output is one page.
        self.pages: List[Dict[str, Any]] = []
        self._page_index = -1

        self.var_base_url = tk.StringVar(
            value=str(loaded_config.get("base_url", DEFAULTS["base_url"]))
        )
        self.var_api_key = tk.StringVar(
            value=str(loaded_config.get("api_key", DEFAULTS["api_key"]))
        )
        self.var_model = tk.StringVar(
            value=str(loaded_config.get("model", DEFAULTS["model"]))
        )
        self.var_proxy = tk.StringVar(
            value=str(loaded_config.get("proxy", DEFAULTS["proxy"]))
        )
        self.var_auto = tk.BooleanVar(value=bool(loaded_config.get("auto", True)))
        self.var_disable_thinking = tk.BooleanVar(
            value=bool(loaded_config.get("disable_thinking", False))
        )
        self.var_context_before = tk.StringVar(
            value=str(
                loaded_config.get(
                    "context_before", DEFAULTS["context_before"]
                )
            )
        )
        self.var_context_after = tk.StringVar(
            value=str(
                loaded_config.get(
                    "context_after", DEFAULTS["context_after"]
                )
            )
        )
        self.var_question = tk.StringVar(value="")
        self.var_status = tk.StringVar(value="就绪：请先填写并核对 API 配置")
        self.var_page_info = tk.StringVar(value="0 / 0")

        self._build_ui()
        for var in (
            self.var_base_url,
            self.var_api_key,
            self.var_model,
            self.var_proxy,
            self.var_auto,
            self.var_disable_thinking,
        ):
            var.trace_add("write", self._on_config_changed)
        for var in (self.var_context_before, self.var_context_after):
            var.trace_add("write", self._on_context_steps_changed)
        for spin in (self.spin_context_before, self.spin_context_after):
            spin.bind("<FocusOut>", self._normalize_steps)
            spin.bind("<Return>", self._normalize_steps)
        self.withdraw()
        self._poll_results()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            header,
            text="AI 棋局点评",
            font=("Segoe UI", 12, "bold"),
            fg=FG,
            bg=BG,
        ).pack(side=tk.LEFT)
        tk.Button(
            header,
            text="收起",
            command=self.hide,
            font=("Segoe UI", 8),
            fg=FG,
            bg="#3f3f46",
            activebackground="#52525b",
            activeforeground=FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=8,
            pady=1,
            cursor="hand2",
            takefocus=0,
        ).pack(side=tk.RIGHT)

        tk.Label(
            self,
            text="OpenAI 兼容 API · 配置自动保存到程序目录 .config.ini",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(fill=tk.X, padx=12, pady=(0, 6))

        cfg = tk.Frame(self, bg=BG)
        cfg.pack(fill=tk.X, padx=12, pady=(0, 6))
        cfg.columnconfigure(1, weight=1)
        self._add_field(cfg, 0, "Base URL", self.var_base_url, show=None)
        self._add_field(cfg, 1, "API Key", self.var_api_key, show="*")
        self._add_field(cfg, 2, "Model", self.var_model, show=None)
        self._add_field(cfg, 3, "代理(可选)", self.var_proxy, show=None)

        ctx_row = tk.Frame(self, bg=BG)
        ctx_row.pack(fill=tk.X, padx=12, pady=(0, 2))
        tk.Label(
            ctx_row,
            text="AI 上下文：前",
            font=("Segoe UI", 8),
            fg=FG,
            bg=BG,
        ).pack(side=tk.LEFT)
        self.spin_context_before = self._make_spinbox(
            ctx_row, self.var_context_before
        )
        self.spin_context_before.pack(side=tk.LEFT, padx=(0, 3))
        tk.Label(
            ctx_row,
            text="步   复盘后",
            font=("Segoe UI", 8),
            fg=FG,
            bg=BG,
        ).pack(side=tk.LEFT)
        self.spin_context_after = self._make_spinbox(
            ctx_row, self.var_context_after
        )
        self.spin_context_after.pack(side=tk.LEFT, padx=(0, 3))
        tk.Label(
            ctx_row,
            text="步",
            font=("Segoe UI", 8),
            fg=FG,
            bg=BG,
        ).pack(side=tk.LEFT)
        tk.Label(
            self,
            text="前=对弈/沙盒最近步数、复盘选中步之前；后=复盘选中步之后（每步一着，0–30）",
            font=("Segoe UI", 7),
            fg=MUTED,
            bg=BG,
            anchor="w",
            justify=tk.LEFT,
            wraplength=404,
        ).pack(fill=tk.X, padx=12, pady=(0, 4))

        self._make_button(ctx_row, "预览发送内容", self._preview_context).pack(side=tk.RIGHT)
        actions = tk.Frame(self, bg=BG)
        actions.pack(fill=tk.X, padx=12, pady=(0, 4))
        self.chk_auto = self._make_check(
            actions, "自动点评", self.var_auto, self._on_auto_toggle
        )
        self.chk_auto.pack(side=tk.LEFT, padx=(0, 3))
        self.chk_disable_thinking = self._make_check(
            actions, "关闭思考", self.var_disable_thinking, None
        )
        self.chk_disable_thinking.pack(side=tk.LEFT, padx=(0, 3))
        self.btn_analyze = self._make_button(
            actions, "分析当前局面", self._on_manual_analyze
        )
        self.btn_analyze.pack(side=tk.LEFT, padx=(0, 2))
        self.btn_summary = self._make_button(
            actions, "总结全局棋谱", self._on_summary
        )
        self.btn_summary.pack(side=tk.LEFT)

        self.lbl_status = tk.Label(
            self,
            textvariable=self.var_status,
            font=("Segoe UI", 8),
            fg=ACCENT,
            bg=BG,
            anchor="w",
        )
        self.lbl_status.pack(fill=tk.X, padx=12, pady=(0, 4))

        text_frame = tk.Frame(self, bg=BG)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 5))
        self.txt = tk.Text(
            text_frame,
            bg="#111827",
            fg=FG,
            insertbackground=FG,
            selectbackground="#334155",
            wrap="word",
            height=2,
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=8,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            state="disabled",
        )
        scroll = tk.Scrollbar(text_frame, command=self.txt.yview)
        self.txt.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        configure_markdown_tags(self.txt, FG, MUTED, ACCENT)
        self.txt.tag_configure(
            "page_header",
            foreground=ACCENT,
            font=("Microsoft YaHei UI", 9, "bold"),
            spacing3=5,
        )
        self.txt.tag_configure(
            "page_error",
            foreground="#fca5a5",
            font=("Microsoft YaHei UI", 9),
        )
        self.txt.tag_configure(
            "turn_label",
            foreground="#facc15",
            font=("Microsoft YaHei UI", 9, "bold"),
            spacing1=3,
        )
        self.txt.tag_configure(
            "stream_hint",
            foreground=MUTED,
            font=("Microsoft YaHei UI", 9),
            spacing1=2,
        )

        ask = tk.Frame(self, bg=BG)
        ask.pack(fill=tk.X, padx=12, pady=(0, 4))
        tk.Label(
            ask,
            text="问 AI",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
        ).pack(side=tk.LEFT, padx=(0, 5))
        self.entry_question = tk.Entry(
            ask,
            textvariable=self.var_question,
            font=("Microsoft YaHei UI", 9),
            bg=EDIT_BG,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        self.entry_question.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), ipady=3)
        self.entry_question.bind("<Return>", self._on_send_question)
        self.btn_ask = self._make_button(ask, "发送", self._on_send_question)
        self.btn_ask.pack(side=tk.RIGHT)

        nav = tk.Frame(self, bg=BG)
        nav.pack(fill=tk.X, padx=12, pady=(0, 8))
        self.btn_prev = self._make_button(nav, "◀ 上页", self._show_prev_page)
        self.btn_prev.pack(side=tk.LEFT)
        self.lbl_page_info = tk.Label(
            nav,
            textvariable=self.var_page_info,
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
            width=7,
        )
        self.lbl_page_info.pack(side=tk.LEFT, padx=4)
        self.btn_next = self._make_button(nav, "下页 ▶", self._show_next_page)
        self.btn_next.pack(side=tk.LEFT)
        self.btn_clear = self._make_button(nav, "清空", self._clear_pages)
        self.btn_clear.pack(side=tk.RIGHT)
        self.btn_stop = self._make_button(nav, "停止", self._stop_request)
        self.btn_stop.configure(activebackground="#7f1d1d")
        self.btn_stop.pack(side=tk.RIGHT, padx=(0, 6))

        self._render_display()

    def _add_field(
        self,
        parent,
        row: int,
        label: str,
        variable: tk.StringVar,
        show: Optional[str],
    ) -> tk.Entry:
        tk.Label(
            parent,
            text=label,
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=BG,
            anchor="w",
            width=10,
        ).grid(row=row, column=0, sticky="w", pady=2)
        entry = tk.Entry(
            parent,
            textvariable=variable,
            show=show or "",
            font=("Segoe UI", 9),
            bg=EDIT_BG,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        entry.grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=2, ipady=2)
        return entry

    @staticmethod
    def _make_spinbox(parent, variable: tk.StringVar) -> tk.Spinbox:
        return tk.Spinbox(
            parent,
            from_=CONTEXT_STEPS_MIN,
            to=CONTEXT_STEPS_MAX,
            increment=1,
            width=3,
            textvariable=variable,
            font=("Segoe UI", 8),
            bg=EDIT_BG,
            fg=FG,
            insertbackground=FG,
            buttonbackground="#3f3f46",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            justify="center",
        )

    @staticmethod
    def _make_button(parent, text: str, command) -> tk.Button:
        primary = text in {"分析当前局面", "全流程分析", "发送", "下一步 ▶"}
        return tk.Button(
            parent, text=text, command=command, font=("Microsoft YaHei UI", 8),
            bg="#126966" if primary else "#28394f", fg="#f1f5f9",
            activebackground="#0f857d" if primary else "#385572",
            activeforeground="white", disabledforeground="#92a3b8",
            relief="flat", bd=0, highlightthickness=0,
            padx=6, pady=3, cursor="hand2", takefocus=0,
        )

    @staticmethod
    def _make_check(parent, text: str, variable: tk.BooleanVar, command) -> tk.Checkbutton:
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            command=command,
            font=("Segoe UI", 8),
            fg=FG,
            bg=BG,
            activebackground=BG,
            activeforeground=FG,
            selectcolor="#3f3f46",
            highlightthickness=0,
            bd=0,
            padx=1,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )

    # ------------------------------------------------------------------
    # Show / hide / placement
    # ------------------------------------------------------------------
    def is_visible(self) -> bool:
        return bool(self._visible)

    def show(self) -> None:
        self._visible = True
        try:
            self._panel_height = min(
                max(int(self.parent.winfo_height()) + 92, 716),
                max(500, self.winfo_screenheight() - 100),
            )
        except tk.TclError:
            pass
        self._ensure_space_left()
        self.reposition_left_of_main()
        self.deiconify()
        self.lift()
        try:
            self._render_display(scroll_to_bottom=self._busy)
        except tk.TclError:
            pass
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        if self.on_visibility_change:
            self.on_visibility_change(True)
        # Keep the keyboard focus on the overlay so R/M/T/F/arrow shortcuts
        # continue to work immediately after opening the panel.
        try:
            self.after(60, self.parent.focus_set)
        except tk.TclError:
            pass
        self.after(80, self._maybe_auto_analyze)

    def _ensure_space_left(self) -> None:
        """Shift the main overlay right when needed so the panel fits left."""
        try:
            main_x = int(self.parent.winfo_rootx())
            main_y = int(self.parent.winfo_rooty())
            parent_width = int(self.parent.winfo_width())
            parent_height = int(self.parent.winfo_height())
            screen_w = int(self.winfo_screenwidth())
        except tk.TclError:
            return
        needed_x = self.PANEL_WIDTH + 24
        if main_x >= needed_x:
            return
        if needed_x + parent_width > screen_w:
            return
        try:
            self.parent.win_x = needed_x
            self.parent.win_y = main_y
            self.parent.geometry(
                f"{parent_width}x{parent_height}+{needed_x}+{main_y}"
            )
            self.parent.update_idletasks()
        except Exception:
            pass

    def hide(self) -> None:
        self._visible = False
        try:
            self.withdraw()
        except tk.TclError:
            pass
        self.save_config()
        if self.on_visibility_change:
            self.on_visibility_change(False)

    def _on_escape(self, event=None):
        self.hide()
        return "break"

    def reposition_left_of_main(self) -> None:
        """Place the panel to the left of the main overlay window."""
        try:
            main_x = int(self.parent.winfo_rootx())
            main_y = int(self.parent.winfo_rooty())
            screen_w = int(self.winfo_screenwidth())
            screen_h = int(self.winfo_screenheight())
        except tk.TclError:
            return
        width = self.PANEL_WIDTH
        height = self._panel_height
        x = main_x - width - 24
        if x < 0:
            x = 0
        if x + width > screen_w:
            x = max(0, screen_w - width)
        y = max(0, min(main_y, max(0, screen_h - height - 50)))
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------
    # Context / API helpers
    # ------------------------------------------------------------------
    def _settings(self) -> tuple[str, str, str, str]:
        return (
            self.var_base_url.get().strip(),
            self.var_api_key.get().strip(),
            self.var_model.get().strip(),
            self.var_proxy.get().strip(),
        )

    def _on_config_changed(self, *_args) -> None:
        self._config_touched = True
        self._schedule_save_config()

    @staticmethod
    def _parse_context_steps(value: Any, default: int) -> int:
        try:
            number = int(str(value).strip())
        except Exception:
            return int(default)
        return max(CONTEXT_STEPS_MIN, min(CONTEXT_STEPS_MAX, number))

    def get_context_steps(self) -> tuple[int, int]:
        """Return clamped (before, after) plies for the AI context window."""
        return (
            self._parse_context_steps(
                self.var_context_before.get(), int(DEFAULTS["context_before"])
            ),
            self._parse_context_steps(
                self.var_context_after.get(), int(DEFAULTS["context_after"])
            ),
        )

    def _on_context_steps_changed(self, *_args) -> None:
        self._schedule_save_config()

    def _normalize_steps(self, event=None) -> None:
        fields = (self.var_context_before, self.var_context_after)
        for var, value in zip(fields, self.get_context_steps()):
            if var.get() != str(value):
                var.set(str(value))

    def _schedule_save_config(self) -> None:
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
        try:
            self._save_job = self.after(400, self._save_config)
        except tk.TclError:
            self._save_job = None

    def _save_config(self) -> bool:
        self._save_job = None
        context_before, context_after = self.get_context_steps()
        data = {
            "base_url": self.var_base_url.get(),
            "api_key": self.var_api_key.get(),
            "model": self.var_model.get(),
            "proxy": self.var_proxy.get(),
            "disable_thinking": bool(self.var_disable_thinking.get()),
            "auto": bool(self.var_auto.get()),
            "context_before": context_before,
            "context_after": context_after,
        }
        try:
            save_llm_config(self._config_path, data)
        except Exception as exc:
            print(f"[LLM] config save failed: {exc}")
            self._set_status("配置保存失败，请检查程序目录写权限", WARNING)
            return False
        return True

    def save_config(self) -> bool:
        """Flush pending edits immediately (called on hide / app exit)."""
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_job = None
        return self._save_config()

    def _missing_config_message(self) -> Optional[str]:
        base, _key, model, _proxy = self._settings()
        if not base:
            return "请先填写 Base URL"
        if not model:
            return "请先填写 Model"
        return None

    @staticmethod
    def _context_signature(context: Dict[str, Any]) -> tuple:
        return (
            context.get("fen"),
            context.get("engine_best_move"),
            context.get("engine_eval"),
            context.get("move_count"),
            context.get("window_mode"),
            context.get("window_current_ply"),
            context.get("window_selected_move"),
            tuple(context.get("window_before_moves") or []),
            tuple(context.get("window_after_moves") or []),
            context.get("context_before_limit"),
            context.get("context_after_limit") if context.get("is_review") else None,
        )

    def _set_status(self, text: str, color: Optional[str] = None) -> None:
        self.var_status.set(text)
        if hasattr(self, "lbl_status"):
            self.lbl_status.configure(fg=color or ACCENT)

    # ------------------------------------------------------------------
    # Paginated display
    # ------------------------------------------------------------------
    def _render_display(self, scroll_to_bottom: bool = False) -> None:
        try:
            self.txt.configure(state="normal")
            self.txt.delete("1.0", "end")
            if not self.pages:
                self.var_page_info.set("0 / 0")
                render_markdown(self.txt, PLACEHOLDER_TEXT)
            else:
                if self._page_index < 0 or self._page_index >= len(self.pages):
                    self._page_index = len(self.pages) - 1
                page = self.pages[self._page_index]
                self.var_page_info.set(f"{self._page_index + 1} / {len(self.pages)}")
                suffix = ""
                if page.get("streaming"):
                    suffix = " · 生成中…"
                elif page.get("stopped"):
                    suffix = " · 已停止"
                elif page.get("error"):
                    suffix = " · 请求失败"
                self.txt.insert(
                    "end",
                    f"第 {self._page_index + 1}/{len(self.pages)} 页 · {page['header']}{suffix}\n",
                    ("page_header",),
                )
                if page.get("error"):
                    self.txt.insert(
                        "end", (page.get("content") or "").strip() + "\n", ("page_error",)
                    )
                else:
                    page_content = page.get("content") or ""
                    if page_content.strip():
                        render_markdown(self.txt, page_content)
                    if page.get("streaming"):
                        if page_content.strip():
                            self.txt.insert("end", "▍\n", ("stream_hint",))
                        else:
                            self.txt.insert(
                                "end", "正在等待模型输出…\n", ("stream_hint",)
                            )
                    for turn in page.get("turns", []):
                        self.txt.insert(
                            "end", "\n" + "─" * 42 + "\n", ("md_hr",)
                        )
                        self.txt.insert("end", "你：\n", ("turn_label",))
                        render_markdown(self.txt, turn.get("question", ""))
                        self.txt.insert("end", "AI：\n", ("turn_label",))
                        answer = turn.get("answer") or ""
                        if answer.strip():
                            render_markdown(self.txt, answer)
                        if turn.get("streaming"):
                            if answer.strip():
                                self.txt.insert("end", "▍\n", ("stream_hint",))
                            else:
                                self.txt.insert(
                                    "end", "正在生成…\n", ("stream_hint",)
                                )
                        elif turn.get("stopped") and answer.strip():
                            self.txt.insert("end", "（已停止）\n", ("stream_hint",))
            self.txt.configure(state="disabled")
            self.txt.yview_moveto(1.0 if scroll_to_bottom else 0.0)
        except tk.TclError:
            pass
        self._update_nav_buttons()

    def _update_nav_buttons(self) -> None:
        count = len(self.pages)
        has_pages = count > 0
        try:
            self.btn_prev.configure(
                state="normal" if has_pages and self._page_index > 0 else "disabled"
            )
            self.btn_next.configure(
                state="normal" if has_pages and self._page_index < count - 1 else "disabled"
            )
            self.btn_clear.configure(state="normal" if has_pages else "disabled")
            if hasattr(self, "btn_stop"):
                self.btn_stop.configure(state="normal" if self._busy else "disabled")
            current_ok = (
                has_pages
                and 0 <= self._page_index < count
                and not self.pages[self._page_index].get("error")
            )
            if hasattr(self, "btn_ask"):
                self.btn_ask.configure(state="normal" if current_ok else "disabled")
            if not has_pages:
                self.var_page_info.set("0 / 0")
        except tk.TclError:
            pass

    def _add_page(
        self,
        kind: str,
        content: str,
        meta: Dict[str, Any],
        error: bool = False,
        messages: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        page_messages = [dict(message) for message in (messages or [])]
        if page_messages and not error:
            page_messages.append({"role": "assistant", "content": content})
        self.pages.append(
            {
                "kind": kind,
                "header": self._page_header_text(kind, meta),
                "content": content,
                "meta": meta,
                "error": error,
                "messages": page_messages,
                "turns": [],
                "streaming": False,
                "stopped": False,
            }
        )
        self._page_index = len(self.pages) - 1
        self._render_display()

    @staticmethod
    def _page_header_text(kind: str, meta: Dict[str, Any]) -> str:
        if kind == "summary":
            return f"全局总结 · 共 {meta.get('move_count', 0)} 步"
        side = meta.get("side_to_move", "")
        return f"局面点评 · {meta.get('move_count', 0)} 步 · {side}走"

    def _create_streaming_page(
        self,
        kind: str,
        meta: Dict[str, Any],
        messages: List[Dict[str, str]],
        request_id: int,
    ) -> int:
        self.pages.append(
            {
                "kind": kind,
                "header": self._page_header_text(kind, meta),
                "content": "",
                "meta": meta,
                "error": False,
                "messages": [dict(message) for message in messages],
                "turns": [],
                "streaming": True,
                "stopped": False,
                "request_id": request_id,
            }
        )
        self._page_index = len(self.pages) - 1
        return self._page_index

    def _show_prev_page(self) -> None:
        if self._page_index > 0:
            self._page_index -= 1
            self._render_display()

    def _show_next_page(self) -> None:
        if self._page_index < len(self.pages) - 1:
            self._page_index += 1
            self._render_display()

    def _clear_pages(self) -> None:
        info = self._current_request_info or {}
        stop_event = info.get("stop_event")
        if stop_event is not None:
            stop_event.set()
        self.pages.clear()
        self._page_index = -1
        self._pending_auto = False
        self._last_auto_signature = None
        self.var_question.set("")
        # Ignore a response that is already in flight so it cannot repopulate
        # the pages after the user pressed Clear.
        self._current_request_id = None
        self._busy = False
        self._current_request_info = None
        self._set_status("已清空 AI 输出", MUTED)
        self._render_display()

    def _on_send_question(self, event=None):
        """Ask a follow-up question inside the currently displayed page."""
        if self._busy:
            self._set_status("已有请求进行中，请稍候…", WARNING)
            return "break"
        if not self.pages or not (0 <= self._page_index < len(self.pages)):
            self._set_status(
                "还没有可提问的 AI 页面，请先分析当前局面或总结全局", MUTED
            )
            return "break"
        page = self.pages[self._page_index]
        if page.get("error"):
            self._set_status("当前页是请求错误信息，无法继续提问", WARNING)
            return "break"
        question = self.var_question.get().strip()
        if not question:
            self._set_status("请输入要问 AI 的问题", MUTED)
            return "break"
        self._config_touched = True
        missing = self._missing_config_message()
        if missing:
            self._set_status(missing, WARNING)
            return "break"
        history = page.get("messages") or []
        if not history:
            self._set_status("当前页没有可继续的对话上下文", WARNING)
            return "break"
        messages = build_followup_messages(history, question)
        # Clear the input while the request is in flight; restore it on error.
        self.var_question.set("")
        if not self._start_request(
            "followup",
            messages,
            {"question": question},
            page_index=self._page_index,
        ):
            if not self.var_question.get().strip():
                self.var_question.set(question)
        return "break"

    # ------------------------------------------------------------------
    # Requesting
    # ------------------------------------------------------------------
    def _on_auto_toggle(self) -> None:
        if self.var_auto.get():
            self._last_auto_signature = None
            self._maybe_auto_analyze()
        else:
            self._pending_auto = False

    def notify_analysis_updated(self) -> None:
        """Called on the Tk main thread after a new Stockfish result."""
        if not self.is_visible() or not self.var_auto.get():
            return
        self._maybe_auto_analyze()

    def _maybe_auto_analyze(self) -> None:
        if not self.is_visible() or not self.var_auto.get():
            return
        if self._busy:
            self._pending_auto = True
            return
        if not self._config_touched:
            self._set_status("请先填写 API 配置（自动点评已开启）", MUTED)
            return
        missing = self._missing_config_message()
        if missing:
            self._set_status(missing, WARNING)
            return
        try:
            context = self.context_provider()
        except Exception as exc:
            self._set_status(f"无法读取当前局面：{exc}", WARNING)
            return
        if not context:
            return
        if context.get("is_sandbox"):
            # Auto commentary is intended for normal games; sandbox positions
            # can still be requested with the manual button.
            return
        if context.get("is_review"):
            # Review browsing can jump through many positions; only request
            # AI commentary on demand there, not for every single step.
            return
        if context.get("game_over"):
            self._set_status("对局已结束，可点击「总结全局棋谱」", MUTED)
            return
        if not context.get("engine_best_move"):
            self._set_status("等待 Stockfish 完成当前局面分析…", MUTED)
            return
        signature = self._context_signature(context)
        if signature == self._last_auto_signature:
            return
        if self._start_position_request(context, mark_auto=True):
            self._last_auto_signature = signature

    def _preview_context(self):
        """Read only the prompt; never call the network or append a chat page."""
        self._normalize_steps()
        messages = build_position_messages(self.context_provider())
        dialog = tk.Toplevel(self)
        dialog.title("局面点评预览 · 仅本地，未发送")
        dialog.transient(self)
        dialog.configure(bg=BG)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        self._make_button(dialog, "关闭预览", dialog.destroy).pack(side=tk.BOTTOM, pady=8)
        scroll = tk.Scrollbar(dialog)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        body = tk.Text(dialog, width=64, height=24, wrap="char", font=("Microsoft YaHei UI", 9),
                       bg=BG, fg=FG, padx=14, pady=12, relief="flat", yscrollcommand=scroll.set)
        scroll.configure(command=body.yview)
        body.pack(fill=tk.BOTH, expand=True)
        body.insert("1.0", "\n\n".join(item["content"] for item in messages))
        body.configure(state="disabled")
        body.focus_set()

    def _on_manual_analyze(self) -> None:
        self._normalize_steps()
        self._config_touched = True
        if self._busy:
            self._set_status("已有请求进行中，请稍候…", WARNING)
            return
        missing = self._missing_config_message()
        if missing:
            self._set_status(missing, WARNING)
            return
        try:
            context = self.context_provider()
        except Exception as exc:
            self._set_status(f"无法读取当前局面：{exc}", WARNING)
            return
        if not context:
            self._set_status("当前没有可分析的局面", WARNING)
            return
        if not (context.get("is_review") or context.get("is_sandbox")
                or context.get("game_over") or context.get("engine_best_move")):
            self._set_status("等待 Stockfish 完成当前局面分析，请稍后再试", MUTED)
            return
        if self._start_position_request(context, mark_auto=True):
            self._last_auto_signature = self._context_signature(context)

    def _start_position_request(
        self, context: Dict[str, Any], mark_auto: bool
    ) -> bool:
        messages = build_position_messages(context)
        meta = {
            "move_count": context.get("move_count", 0),
            "side_to_move": context.get("side_to_move", ""),
            "fen": context.get("fen", ""),
        }
        return self._start_request("position", messages, meta)

    def _on_summary(self) -> None:
        self._config_touched = True
        if self._busy:
            self._set_status("已有请求进行中，请稍候…", WARNING)
            return
        missing = self._missing_config_message()
        if missing:
            self._set_status(missing, WARNING)
            return
        try:
            context = self.context_provider()
        except Exception as exc:
            self._set_status(f"无法读取当前棋谱：{exc}", WARNING)
            return
        if not context:
            self._set_status("当前没有可总结的棋谱", WARNING)
            return
        if not context.get("move_count"):
            self._set_status("还没有棋谱可供总结", WARNING)
            return
        messages = build_summary_messages(context)
        meta = {
            "move_count": context.get("move_count", 0),
            "fen": context.get("fen", ""),
        }
        self._start_request("summary", messages, meta)

    def _stop_request(self) -> None:
        """Stop the in-flight generation immediately (best effort at socket level)."""
        if not self._busy:
            return
        info = self._current_request_info or {}
        stop_event = info.get("stop_event")
        if stop_event is not None:
            stop_event.set()
        self._busy = False
        self._current_request_id = None
        self._current_request_info = None
        self._pending_auto = False
        restored_question = self._finalize_stopped(info)
        self._set_status(
            "已手动停止，问题已保留" if restored_question else "已手动停止生成",
            MUTED,
        )
        self._update_nav_buttons()
        self._render_display(scroll_to_bottom=True)

    def _finalize_stopped(self, info: Dict[str, Any]) -> bool:
        """Keep the partial output of a page/turn after pressing Stop."""
        kind = info.get("kind", "position")
        page_index = info.get("page_index")
        page = (
            self.pages[page_index]
            if isinstance(page_index, int) and 0 <= page_index < len(self.pages)
            else None
        )
        restored_question = False
        if kind == "followup":
            if page is None:
                return False
            turn_index = info.get("turn_index")
            turns = page.get("turns", [])
            if not isinstance(turn_index, int) or not (0 <= turn_index < len(turns)):
                return False
            turn = turns[turn_index]
            partial = (turn.get("answer") or "").strip()
            turn["streaming"] = False
            if partial:
                turn["stopped"] = True
                page.setdefault("messages", []).extend(
                    [
                        {"role": "user", "content": info.get("meta", {}).get("question", "")},
                        {"role": "assistant", "content": partial},
                    ]
                )
            else:
                turns.pop(turn_index)
                question = info.get("meta", {}).get("question", "")
                if not self.var_question.get().strip():
                    self.var_question.set(question)
                restored_question = True
        else:
            if page is None or not page.get("streaming"):
                return False
            page["streaming"] = False
            page["stopped"] = True
            partial = (page.get("content") or "").strip()
            if partial:
                page.setdefault("messages", []).append(
                    {"role": "assistant", "content": partial}
                )
            else:
                page["content"] = "（已手动停止，未收到内容）"
        return restored_question

    def _start_request(
        self,
        kind: str,
        messages: list[dict[str, str]],
        meta: Dict[str, Any],
        page_index: Optional[int] = None,
    ) -> bool:
        missing = self._missing_config_message()
        if missing:
            self._set_status(missing, WARNING)
            return False
        base, key, model, proxy = self._settings()
        disable_thinking = bool(self.var_disable_thinking.get())
        self._request_seq += 1
        request_id = self._request_seq
        stop_event = threading.Event()
        info: Dict[str, Any] = {
            "kind": kind,
            "messages": [dict(message) for message in messages],
            "meta": dict(meta),
            "page_index": page_index,
            "stop_event": stop_event,
            "request_id": request_id,
        }
        if kind == "followup":
            if not (
                isinstance(page_index, int)
                and 0 <= page_index < len(self.pages)
            ):
                self._set_status("原页面已被清空，无法继续提问", MUTED)
                return False
            page = self.pages[page_index]
            page.setdefault("turns", []).append(
                {
                    "question": meta.get("question", ""),
                    "answer": "",
                    "streaming": True,
                    "stopped": False,
                    "request_id": request_id,
                }
            )
            info["turn_index"] = len(page["turns"]) - 1
        else:
            info["page_index"] = self._create_streaming_page(
                kind, meta, messages, request_id
            )
        self._busy = True
        self._current_request_id = request_id
        self._current_request_info = info
        if kind == "summary":
            status_text = "正在请求全局总结…"
        elif kind == "followup":
            status_text = "正在请求 AI 回答…"
        else:
            status_text = "正在请求当前局面点评…"
        self._set_status(status_text, ACCENT)
        self._update_nav_buttons()
        self._render_display(scroll_to_bottom=(kind == "followup"))
        worker = threading.Thread(
            target=self._request_worker,
            args=(
                request_id,
                messages,
                base,
                key,
                model,
                proxy,
                disable_thinking,
                stop_event,
            ),
            daemon=True,
        )
        worker.start()
        return True

    def _request_worker(
        self,
        request_id: int,
        messages: list[dict[str, str]],
        base: str,
        key: str,
        model: str,
        proxy: str,
        disable_thinking: bool,
        stop_event: threading.Event,
    ) -> None:
        def on_chunk(text: str) -> None:
            if text:
                self._queue.put(("chunk", request_id, text))

        try:
            content = chat_completion(
                base,
                key,
                model,
                messages,
                proxy=proxy or None,
                timeout=None,
                disable_thinking=disable_thinking,
                stream=True,
                on_chunk=on_chunk,
                stop_event=stop_event,
            )
            self._queue.put(("ok", request_id, content, ""))
        except LLMStopped:
            return
        except LLMError as exc:
            self._queue.put(("error", request_id, "", str(exc)))
        except Exception as exc:
            self._queue.put(("error", request_id, "", f"请求失败：{exc}"))

    def _poll_results(self) -> None:
        display_dirty = False
        try:
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if self._handle_event(item):
                    display_dirty = True
        except Exception as exc:
            print(f"[LLM] result handling error: {exc}")
        if display_dirty and self.is_visible():
            try:
                self._render_display(scroll_to_bottom=True)
            except Exception as exc:
                print(f"[LLM] streaming render error: {exc}")
        try:
            self.after(60, self._poll_results)
        except tk.TclError:
            pass

    def _handle_event(self, item: tuple) -> bool:
        if not item or len(item) < 2:
            return False
        event = item[0]
        request_id = item[1]
        if request_id != self._current_request_id:
            return False
        info = self._current_request_info or {}
        if event == "chunk":
            text = item[2] if len(item) > 2 else ""
            if not text:
                return False
            page_index = info.get("page_index")
            if not (
                isinstance(page_index, int)
                and 0 <= page_index < len(self.pages)
            ):
                return False
            page = self.pages[page_index]
            if info.get("kind") == "followup":
                turn_index = info.get("turn_index")
                turns = page.get("turns", [])
                if not isinstance(turn_index, int) or not (0 <= turn_index < len(turns)):
                    return False
                turns[turn_index]["answer"] = (
                    turns[turn_index].get("answer", "") + text
                )
            else:
                page["content"] = (page.get("content") or "") + text
            return page_index == self._page_index
        if event in ("ok", "error"):
            content = item[2] if len(item) > 2 else ""
            error = item[3] if len(item) > 3 else ""
            self._finish_request(event, content, error)
            return True
        return False

    def _finish_request(self, status: str, content: str, error: str) -> None:
        info = self._current_request_info or {}
        self._busy = False
        self._current_request_id = None
        self._current_request_info = None
        kind = info.get("kind", "position")
        meta = info.get("meta", {})
        question = meta.get("question", "")
        page_index = info.get("page_index")
        page = (
            self.pages[page_index]
            if isinstance(page_index, int) and 0 <= page_index < len(self.pages)
            else None
        )
        if kind == "followup":
            if status == "ok":
                if page is not None:
                    turn_index = info.get("turn_index")
                    turns = page.get("turns", [])
                    if isinstance(turn_index, int) and 0 <= turn_index < len(turns):
                        turn = turns[turn_index]
                        turn["answer"] = content
                        turn["streaming"] = False
                        turn["stopped"] = False
                        history = page.setdefault("messages", [])
                        history.append({"role": "user", "content": question})
                        history.append({"role": "assistant", "content": content})
                        self._set_status("AI 回答已更新", ACCENT)
                    else:
                        self._set_status("原回答位置已失效，回答已忽略", MUTED)
                else:
                    self._set_status("原页面已被清空，回答已忽略", MUTED)
            else:
                if page is not None:
                    turn_index = info.get("turn_index")
                    turns = page.get("turns", [])
                    if (
                        isinstance(turn_index, int)
                        and 0 <= turn_index < len(turns)
                        and turns[turn_index].get("streaming")
                    ):
                        turns.pop(turn_index)
                if not self.var_question.get().strip():
                    self.var_question.set(question)
                short_error = " ".join(str(error).split())
                if len(short_error) > 140:
                    short_error = short_error[:137] + "..."
                self._set_status(f"AI 回答失败：{short_error}", WARNING)
        else:
            if status == "ok":
                if page is not None:
                    page["content"] = content
                    page["streaming"] = False
                    page["stopped"] = False
                    page["error"] = False
                    page["messages"] = [
                        dict(message) for message in page.get("messages", [])
                    ] + [{"role": "assistant", "content": content}]
                self._set_status(
                    "点评已更新" if kind == "position" else "全局总结已更新",
                    ACCENT,
                )
            else:
                if page is not None:
                    partial = (page.get("content") or "").strip()
                    page["streaming"] = False
                    page["stopped"] = False
                    page["error"] = True
                    err_text = str(error)
                    page["content"] = (
                        partial + "\n\n——\n[输出中断] " + err_text
                        if partial
                        else err_text
                    )
                self._set_status("请求失败，详情见当前页", WARNING)
        self._update_nav_buttons()
        if self._pending_auto and self.is_visible() and self.var_auto.get():
            self._pending_auto = False
            try:
                self.after(80, self._maybe_auto_analyze)
            except tk.TclError:
                pass
        else:
            self._pending_auto = False
