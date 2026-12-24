"""Game move records and plain-text chess score helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import chess


@dataclass
class MoveRecord:
    """One move made on the overlay board."""
    color: chess.Color
    from_square: str
    to_square: str
    piece: str
    uci: str
    san: Optional[str] = None
    captured: Optional[str] = None
    promotion: Optional[str] = None
    # Exact positions around the move.  Normal play fills these so a later
    # review can replay the game even if the turn was forced with T or the
    # board was otherwise edited.  Older records may leave them empty.
    fen_before: Optional[str] = None
    fen_after: Optional[str] = None
    # Optional review annotation (!, !!, ?, ??); empty for live play and
    # variation moves.
    annotation: str = ""
    # Sandbox edit event (piece deletion/placement or explicit turn switch).
    is_edit: bool = False

    @property
    def text(self) -> str:
        return self.san or self.uci


def format_move_lines(
    records: List[MoveRecord], include_annotations: bool = False
) -> List[str]:
    """Format moves as standard numbered lines, e.g. ``1. e4 e5``."""
    lines: List[str] = []
    pending_white: Optional[str] = None
    move_no = 1
    for rec in records:
        if getattr(rec, "is_edit", False):
            if pending_white is not None:
                lines.append(f"{move_no}. {pending_white}")
                move_no += 1
                pending_white = None
            text = rec.text + (rec.annotation if include_annotations else "")
            lines.append(f"— {text}")
            continue
        text = rec.text + (rec.annotation if include_annotations else "")
        if rec.color == chess.WHITE:
            if pending_white is None:
                pending_white = text
            else:
                lines.append(f"{move_no}. {pending_white}")
                move_no += 1
                pending_white = text
        else:
            if pending_white is not None:
                lines.append(f"{move_no}. {pending_white} {text}")
                pending_white = None
                move_no += 1
            else:
                lines.append(f"{move_no}... {text}")
                move_no += 1
    if pending_white is not None:
        lines.append(f"{move_no}. {pending_white}")
    return lines


def format_move_text(
    records: List[MoveRecord], include_annotations: bool = False
) -> str:
    return "\n".join(format_move_lines(records, include_annotations=include_annotations))


def record_move_numbers(records: List[MoveRecord]) -> Dict[int, int]:
    """Map record index -> chess move number, ignoring sandbox edit events."""
    counts: Dict[chess.Color, int] = {chess.WHITE: 0, chess.BLACK: 0}
    numbers: Dict[int, int] = {}
    for index, rec in enumerate(records):
        if getattr(rec, "is_edit", False) or rec.color not in counts:
            continue
        counts[rec.color] += 1
        numbers[index] = counts[rec.color]
    return numbers


def format_record_window(
    records: List[MoveRecord],
    indices,
    include_annotations: bool = False,
) -> List[str]:
    """Format selected record indices with move numbers from the full line.

    This is used for LLM before/after windows: a slice starting with a black
    move still displays the correct ``1... Nf6`` number, and sandbox edit
    events stay as ``— 删除 a1`` lines without consuming a move number.
    """
    numbers = record_move_numbers(records)
    lines: List[str] = []
    for index in indices:
        if not isinstance(index, int) or not (0 <= index < len(records)):
            continue
        rec = records[index]
        text = rec.text + (rec.annotation if include_annotations else "")
        if getattr(rec, "is_edit", False):
            lines.append(f"— {text}")
            continue
        fullmove = numbers.get(index, (index + 1) // 2)
        prefix = f"{fullmove}. " if rec.color == chess.WHITE else f"{fullmove}... "
        lines.append(prefix + text)
    return lines


def describe_last_moves(records: List[MoveRecord]) -> Dict[chess.Color, str]:
    """Return a readable description of each side's most recent move."""
    last: Dict[chess.Color, MoveRecord] = {}
    for rec in records:
        if getattr(rec, "is_edit", False):
            continue
        last[rec.color] = rec
    out: Dict[chess.Color, str] = {}
    for color in (chess.WHITE, chess.BLACK):
        rec = last.get(color)
        if rec is not None:
            out[color] = f"{rec.text}（{rec.from_square}→{rec.to_square}）"
    return out


def build_record_text(
    records: List[MoveRecord],
    fen: str,
    result: Optional[str] = None,
    exported_at: Optional[str] = None,
) -> str:
    """Build the UTF-8 text saved by the score export button / sent to an LLM."""
    lines = ["Chess Assistant 棋谱"]
    if exported_at:
        lines.append(f"导出时间: {exported_at}")
    lines.append(f"总步数: {len(records)}")
    if result:
        lines.append(f"结果: {result}")
    lines.append("")
    move_lines = format_move_lines(records)
    lines.extend(move_lines if move_lines else ["(暂无走法)"])
    lines.extend(["", f"当前 FEN: {fen}"])
    return "\n".join(lines) + "\n"
