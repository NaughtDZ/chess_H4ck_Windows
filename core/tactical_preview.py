"""Single-move tactical consequences used by the hover overlay."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import chess

from core.analysis import PIECE_VALUES


@dataclass(frozen=True)
class MovePreview:
    move_uci: str
    san: str
    attacks: Tuple[int, ...]
    defends: Tuple[int, ...]
    defended_by: Tuple[int, ...]
    pins: Tuple[int, ...]
    discovered: Tuple[Tuple[int, int], ...]
    is_check: bool = False
    is_checkmate: bool = False
    is_fork: bool = False

    @property
    def summary(self) -> str:
        parts: List[str] = []
        if self.is_checkmate:
            parts.append("将杀")
        elif self.is_check:
            parts.append("将军")
        if self.is_fork:
            parts.append("叉")
        # A pinned target is already shown by the purple pin arrow, so it is
        # not counted again as a plain attack.
        pinned = set(self.pins)
        attack_count = sum(1 for square in self.attacks if square not in pinned)
        if attack_count:
            parts.append(f"攻{attack_count}")
        if self.defends:
            parts.append(f"掩{len(self.defends)}")
        if self.defended_by:
            parts.append(f"被掩{len(self.defended_by)}")
        if self.pins:
            parts.append(f"牵{len(self.pins)}")
        if self.discovered:
            parts.append(f"闪{len(self.discovered)}")
        return "单步: " + (" ".join(parts) if parts else "无明显战术")


def attackers_of_square(board: chess.Board, square: int) -> Tuple[int, ...]:
    """All white/black pieces attacking ``square`` in the current position."""
    result = set()
    for color in (chess.WHITE, chess.BLACK):
        result.update(board.attackers(color, square))
    return tuple(sorted(result))


def _pinned_enemy_pieces(
    board: chess.Board, pinner_square: int, target_color: chess.Color
) -> List[int]:
    """Enemy pieces pinned specifically by the piece on ``pinner_square``."""
    pinner = board.piece_at(pinner_square)
    if pinner is None or pinner.piece_type not in (
        chess.BISHOP,
        chess.ROOK,
        chess.QUEEN,
    ):
        return []
    king_square = board.king(target_color)
    if king_square is None:
        return []
    # If the piece is already giving check, there is no pin to report.
    if king_square in board.attacks(pinner_square):
        return []
    between = chess.between(pinner_square, king_square)
    if not between:
        return []
    pinned: List[int] = []
    for square in chess.SquareSet(between):
        piece = board.piece_at(square)
        if (
            piece is None
            or piece.color != target_color
            or piece.piece_type == chess.KING
        ):
            continue
        test = board.copy(stack=False)
        test.remove_piece_at(square)
        if king_square in test.attacks(pinner_square):
            pinned.append(square)
    return pinned


def preview_move(board: chess.Board, move: chess.Move) -> Optional[MovePreview]:
    """Return static consequences of a legal move, or None if unavailable."""
    try:
        if not board.is_valid() or move not in board.legal_moves:
            return None
        mover = board.turn
        opponent = not mover
        before = board.copy(stack=False)
        after = before.copy(stack=False)
        after.push(move)
        moved = after.piece_at(move.to_square)
        if moved is None:
            return None

        attacks = tuple(
            sorted(after.attacks(move.to_square) & after.occupied_co[opponent])
        )
        defends = tuple(
            sorted(
                square
                for square in after.attacks(move.to_square) & after.occupied_co[mover]
                if square != move.to_square
            )
        )
        defended_by = tuple(
            sorted(
                square
                for square in after.attackers(mover, move.to_square)
                if square != move.to_square
            )
        )
        pins = tuple(sorted(_pinned_enemy_pieces(after, move.to_square, opponent)))

        # Only compare pieces that did not move.  A castling move also moves
        # the rook, so exclude its origin and destination as well.
        moved_squares = {move.from_square, move.to_square}
        if before.is_castling(move):
            rank = chess.square_rank(move.from_square)
            if chess.square_file(move.to_square) == 6:
                moved_squares.add(chess.square(7, rank))
                moved_squares.add(chess.square(5, rank))
            else:
                moved_squares.add(chess.square(0, rank))
                moved_squares.add(chess.square(3, rank))

        discovered = set()
        for square in chess.SquareSet(after.occupied_co[mover]):
            if square in moved_squares:
                continue
            piece = after.piece_at(square)
            if piece is None or piece.piece_type == chess.KING:
                continue
            new_targets = (after.attacks(square) & after.occupied_co[opponent]) - (
                before.attacks(square) & before.occupied_co[opponent]
            )
            for target in new_targets:
                discovered.add((square, target))

        is_check = after.is_check()
        is_checkmate = after.is_checkmate()
        valuable_targets = 0
        for square in attacks:
            target = after.piece_at(square)
            if target is None:
                continue
            if (
                target.piece_type == chess.KING
                or PIECE_VALUES.get(target.piece_type, 0.0) >= 3.0
            ):
                valuable_targets += 1
        is_fork = valuable_targets >= 2 and not is_checkmate

        return MovePreview(
            move_uci=move.uci(),
            san=before.san(move),
            attacks=attacks,
            defends=defends,
            defended_by=defended_by,
            pins=pins,
            discovered=tuple(sorted(discovered)),
            is_check=is_check,
            is_checkmate=is_checkmate,
            is_fork=is_fork,
        )
    except Exception:
        return None
