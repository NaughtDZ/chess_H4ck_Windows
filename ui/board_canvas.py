"""
Chessboard Canvas component.
Renders a high-contrast board with clearly distinguishable white and black
pieces, interactive drag-and-drop movement, AI recommendation overlays and the
two analysis layers:

* attack-risk layer  — shown while no playable piece is selected: every square
  attacked by the opponent gets a heat tint and the number of enemy attackers.
* move-gain layer    — shown while a piece of the side to move is selected:
  every legal destination gets the engine's score after that move.
"""
import math
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional, Tuple, Dict, List

import chess

import config
from core.board_state import BoardState
from core import analysis


class BoardCanvas(tk.Canvas):
    def __init__(
        self,
        parent,
        board_state: BoardState,
        on_move_callback: Callable[[Tuple[int, int], Tuple[int, int]], None],
        on_selection_change: Optional[Callable[[Optional[Tuple[int, int]]], None]] = None,
        on_board_edit: Optional[Callable[[Tuple[int, int]], None]] = None,
        on_move_hover: Optional[Callable[[Optional[Tuple[int, int]]], None]] = None,
    ):
        super().__init__(
            parent,
            bg=config.COLOR_BOARD_BG,
            highlightthickness=0,
            bd=0,
        )
        self.board_state = board_state
        self.on_move_callback = on_move_callback
        self.on_selection_change = on_selection_change
        self.on_board_edit = on_board_edit
        self.on_move_hover = on_move_hover

        # Visual state
        self.flipped: bool = False
        self.selected_square: Optional[Tuple[int, int]] = None
        self.dragged_piece: Optional[str] = None
        self.drag_start_sq: Optional[Tuple[int, int]] = None
        self.drag_current_pos: Optional[Tuple[int, int]] = None
        self.drag_start_pos: Optional[Tuple[int, int]] = None
        self.drag_moved: bool = False

        # AI Recommendation overlay
        self.ai_from_sq: Optional[str] = None
        self.ai_to_sq: Optional[str] = None

        # Per-destination engine scores for the currently selected piece.
        # Key: (fen, from_square_algebraic); value: {to_square: MoveScore}.
        self.move_scores: Dict[int, analysis.MoveScore] = {}
        self.move_scores_key: Optional[Tuple[str, str]] = None
        self.gain_layer_enabled: bool = True
        self.hover_square: Optional[Tuple[int, int]] = None
        # Sandbox-only per-color switches (set by the app from the status bar).
        self.sandbox_layers_enabled: Dict[chess.Color, bool] = {
            chess.WHITE: True,
            chess.BLACK: True,
        }
        # Coalesce the stream of <Configure> events during a live resize.
        self._resize_redraw_job: Optional[str] = None

        # Bindings
        self.bind("<Configure>", self._on_resize)
        self.bind("<Button-1>", self._on_mouse_down)
        self.bind("<B1-Motion>", self._on_mouse_drag)
        self.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.bind("<Button-3>", self._on_right_click)  # Right click to remove piece in sandbox
        self.bind("<Motion>", self._on_mouse_move)
        self.bind("<Leave>", self._on_mouse_leave)

    @property
    def square_size(self) -> float:
        """Calculate current square size based on canvas dimensions."""
        w = max(self.winfo_width(), 100)
        h = max(self.winfo_height(), 100)
        return min(w, h) / 8.0

    def _on_resize(self, event) -> None:
        """Schedule one redraw for a burst of <Configure> events."""
        if self._resize_redraw_job is None:
            self._resize_redraw_job = self.after(
                config.RESIZE_REDRAW_MS, self._run_resize_redraw
            )

    def _run_resize_redraw(self) -> None:
        self._resize_redraw_job = None
        self.redraw()

    # ------------------------------------------------------------------
    # Public visual-state API
    # ------------------------------------------------------------------

    def set_ai_recommendation(self, from_sq: Optional[str], to_sq: Optional[str]) -> None:
        """Update AI recommended move overlay."""
        self.ai_from_sq = from_sq
        self.ai_to_sq = to_sq
        self.redraw()

    def clear_ai_recommendation(self) -> None:
        """Clear AI recommendation overlay."""
        self.ai_from_sq = None
        self.ai_to_sq = None
        self.redraw()

    def set_move_scores(
        self, fen: str, from_square: str, scores: Optional[Dict[int, analysis.MoveScore]]
    ) -> None:
        """Store the completed score map for one selection and repaint."""
        self.move_scores_key = (fen, from_square)
        self.move_scores = dict(scores or {})
        self.redraw()

    def clear_move_scores(self, redraw: bool = True) -> None:
        """Drop the cached per-destination scores."""
        self.move_scores_key = None
        self.move_scores = {}
        if redraw:
            self.redraw()

    def set_gain_layer_enabled(self, enabled: bool) -> None:
        """Disable the gain layer (e.g. when Stockfish is unavailable)."""
        self.gain_layer_enabled = bool(enabled)
        self.redraw()

    def set_sandbox_layers(
        self, layers: Dict[chess.Color, bool], redraw: bool = True
    ) -> None:
        """Apply the sandbox per-color risk/gain visibility switches."""
        self.sandbox_layers_enabled = {
            chess.WHITE: bool(layers.get(chess.WHITE, True)),
            chess.BLACK: bool(layers.get(chess.BLACK, True)),
        }
        if redraw:
            self.redraw()

    def toggle_flip(self) -> bool:
        """Toggle board flip (Black on bottom vs White on bottom)."""
        self.flipped = not self.flipped
        self.redraw()
        return self.flipped

    # ------------------------------------------------------------------
    # Selection helpers
    # ------------------------------------------------------------------

    def _notify_selection(self) -> None:
        if self.on_selection_change is not None:
            self.on_selection_change(self.selected_square)

    def _notify_move_hover(self) -> None:
        if self.on_move_hover is not None:
            self.on_move_hover(self.hover_square)

    def _on_mouse_move(self, event) -> None:
        """Track the hovered square for the gain-layer detail hint."""
        try:
            square = self.get_square_from_pixel(event.x, event.y)
        except Exception:
            square = None
        if square != self.hover_square:
            self.hover_square = square
            self._notify_move_hover()
            self._draw_hover_card()

    def _on_mouse_leave(self, event=None) -> None:
        if self.hover_square is not None:
            self.hover_square = None
            self._notify_move_hover()
            self._draw_hover_card()

    def _reset_drag_state(self) -> None:
        self.dragged_piece = None
        self.drag_start_sq = None
        self.drag_current_pos = None
        self.drag_start_pos = None
        self.drag_moved = False

    def _start_drag(self, square: Tuple[int, int], piece: str, event) -> None:
        self.drag_start_sq = square
        self.dragged_piece = piece
        self.drag_start_pos = (event.x, event.y)
        self.drag_current_pos = (event.x, event.y)
        self.drag_moved = False

    def clear_selection(self) -> None:
        """Clear the selected piece (also called by the app on resets)."""
        self.selected_square = None
        self._reset_drag_state()
        self.clear_move_scores(redraw=False)
        self.redraw()
        self._notify_selection()

    def select_square(self, square: Optional[Tuple[int, int]]) -> None:
        """Programmatically select a square (used by tests / screenshots)."""
        if square is not None and self.board_state.get_piece(*square) is None:
            return
        self.selected_square = square
        self._reset_drag_state()
        self.clear_move_scores(redraw=False)
        self.redraw()
        self._notify_selection()

    # ------------------------------------------------------------------
    # Coordinate helpers
    # ------------------------------------------------------------------

    def get_square_from_pixel(self, px: int, py: int) -> Optional[Tuple[int, int]]:
        """Convert canvas pixel coordinate to (file, rank) indices 0-7."""
        sq_size = self.square_size
        if sq_size <= 0:
            return None

        file_idx = int(px // sq_size)
        grid_row = int(py // sq_size)

        if not (0 <= file_idx <= 7 and 0 <= grid_row <= 7):
            return None

        if not self.flipped:
            rank_idx = 7 - grid_row
        else:
            file_idx = 7 - file_idx
            rank_idx = grid_row

        return file_idx, rank_idx

    def get_pixel_from_square(self, file_idx: int, rank_idx: int) -> Tuple[float, float, float, float]:
        """Convert (file, rank) to square bounding box (x1, y1, x2, y2)."""
        sq_size = self.square_size
        if not self.flipped:
            col = file_idx
            row = 7 - rank_idx
        else:
            col = 7 - file_idx
            row = rank_idx

        x1 = col * sq_size
        y1 = row * sq_size
        x2 = x1 + sq_size
        y2 = y1 + sq_size
        return x1, y1, x2, y2

    # ------------------------------------------------------------------
    # Drawing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hex_to_rgb(color: str) -> Tuple[int, int, int]:
        value = color.lstrip("#")
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)

    @classmethod
    def _blend(cls, color_from: str, color_to: str, amount: float) -> str:
        """Blend two hex colors. amount=0 -> from, amount=1 -> to."""
        amount = max(0.0, min(1.0, amount))
        r1, g1, b1 = cls._hex_to_rgb(color_from)
        r2, g2, b2 = cls._hex_to_rgb(color_to)
        r = int(round(r1 + (r2 - r1) * amount))
        g = int(round(g1 + (g2 - g1) * amount))
        b = int(round(b1 + (b2 - b1) * amount))
        return f"#{r:02x}{g:02x}{b:02x}"

    @staticmethod
    def _risk_fill(base: str, risk: float) -> str:
        risk_color = BoardCanvas._blend(config.COLOR_RISK_LOW, config.COLOR_RISK_HIGH, risk)
        # Slightly stronger tint than on the old light board so the layer stays
        # readable on the dark hollow checker.
        return BoardCanvas._blend(base, risk_color, 0.28 + 0.60 * risk)

    @staticmethod
    def _gain_fill(base: str, tier: int) -> str:
        tier = max(0, min(len(config.COLOR_GAIN_TIERS) - 1, tier))
        return BoardCanvas._blend(base, config.COLOR_GAIN_TIERS[tier], 0.55)

    def _draw_piece(
        self,
        cx: float,
        cy: float,
        piece_symbol: str,
        font_size: int,
        tags=("piece",),
    ) -> None:
        """Draw a filled chess glyph with a neon outline and soft outer glow."""
        # Use the solid silhouette for both colors so the fill (white / black)
        # is clearly visible; the side is also encoded by the neon outline:
        # white pieces = neon pink, black pieces = neon blue.
        glyph = config.UNICODE_PIECES.get(
            piece_symbol.lower(), config.UNICODE_PIECES.get(piece_symbol, piece_symbol)
        )
        is_white = piece_symbol.isupper()
        fill = config.COLOR_WHITE_PIECE if is_white else config.COLOR_BLACK_PIECE
        outline = (
            config.COLOR_WHITE_PIECE_OUTLINE
            if is_white
            else config.COLOR_BLACK_PIECE_OUTLINE
        )
        glow = self._blend(config.COLOR_BOARD_BG, outline, 0.55)
        # Use a slightly larger copy of the same glyph for the neon stroke
        # instead of 16 offset copies.  The filled glyph covers the middle, so
        # the visible result is the same neon rim with only ~3 canvas items per
        # piece instead of 17.  This is the main redraw-speed optimisation.
        core_size = font_size + max(2, int(round(font_size * 0.24)))
        glow_size = font_size + max(3, int(round(font_size * 0.38)))
        self.create_text(
            cx, cy,
            text=glyph,
            font=("Segoe UI Symbol", glow_size, "normal"),
            fill=glow,
            anchor="center",
            tags=tags,
        )
        self.create_text(
            cx, cy,
            text=glyph,
            font=("Segoe UI Symbol", core_size, "normal"),
            fill=outline,
            anchor="center",
            tags=tags,
        )
        self.create_text(
            cx, cy,
            text=glyph,
            font=("Segoe UI Symbol", font_size, "normal"),
            fill=fill,
            anchor="center",
            tags=tags,
        )

    def _draw_badge_text(
        self,
        x: float,
        y: float,
        text: str,
        font,
        fill: str,
        bg: str = "#0b0f16",
        anchor: str = "se",
    ) -> None:
        """Small dark badge with one text item (2 canvas items total)."""
        try:
            font_pt = int(font[1])
        except (TypeError, IndexError, ValueError):
            font_pt = 9
        font_px = max(8, int(round(font_pt * 1.33)))
        text_w = max(
            font_px,
            int(round(sum(font_px if ord(ch) > 127 else font_px * 0.60 for ch in text)))
        )
        pad_x = max(3, font_px // 4)
        pad_y = max(2, font_px // 5)
        w = text_w + 2 * pad_x
        h = font_px + 2 * pad_y
        if anchor == "nw":
            x1, y1 = x, y
            x2, y2 = x1 + w, y1 + h
            text_x, text_y, text_anchor = x1 + pad_x, y1 + pad_y, "nw"
        else:
            x2, y2 = x, y
            x1, y1 = x2 - w, y2 - h
            text_x, text_y, text_anchor = x2 - pad_x, y2 - pad_y, "se"
        self.create_rectangle(
            x1, y1, x2, y2,
            fill=bg,
            outline="",
            tags="overlay_label",
        )
        self.create_text(
            text_x,
            text_y,
            text=text,
            font=font,
            fill=fill,
            anchor=text_anchor,
            tags="overlay_label",
        )

    def _draw_hover_card(self) -> None:
        """Draw an on-board tooltip for the hovered destination (or best move)."""
        self.delete("hover_card")
        if self.hover_square is None:
            return
        if (
            self.board_state.sandbox_mode
            and not self.sandbox_layers_enabled.get(self.board_state.turn, True)
        ):
            return
        if not self.gain_layer_enabled or self.selected_square is None:
            return
        if self.dragged_piece is not None and self.drag_moved:
            return
        try:
            from_alg = BoardState.coords_to_algebraic(*self.selected_square)
            key = (self.board_state.get_fen(), from_alg)
        except Exception:
            return
        scores_ready = self.move_scores_key == key and bool(self.move_scores)
        square = self.hover_square
        accent = "#38bdf8"
        if scores_ready:
            candidate = self.move_scores.get(chess.square(square[0], square[1]))
            prefix = "落点"
            if candidate is None:
                candidate = max(self.move_scores.values(), key=lambda item: item.sort_key)
                prefix = "最佳"
            title, detail = analysis.format_move_card(candidate, prefix=prefix)
            if candidate.is_risky:
                title_color = "#fca5a5"
                accent = "#fca5a5"
            elif (
                candidate.gives_check
                or candidate.gives_mate
                or candidate.capture_symbol
            ):
                title_color = "#fde68a"
            else:
                title_color = "#7dd3fc"
        else:
            title = "正在分析落点…"
            detail = "评分、战术标签与对手应手稍后显示"
            title_color = "#fde68a"

        base_size = 9 if self.square_size >= 48 else 8
        font_title = ("Microsoft YaHei UI", base_size, "bold")
        font_detail = ("Microsoft YaHei UI", max(8, base_size - 1), "normal")
        try:
            title_font = tkfont.Font(font=font_title)
            detail_font = tkfont.Font(font=font_detail)
            title_w = title_font.measure(title)
            detail_w = detail_font.measure(detail)
            title_lh = max(14, int(title_font.metrics("linespace")))
            detail_lh = max(13, int(detail_font.metrics("linespace")))
        except Exception:
            title_w = len(title) * 13
            detail_w = len(detail) * 11
            title_lh, detail_lh = 16, 15

        pad_x, pad_y, gap = 9, 6, 3
        board_px = 8 * self.square_size
        max_card_w = max(120, int(board_px - 8))
        card_w = int(
            min(
                max(190, title_w + 2 * pad_x, detail_w + 2 * pad_x),
                max_card_w,
            )
        )
        text_w = max(40, card_w - 2 * pad_x)
        lines = max(1, int(math.ceil(detail_w / max(1, text_w)))) if detail else 1
        card_h = pad_y * 2 + title_lh + gap + detail_lh * lines

        x1, y1, x2, y2 = self.get_pixel_from_square(*square)
        card_x = min(max(4, x1), max(4, board_px - card_w - 4))
        if y1 - card_h - 4 >= 4:
            card_y = y1 - card_h - 4
        elif y2 + 4 + card_h <= board_px - 4:
            card_y = y2 + 4
        else:
            card_y = min(max(4, y1 - card_h - 4), max(4, board_px - card_h - 4))

        self.create_rectangle(
            card_x,
            card_y,
            card_x + card_w,
            card_y + card_h,
            fill="#0b0f16",
            outline=accent,
            width=1,
            tags="hover_card",
        )
        self.create_text(
            card_x + pad_x,
            card_y + pad_y,
            text=title,
            font=font_title,
            fill=title_color,
            anchor="nw",
            tags="hover_card",
        )
        self.create_text(
            card_x + pad_x,
            card_y + pad_y + title_lh + gap,
            text=detail,
            font=font_detail,
            fill="#e5e7eb",
            anchor="nw",
            width=text_w,
            tags="hover_card",
        )

    # ------------------------------------------------------------------
    # Main redraw
    # ------------------------------------------------------------------

    def redraw(self) -> None:
        """Full redraw of board, layers, highlights, pieces and labels."""
        self.delete("all")

        sq_size = self.square_size
        if sq_size <= 0:
            return

        board = self.board_state.get_board_copy()
        sandbox = self.board_state.sandbox_mode
        allow_layers = (not sandbox) or bool(
            self.sandbox_layers_enabled.get(board.turn, True)
        )

        # ----- Determine which layer is visible -------------------------
        risk_map: Dict[int, analysis.SquareRisk] = {}
        if allow_layers:
            try:
                risk_map = analysis.compute_attack_map(board, board.turn)
            except Exception:
                risk_map = {}

        playable_moves: List[chess.Move] = []
        if (
            allow_layers
            and self.selected_square is not None
            and self.gain_layer_enabled
        ):
            playable_moves = analysis.get_legal_moves_from(board, self.selected_square)

        playable = bool(playable_moves)
        show_attack = allow_layers and (not playable)
        show_gains = allow_layers and playable

        target_squares = {move.to_square for move in playable_moves}

        scores_ready = False
        score_map: Dict[int, analysis.MoveScore] = {}
        best_score: Optional[analysis.MoveScore] = None
        if show_gains and self.selected_square is not None:
            from_alg = BoardState.coords_to_algebraic(*self.selected_square)
            current_key = (self.board_state.get_fen(), from_alg)
            scores_ready = self.move_scores_key == current_key
            if scores_ready:
                score_map = self.move_scores
                if score_map:
                    best_score = max(score_map.values(), key=lambda item: item.sort_key)

        # ----- 1. Square backgrounds + layer tints ----------------------
        for r in range(8):
            for f in range(8):
                x1, y1, x2, y2 = self.get_pixel_from_square(f, r)
                is_light = (f + r) % 2 != 0
                base = config.COLOR_SQUARE_LIGHT if is_light else config.COLOR_SQUARE_DARK
                fill = base
                square = chess.square(f, r)

                if show_attack and square in risk_map:
                    fill = self._risk_fill(base, risk_map[square].risk)
                elif show_gains and square in target_squares:
                    if scores_ready and square in score_map:
                        candidate = score_map[square]
                        if best_score is not None:
                            tier = analysis.quality_tier(
                                candidate.cp,
                                candidate.mate,
                                best_score.cp,
                                best_score.mate,
                            )
                        else:
                            tier = 2
                        fill = self._gain_fill(base, tier)
                    else:
                        fill = self._blend(base, config.COLOR_GAIN_PENDING, 0.30)

                self.create_rectangle(
                    x1, y1, x2, y2,
                    fill=fill,
                    outline="",
                    tags="board_bg",
                )

        # ----- 2. Grid lines --------------------------------------------
        line_width = 2 if sq_size >= 42 else 1
        for i in range(9):
            pos = i * sq_size
            self.create_line(
                pos, 0, pos, 8 * sq_size,
                fill=config.COLOR_BOARD_LINE,
                width=line_width,
            )
            self.create_line(
                0, pos, 8 * sq_size, pos,
                fill=config.COLOR_BOARD_LINE,
                width=line_width,
            )

        # ----- 3. Rank & file labels (subtle, corner of border squares) --
        font_label = ("Segoe UI", max(6, int(sq_size * 0.13)), "normal")
        label_on_light = "#aab2c0"
        label_on_dark = "#7f8898"
        for i in range(8):
            # Bottom-row file labels (a-h left to right, orientation aware)
            f_char = chr(ord("a") + (i if not self.flipped else 7 - i))
            label_color = label_on_light if (i % 2 == 1) else label_on_dark
            self.create_text(
                i * sq_size + 3,
                8 * sq_size - 2,
                text=f_char,
                font=font_label,
                fill=label_color,
                anchor="sw",
            )

            # Right-column rank labels
            r_char = str(8 - i if not self.flipped else i + 1)
            label_color = label_on_light if (i % 2 == 1) else label_on_dark
            self.create_text(
                8 * sq_size - 3,
                i * sq_size + 2,
                text=r_char,
                font=font_label,
                fill=label_color,
                anchor="ne",
            )

        # ----- 4. AI recommended move highlight & arrow -----------------
        if self.ai_from_sq and self.ai_to_sq:
            self._draw_ai_move(self.ai_from_sq, self.ai_to_sq)

        # ----- 5. Selected square highlight -----------------------------
        if self.selected_square and self.selected_square != self.drag_start_sq:
            x1, y1, x2, y2 = self.get_pixel_from_square(*self.selected_square)
            # Light outer ring + bright amber inner ring: visible on the dark
            # hollow checker and distinct from the risk/gain tint colours.
            self.create_rectangle(
                x1 + 1, y1 + 1, x2 - 1, y2 - 1,
                outline="#f8fafc",
                width=5,
            )
            self.create_rectangle(
                x1 + 2, y1 + 2, x2 - 2, y2 - 2,
                outline=config.COLOR_SELECTED,
                width=3,
            )

        # ----- 6. Pieces -------------------------------------------------
        # Keep the glyph + neon halo comfortably inside one square.
        piece_font_size = max(10, int(sq_size * 0.42))

        for (f, r), piece_sym in self.board_state.grid.items():
            if not piece_sym:
                continue

            # If this piece is currently being dragged, don't draw it on the square
            if self.drag_start_sq == (f, r) and self.dragged_piece:
                continue

            x1, y1, x2, y2 = self.get_pixel_from_square(f, r)
            cx = (x1 + x2) / 2.0
            cy = (y1 + y2) / 2.0
            self._draw_piece(cx, cy, piece_sym, piece_font_size)

        # ----- 7. Dragged piece following cursor ------------------------
        if self.dragged_piece and self.drag_current_pos:
            cx, cy = self.drag_current_pos
            self._draw_piece(
                cx, cy, self.dragged_piece, piece_font_size,
                tags=("piece", "drag_piece"),
            )

        # ----- 8. Overlay labels (always on top of pieces) --------------
        overlay_font_size = max(7, int(sq_size * 0.13))
        font_overlay = ("Segoe UI", overlay_font_size, "bold")
        if show_attack:
            for square, info in risk_map.items():
                file_idx = chess.square_file(square)
                rank_idx = chess.square_rank(square)
                x1, y1, x2, y2 = self.get_pixel_from_square(file_idx, rank_idx)
                self._draw_badge_text(
                    x2 - 3,
                    y2 - 2,
                    str(info.attacker_count),
                    font_overlay,
                    config.COLOR_OVERLAY_TEXT,
                )
        elif show_gains:
            decimals = 2 if sq_size >= 60 else 1
            for square in sorted(target_squares):
                file_idx = chess.square_file(square)
                rank_idx = chess.square_rank(square)
                x1, y1, x2, y2 = self.get_pixel_from_square(file_idx, rank_idx)
                candidate = None
                if scores_ready:
                    candidate = score_map.get(square)
                    if candidate is not None:
                        label = analysis.format_score(candidate.cp, candidate.mate, decimals)
                    else:
                        label = "?"
                else:
                    label = "…"
                self._draw_badge_text(
                    x2 - 3,
                    y2 - 2,
                    label,
                    font_overlay,
                    config.COLOR_OVERLAY_TEXT,
                )
                if scores_ready and candidate is not None:
                    tokens = candidate.tactical_tokens
                    if tokens:
                        # Keep the top-left tag readable on small/resized boards.
                        limit = 4 if sq_size >= 56 else (2 if sq_size < 42 else 3)
                        shown = tokens[:limit]
                        badge = "".join(shown) + ("…" if len(tokens) > limit else "")
                        if candidate.is_risky:
                            badge_color = "#fca5a5"
                        elif (
                            candidate.gives_check
                            or candidate.gives_mate
                            or candidate.capture_symbol
                        ):
                            badge_color = "#fde68a"
                        else:
                            badge_color = "#7dd3fc"
                        self._draw_badge_text(
                            x1 + 3,
                            y1 + 2,
                            badge,
                            font_overlay,
                            badge_color,
                            anchor="nw",
                        )

        self._draw_hover_card()

    def _draw_ai_move(self, from_sq_str: str, to_sq_str: str) -> None:
        """Draw highlight squares and a stylish arrow for AI recommendation."""
        from_coords = BoardState.algebraic_to_coords(from_sq_str)
        to_coords = BoardState.algebraic_to_coords(to_sq_str)
        if not from_coords or not to_coords:
            return

        # Highlight source square
        x1, y1, x2, y2 = self.get_pixel_from_square(*from_coords)
        self.create_rectangle(
            x1 + 3, y1 + 3, x2 - 3, y2 - 3,
            outline=config.COLOR_HIGHLIGHT_FROM,
            width=3,
        )

        # Highlight target square
        tx1, ty1, tx2, ty2 = self.get_pixel_from_square(*to_coords)
        self.create_rectangle(
            tx1 + 3, ty1 + 3, tx2 - 3, ty2 - 3,
            outline=config.COLOR_HIGHLIGHT_TO,
            width=3,
        )

        # Directional Arrow from center to center
        cx1 = (x1 + x2) / 2.0
        cy1 = (y1 + y2) / 2.0
        cx2 = (tx1 + tx2) / 2.0
        cy2 = (ty1 + ty2) / 2.0

        # Shorten arrow slightly to avoid hitting square boundaries
        dx = cx2 - cx1
        dy = cy2 - cy1
        dist = math.hypot(dx, dy)
        if dist > 0:
            scale_end = max(0.0, (dist - 12) / dist)
            ax2 = cx1 + dx * scale_end
            ay2 = cy1 + dy * scale_end
            self.create_line(
                cx1, cy1, ax2, ay2,
                arrow=tk.LAST,
                arrowshape=(16, 20, 6),
                fill=config.COLOR_ARROW,
                width=4,
                capstyle=tk.ROUND,
                joinstyle=tk.ROUND,
            )

    # ------------------------------------------------------------------
    # Mouse event handlers: drag & drop and click-to-move
    # ------------------------------------------------------------------

    def _on_mouse_down(self, event) -> None:
        sq = self.get_square_from_pixel(event.x, event.y)
        if not sq:
            had_selection = self.selected_square is not None or self.dragged_piece is not None
            self._reset_drag_state()
            self.selected_square = None
            self.clear_move_scores(redraw=False)
            self.redraw()
            if had_selection:
                self._notify_selection()
            return

        target_piece = self.board_state.get_piece(*sq)

        # Case 1: We ALREADY have a selected square (Click-to-Move / Click-to-Capture)
        if self.selected_square is not None:
            from_sq = self.selected_square
            from_piece = self.board_state.get_piece(*from_sq)

            # If user clicked the exact same square -> deselect
            if sq == from_sq:
                self.selected_square = None
                self._reset_drag_state()
                self.clear_move_scores(redraw=False)
                self.redraw()
                self._notify_selection()
                return

            # Check piece colors
            is_same_color = False
            if from_piece and target_piece:
                is_same_color = from_piece.isupper() == target_piece.isupper()

            if is_same_color:
                # Clicking another friendly piece switches selection to it.
                # Friendly pieces may never capture each other, including in
                # sandbox mode; delete a piece with the right mouse button.
                self.selected_square = sq
                self._start_drag(sq, target_piece, event)
                self.clear_move_scores(redraw=False)
                self.redraw()
                self._notify_selection()
                return
            else:
                # Move to an empty square or capture an enemy piece.
                self.selected_square = None
                self._reset_drag_state()
                self.clear_move_scores(redraw=False)
                self._notify_selection()
                self.on_move_callback(from_sq, sq)
                return

        # Case 2: No square was previously selected -> Start selecting / dragging
        if target_piece:
            self.selected_square = sq
            self._start_drag(sq, target_piece, event)
            self.clear_move_scores(redraw=False)
            self.redraw()
            self._notify_selection()
        else:
            had_state = self.selected_square is not None or self.dragged_piece is not None
            self.selected_square = None
            self._reset_drag_state()
            self.clear_move_scores(redraw=False)
            self.redraw()
            if had_state:
                self._notify_selection()

    def _on_mouse_drag(self, event) -> None:
        if self.dragged_piece and self.drag_start_pos:
            dx = event.x - self.drag_start_pos[0]
            dy = event.y - self.drag_start_pos[1]
            if dx * dx + dy * dy > 16:  # Moved more than 4 pixels
                self.drag_moved = True
            # Only move the already-drawn dragged piece; recreating the whole
            # board here is what made dragging feel laggy before.
            if self.drag_current_pos is not None:
                px, py = self.drag_current_pos
                move_x, move_y = event.x - px, event.y - py
                if move_x or move_y:
                    self.move("drag_piece", move_x, move_y)
            self.drag_current_pos = (event.x, event.y)

    def _on_mouse_up(self, event) -> None:
        if self.dragged_piece and self.drag_start_sq:
            dest_sq = self.get_square_from_pixel(event.x, event.y)
            from_sq = self.drag_start_sq

            # If user actually dragged across the board to a different square
            if self.drag_moved and dest_sq and dest_sq != from_sq:
                self._reset_drag_state()
                self.selected_square = None
                self.clear_move_scores(redraw=False)
                self._notify_selection()
                # Unconditional capture / move to destination
                self.on_move_callback(from_sq, dest_sq)
                return

            # If it was just a click in-place (not a drag):
            self._reset_drag_state()
            self.redraw()

    def _on_right_click(self, event) -> None:
        """In sandbox mode, right click deletes the piece on that square."""
        if not self.board_state.sandbox_mode:
            return
        sq = self.get_square_from_pixel(event.x, event.y)
        if sq and self.board_state.get_piece(*sq) is not None:
            self.board_state.set_piece(sq[0], sq[1], None)
            selection_changed = self.selected_square == sq
            if selection_changed:
                self.selected_square = None
                self._reset_drag_state()
                self.clear_move_scores(redraw=False)
            self.redraw()
            if selection_changed:
                self._notify_selection()
            if self.on_board_edit:
                self.on_board_edit(sq)
