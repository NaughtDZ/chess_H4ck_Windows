"""
Board state manager for the Chess Assistant.
Supports standard FIDE positions, full sandbox free-move editing,
custom FEN generation, move history undo/redo, and turn overrides.
"""
from typing import Dict, Optional, Tuple, List
import copy
import chess
from core.game_record import MoveRecord


# Sandbox piece-cycle order (same colour, wrapping).  Scrolling up moves
# forward; scrolling down moves backward.  Pawns promoted to a non-king piece
# can therefore be reached just by cycling the piece on the promotion square.
PIECE_CYCLE_ORDER = ("P", "N", "B", "R", "Q", "K")
PIECE_NAMES_ZH = {
    "P": "兵",
    "N": "马",
    "B": "象",
    "R": "车",
    "Q": "后",
    "K": "王",
}


class BoardState:
    def __init__(self, bottom_color: chess.Color = chess.WHITE):
        """
        Initialize the board state.
        :param bottom_color: Legacy name for the player's color (default: chess.WHITE).
            Board orientation is independent and lives on the canvas flip state.
        """
        self.bottom_color: chess.Color = bottom_color
        self.sandbox_mode: bool = False
        self.history: List[str] = []      # FEN history stack for undo
        self.redo_stack: List[str] = []   # FEN redo stack
        # Parallel snapshots of the move record so undo/reset stay in sync
        # with what the export / LLM summary sees.
        self._history_move_snapshots: List[List[MoveRecord]] = []
        # Sandbox actions have their own record and snapshot stack.  Keeping
        # them separate means normal-game notation is never mixed with free
        # moves/edit events, but sandbox sessions can still be reviewed.
        self._history_sandbox_snapshots: List[List[MoveRecord]] = []
        self.move_history: List[MoveRecord] = []
        self.sandbox_history: List[MoveRecord] = []

        # Internal python-chess board
        self._board = chess.Board()
        self.turn: chess.Color = chess.WHITE

        # Custom grid dictionary: (file, rank) -> piece symbol ('P', 'n', None, etc.)
        # Rank 0 is rank 1 (bottom in White orientation), File 0 is 'a'
        self.grid: Dict[Tuple[int, int], Optional[str]] = {}
        self._sync_grid_from_board()

    def _sync_grid_from_board(self) -> None:
        """Sync internal (file, rank) grid from python-chess board object."""
        self.grid.clear()
        for square in chess.SQUARES:
            f = chess.square_file(square)
            r = chess.square_rank(square)
            piece = self._board.piece_at(square)
            self.grid[(f, r)] = piece.symbol() if piece else None
        self.turn = self._board.turn

    def _sync_board_from_grid(self) -> None:
        """
        Construct a valid python-chess Board from custom grid state.
        Ensures Stockfish can evaluate any custom sandbox board position.
        """
        fen_rows = []
        for r in range(7, -1, -1):
            empty_count = 0
            row_str = ""
            for f in range(8):
                piece = self.grid.get((f, r))
                if piece:
                    if empty_count > 0:
                        row_str += str(empty_count)
                        empty_count = 0
                    row_str += piece
                else:
                    empty_count += 1
            if empty_count > 0:
                row_str += str(empty_count)
            fen_rows.append(row_str)

        turn_str = 'w' if self.turn == chess.WHITE else 'b'
        
        # Calculate castling rights if kings and rooks are in standard positions
        castling = ""
        # White
        wk = self.grid.get((4, 0)) == 'K'
        if wk and self.grid.get((7, 0)) == 'R':
            castling += "K"
        if wk and self.grid.get((0, 0)) == 'R':
            castling += "Q"
        # Black
        bk = self.grid.get((4, 7)) == 'k'
        if bk and self.grid.get((7, 7)) == 'r':
            castling += "k"
        if bk and self.grid.get((0, 7)) == 'r':
            castling += "q"
        if not castling:
            castling = "-"

        fen = f"{'/'.join(fen_rows)} {turn_str} {castling} - 0 1"
        try:
            self._board = chess.Board(fen)
        except Exception:
            # Fallback to an empty board setup if invalid FEN
            self._board = chess.Board(None)
            for (f, r), p_sym in self.grid.items():
                if p_sym:
                    sq = chess.square(f, r)
                    self._board.set_piece_at(sq, chess.Piece.from_symbol(p_sym))
            self._board.turn = self.turn

    def save_state(self) -> None:
        """Save current FEN state to history stack."""
        fen = self.get_fen()
        self.history.append(fen)
        self._history_move_snapshots.append(self.move_history.copy())
        self._history_sandbox_snapshots.append(self.sandbox_history.copy())
        self.redo_stack.clear()

    def get_fen(self) -> str:
        """Get the current FEN string."""
        try:
            # Always read from the live board object.  The old cached FEN was
            # not updated by reset()/undo()/toggle_turn(), so the engine could
            # analyze a previous position after those actions.
            return self._board.fen()
        except Exception:
            return "8/8/8/8/8/8/8/8 w - - 0 1"

    def get_board_copy(self) -> chess.Board:
        """Return a snapshot of the internal board for read-only analysis."""
        return self._board.copy(stack=False)

    def get_piece(self, file_idx: int, rank_idx: int) -> Optional[str]:
        """Get piece symbol at (file, rank) or None."""
        return self.grid.get((file_idx, rank_idx))

    def set_piece(
        self,
        file_idx: int,
        rank_idx: int,
        piece_symbol: Optional[str],
        *,
        label: Optional[str] = None,
    ) -> None:
        """Set piece symbol at (file, rank), recording the edit for sandbox undo.

        ``label`` overrides the human-readable sandbox record text (used by
        the wheel-driven piece cycling); existing callers keep the default
        ``删除`` / ``放置`` wording.
        """
        if self.grid.get((file_idx, rank_idx)) == piece_symbol:
            return
        old_piece = self.grid.get((file_idx, rank_idx))
        fen_before = self.get_fen()
        self.save_state()
        self.grid[(file_idx, rank_idx)] = piece_symbol
        self._sync_board_from_grid()
        # Free editing is not part of a normal game record.  Keep the prior
        # record in the undo snapshot, but drop the stale score once the
        # sandbox position no longer matches the played game.
        self.move_history.clear()
        square_name = self.coords_to_algebraic(file_idx, rank_idx)
        if label is None:
            if piece_symbol is None:
                label = f"删除 {square_name}"
            else:
                label = f"放置 {piece_symbol}{square_name}"
        self.sandbox_history.append(
            MoveRecord(
                color=self.turn,
                from_square="",
                to_square=square_name,
                piece=piece_symbol or old_piece or "?",
                uci="",
                san=label,
                fen_before=fen_before,
                fen_after=self.get_fen(),
                is_edit=True,
            )
        )

    def cycle_piece(
        self, file_idx: int, rank_idx: int, step: int = 1
    ) -> Optional[str]:
        """Cycle a sandbox piece to the next/previous same-colour type.

        The order is ``P → N → B → R → Q → K → P``; scrolling down uses the
        reverse order.  Returns the new piece symbol, or None when there is
        no piece or the app is not in sandbox mode.
        """
        if not self.sandbox_mode:
            return None
        piece = self.grid.get((file_idx, rank_idx))
        if not piece:
            return None
        upper = piece.upper()
        if upper not in PIECE_CYCLE_ORDER:
            return None
        steps = int(step)
        if steps == 0:
            return piece
        index = PIECE_CYCLE_ORDER.index(upper)
        new_index = (index + steps) % len(PIECE_CYCLE_ORDER)
        new_upper = PIECE_CYCLE_ORDER[new_index]
        new_piece = new_upper if piece.isupper() else new_upper.lower()
        square_name = self.coords_to_algebraic(file_idx, rank_idx)
        self.set_piece(
            file_idx,
            rank_idx,
            new_piece,
            label=(
                f"切换 {square_name}: {PIECE_NAMES_ZH[upper]} → "
                f"{PIECE_NAMES_ZH[new_upper]}"
            ),
        )
        return new_piece

    def move_piece(
        self,
        from_sq: Tuple[int, int],
        to_sq: Tuple[int, int],
        auto_switch_turn: bool = True,
        next_turn: Optional[chess.Color] = None,
    ) -> bool:
        """
        Move a piece from from_sq (f1, r1) to to_sq (f2, r2).
        Supports both legal moves and sandbox free movements without error.
        A piece can never capture a friendly piece (right-click deletes in
        sandbox mode).  ``next_turn`` overrides the default turn toggle, which
        lets normal play set the turn from the color of the piece that moved.
        """
        if from_sq == to_sq or to_sq not in self.grid:
            return False

        piece = self.grid.get(from_sq)
        if not piece:
            return False
        target = self.grid.get(to_sq)
        if target and piece.isupper() == target.isupper():
            return False

        # Build the readable record before mutating the board.  SAN is
        # available for normal legal play; sandbox free-moves fall back to a
        # UCI coordinate pair so they are still recorded accurately.
        pre_board = self._board.copy(stack=False)
        piece_symbol = piece
        dest_piece = piece
        promotion: Optional[str] = None
        if piece == 'P' and to_sq[1] == 7:
            dest_piece = 'Q'
            promotion = 'q'
        elif piece == 'p' and to_sq[1] == 0:
            dest_piece = 'q'
            promotion = 'q'
        from_alg = self.coords_to_algebraic(*from_sq)
        to_alg = self.coords_to_algebraic(*to_sq)
        uci = f"{from_alg}{to_alg}{promotion or ''}"
        san: Optional[str] = None
        try:
            move = chess.Move.from_uci(uci)
            if pre_board.is_valid() and move in pre_board.legal_moves:
                san = pre_board.san(move)
        except Exception:
            pass
        record = MoveRecord(
            color=chess.WHITE if piece_symbol.isupper() else chess.BLACK,
            from_square=from_alg,
            to_square=to_alg,
            piece=piece_symbol,
            uci=uci,
            san=san,
            captured=target,
            promotion=promotion,
            fen_before=self.get_fen(),
        )

        self.save_state()

        # A legal move changes more than the two visible squares. Keep the
        # engine's castling rights, en passant target and move clocks intact.
        if san is not None:
            if pre_board.is_en_passant(move):
                record.captured = 'p' if pre_board.turn else 'P'
            pre_board.push(move)
            self._board = pre_board
        else:
            # Free placement is not castling, even if a king moves two files.
            self.grid[from_sq] = None
            self.grid[to_sq] = dest_piece
            self._sync_board_from_grid()
        desired = next_turn if next_turn is not None else (not self.turn if auto_switch_turn else self.turn)
        if self._board.turn != desired:
            self._board.turn = desired
            self._board.ep_square = None
        self._sync_grid_from_board()
        record.fen_after = self.get_fen()
        if self.sandbox_mode:
            # Sandbox moves are recorded separately so they can be reviewed.
            # They invalidate the normal-game record (the board no longer
            # matches it); undo restores both via the saved snapshot.
            self.move_history.clear()
            self.sandbox_history.append(record)
        else:
            self.move_history.append(record)
            # Normal moves change the board, so an old sandbox branch is stale.
            self.sandbox_history.clear()
        return True

    def toggle_turn(self) -> chess.Color:
        """Force switch current turn (e.g. White -> Black, Black -> White)."""
        return self.set_turn(not self.turn)

    def set_turn(self, color: chess.Color) -> chess.Color:
        """Force the side to move to a specific color (sandbox turn switch)."""
        if self.turn == color:
            return self.turn
        fen_before = self.get_fen()
        self.save_state()
        self.turn = color
        self._board.turn = color
        self._board.ep_square = None
        if self.sandbox_mode:
            self.move_history.clear()
            label = "切换走棋方: 白棋" if color == chess.WHITE else "切换走棋方: 黑棋"
            self.sandbox_history.append(
                MoveRecord(
                    color=color,
                    from_square="",
                    to_square="",
                    piece="",
                    uci="",
                    san=label,
                    fen_before=fen_before,
                    fen_after=self.get_fen(),
                    is_edit=True,
                )
            )
        else:
            self.sandbox_history.clear()
        return self.turn

    def toggle_sandbox(self) -> bool:
        """Toggle sandbox edit mode."""
        self.sandbox_mode = not self.sandbox_mode
        return self.sandbox_mode

    @property
    def player_color(self) -> chess.Color:
        """The color the user is playing (bottom_color is the legacy name)."""
        return self.bottom_color

    @player_color.setter
    def player_color(self, color: chess.Color) -> None:
        self.bottom_color = color

    def toggle_bottom_color(self) -> chess.Color:
        """Toggle the player's color between White and Black."""
        self.bottom_color = not self.bottom_color
        return self.bottom_color

    toggle_player_color = toggle_bottom_color

    def reset(self) -> None:
        """Reset board to standard initial chess position."""
        self.save_state()
        self._board.reset()
        self.turn = chess.WHITE
        self._sync_grid_from_board()
        self.move_history.clear()
        self.sandbox_history.clear()

    def undo(self) -> bool:
        """Undo last move / restore previous state."""
        if not self.history:
            return False
        try:
            restored_board = chess.Board(self.history[-1])
        except Exception:
            return False
        current_fen = self.get_fen()
        self.redo_stack.append(current_fen)
        self.history.pop()
        last_moves = (
            self._history_move_snapshots.pop()
            if self._history_move_snapshots
            else []
        )
        last_sandbox = (
            self._history_sandbox_snapshots.pop()
            if self._history_sandbox_snapshots
            else []
        )
        self._board = restored_board
        self.turn = self._board.turn
        self._sync_grid_from_board()
        self.move_history = copy.deepcopy(last_moves)
        self.sandbox_history = copy.deepcopy(last_sandbox)
        return True

    def get_move_history(self) -> List[MoveRecord]:
        """Return a read-only-style copy of the current game record."""
        return copy.deepcopy(self.move_history)

    def get_sandbox_history(self) -> List[MoveRecord]:
        """Return the separate sandbox action record (moves + edit events)."""
        return copy.deepcopy(self.sandbox_history)

    def get_active_records(self) -> List[MoveRecord]:
        """Active notation for the current mode (sandbox or normal game)."""
        if self.sandbox_mode:
            return self.get_sandbox_history()
        return self.get_move_history()

    def load_position(
        self,
        fen: str,
        records: Optional[List[MoveRecord]] = None,
    ) -> None:
        """Load a FEN for review mode, clearing undo/sandbox state.

        ``records`` is the played game prefix up to this position; it is used
        for LLM context / summary, not for navigation (the review session owns
        the immutable move list).
        """
        board = chess.Board(fen)
        self.sandbox_mode = False
        self._board = board
        self.turn = board.turn
        self._sync_grid_from_board()
        self.history.clear()
        self._history_move_snapshots.clear()
        self._history_sandbox_snapshots.clear()
        self.redo_stack.clear()
        self.move_history = copy.deepcopy(records or [])
        self.sandbox_history.clear()

    def is_bottom_turn(self) -> bool:
        """Whether it is the player's turn (legacy method name)."""
        return self.is_player_turn()

    def is_player_turn(self) -> bool:
        """Whether the current side to move belongs to the player."""
        return self.turn == self.player_color

    def get_turn_name(self) -> str:
        """Get descriptive name of current turn."""
        color_name = "白棋" if self.turn == chess.WHITE else "黑棋"
        player_side = "我方" if self.is_player_turn() else "对手"
        return f"{color_name} ({player_side})"

    @staticmethod
    def coords_to_algebraic(f: int, r: int) -> str:
        """Convert (file, rank) 0-7 indices to 'e4' format."""
        return f"{chr(ord('a') + f)}{r + 1}"

    @staticmethod
    def algebraic_to_coords(square_str: str) -> Optional[Tuple[int, int]]:
        """Convert 'e4' format to (file, rank) indices."""
        if len(square_str) < 2:
            return None
        f = ord(square_str[0].lower()) - ord('a')
        r = int(square_str[1]) - 1
        if 0 <= f <= 7 and 0 <= r <= 7:
            return f, r
        return None
