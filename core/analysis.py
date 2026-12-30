"""
Pure-Python board analysis helpers used by the overlay layers.

Two independent pieces of information are produced here:

* ``compute_attack_map``: for the side that is about to move, which squares are
  attacked by the opponent, how many enemy pieces attack them and how dangerous
  that is for the defending side.
* ``get_legal_moves_from`` / ``group_move_scores``: the legal destinations of a
  selected piece and the engine's score for each destination after the move.

The module deliberately has no Tkinter or engine dependencies so the logic can
be unit-tested quickly and reused from other front ends.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import chess


# Material values in pawn units.  The king value is only used to make checks
# and king-controlled squares stand out; the king is never actually captured.
PIECE_VALUES: Dict[int, float] = {
    chess.PAWN: 1.0,
    chess.KNIGHT: 3.0,
    chess.BISHOP: 3.0,
    chess.ROOK: 5.0,
    chess.QUEEN: 9.0,
    chess.KING: 20.0,
}

PIECE_NAMES_CN: Dict[int, str] = {
    chess.PAWN: "兵",
    chess.KNIGHT: "马",
    chess.BISHOP: "象",
    chess.ROOK: "车",
    chess.QUEEN: "后",
    chess.KING: "王",
}

# A king can only attack adjacent squares and can never be won like a normal
# piece, so its "attacking value" is deliberately much smaller than the value
# of a king that is itself under attack/check.
ATTACKER_KING_VALUE = 4.0

# A risk raw value of this many pawns maps to the strongest (red) tint.
RISK_SATURATION = 16.0

# Engine mate scores are mapped to a very large cp-equivalent number so two
# moves can be compared without special-casing every call site.
MATE_SCORE = 3_000_000
MATE_STEP = 1_000


@dataclass(frozen=True)
class SquareRisk:
    """Attack information for one square, relative to the defending side."""

    square: int
    attacker_count: int
    attacker_value: float
    occupant_value: float
    risk: float  # 0.0 (harmless) .. 1.0 (very dangerous)


@dataclass(frozen=True)
class MoveTactics:
    """Cheap, board-only tactical facts about one legal move."""

    san: str = ""
    capture_symbol: Optional[str] = None
    capture_value: float = 0.0
    gives_check: bool = False
    gives_mate: bool = False
    is_fork: bool = False
    is_pin: bool = False
    is_threat: bool = False
    is_risky: bool = False
    risk_note: str = ""


@dataclass(frozen=True)
class MoveScore:
    """Engine score of one candidate move, always from the mover's perspective."""

    move: str
    to_square: int
    cp: Optional[int] = None
    mate: Optional[int] = None
    san: str = ""
    pv: Tuple[str, ...] = ()
    pv_san: Tuple[str, ...] = ()
    reply_san: str = ""
    capture_symbol: Optional[str] = None
    capture_value: float = 0.0
    gives_check: bool = False
    gives_mate: bool = False
    is_fork: bool = False
    is_pin: bool = False
    is_threat: bool = False
    is_risky: bool = False
    risk_note: str = ""

    @property
    def sort_key(self) -> float:
        return score_sort_key(self.cp, self.mate)

    @property
    def label(self) -> str:
        return format_score(self.cp, self.mate)

    @property
    def capture_name(self) -> str:
        if not self.capture_symbol:
            return ""
        try:
            piece_type = chess.Piece.from_symbol(self.capture_symbol).piece_type
            return PIECE_NAMES_CN.get(piece_type, "")
        except Exception:
            return ""

    @property
    def tactical_tokens(self) -> Tuple[str, ...]:
        tokens: List[str] = []
        if self.is_risky:
            tokens.append("!")
        if self.gives_mate:
            tokens.append("#")
        elif self.gives_check:
            tokens.append("+")
        if self.capture_symbol:
            tokens.append("×" + self.capture_name)
        if self.is_fork:
            tokens.append("叉")
        if self.is_pin:
            tokens.append("牵")
        if self.is_threat:
            tokens.append("胁")
        return tuple(tokens)

    @property
    def tactical_badge(self) -> str:
        tokens = self.tactical_tokens
        if not tokens:
            return ""
        shown = tokens[:4]
        return "".join(shown) + ("…" if len(tokens) > 4 else "")


def score_sort_key(cp: Optional[int], mate: Optional[int]) -> float:
    """Return a comparable number. Positive mate is best, negative mate worst."""
    if mate is not None:
        if mate > 0:
            # M1 > M2 > ... > any conversion score
            return float(MATE_SCORE - mate * MATE_STEP)
        # -M1 is worse than -M2.  More negative m gives a larger (better) key.
        return float(-MATE_SCORE - mate * MATE_STEP)
    return float(cp if cp is not None else 0)


def format_score(cp: Optional[int], mate: Optional[int], decimals: int = 2) -> str:
    """Format an engine score for a small board badge (mover's perspective)."""
    if mate is not None:
        return f"M{mate}" if mate > 0 else f"-M{abs(mate)}"
    if cp is None:
        return "?"
    return f"{cp / 100.0:+.{decimals}f}"


def quality_tier(
    cp: Optional[int],
    mate: Optional[int],
    best_cp: Optional[int],
    best_mate: Optional[int],
) -> int:
    """
    Map a candidate score to a 0..4 quality tier (0 = best, 4 = blunder).

    The tier is relative to the best candidate destination, not to the
    absolute evaluation, so a move that throws away most of the advantage is
    coloured as a mistake even if the final position is still slightly better.
    """
    if mate is not None:
        if mate > 0:
            return 0
        return 4

    if best_mate is not None:
        if best_mate > 0:
            # A forced mate for the mover was available; any normal move is
            # clearly inferior, even if it still evaluates well.
            return 2
        # The mover was getting mated along the best line; a quiet move that
        # avoids the forced mate is an improvement.
        return 0

    if cp is None:
        return 2

    delta = cp - (best_cp if best_cp is not None else 0)
    if delta >= -20:
        return 0
    if delta >= -75:
        return 1
    if delta >= -200:
        return 2
    if delta >= -500:
        return 3
    return 4


def _attacker_piece_value(piece: chess.Piece) -> float:
    # A king's material value is not meaningful in a capture exchange; use a
    # high number so "low-value attacker" warnings only refer to real pieces.
    if piece.piece_type == chess.KING:
        return 100.0
    return PIECE_VALUES.get(piece.piece_type, 0.0)


def _pinned_squares(board: chess.Board, color: chess.Color) -> set:
    result = set()
    try:
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if (
                piece is not None
                and piece.color == color
                and piece.piece_type != chess.KING
                and board.is_pinned(color, square)
            ):
                result.add(square)
    except Exception:
        return set()
    return result


def pv_to_san(
    board: chess.Board, pv_ucis: List[str], max_plies: int = 4
) -> List[str]:
    """Convert a UCI principal variation to SAN, stopping at the first invalid move."""
    result: List[str] = []
    try:
        work = board.copy(stack=False)
    except Exception:
        return result
    for raw in list(pv_ucis or [])[:max_plies]:
        try:
            move = chess.Move.from_uci(str(raw))
            if move not in work.legal_moves:
                break
            result.append(work.san(move))
            work.push(move)
        except Exception:
            break
    return result


def format_pv_san_line(
    board: chess.Board, pv_ucis: List[str], max_plies: int = 8
) -> str:
    """Format a PV as a move-numbered SAN line, e.g. ``1. e4 e5 2. Nf3``.

    A line starting with Black gets ``N...`` on its first move; later White
    moves get their move number and Black replies are appended directly.
    Invalid moves stop the line without raising.
    """
    try:
        work = board.copy(stack=False)
    except Exception:
        return ""
    tokens: List[str] = []
    for raw in list(pv_ucis or [])[:max_plies]:
        try:
            move = chess.Move.from_uci(str(raw))
            if move not in work.legal_moves:
                break
            san = work.san(move)
            if work.turn == chess.WHITE:
                tokens.append(f"{work.fullmove_number}. {san}")
            elif not tokens:
                tokens.append(f"{work.fullmove_number}... {san}")
            else:
                tokens.append(san)
            work.push(move)
        except Exception:
            break
    return " ".join(tokens)


def analyze_move_tactics(board: chess.Board, move: chess.Move) -> MoveTactics:
    """Compute tactical facts for one legal move using python-chess only.

    Everything here is static (about the position after the move), not a
    search.  The engine's MultiPV principal variation supplies the opponent's
    expected best reply separately.
    """
    try:
        if not board.is_valid() or move not in board.legal_moves:
            return MoveTactics()
        mover = board.turn
        opponent = not mover
        san = board.san(move)

        capture_symbol: Optional[str] = None
        capture_value = 0.0
        if board.is_capture(move):
            if board.is_en_passant(move):
                capture_symbol = "p" if mover == chess.WHITE else "P"
                capture_value = PIECE_VALUES.get(chess.PAWN, 1.0)
            else:
                captured = board.piece_at(move.to_square)
                if captured is not None:
                    capture_symbol = captured.symbol()
                    capture_value = PIECE_VALUES.get(captured.piece_type, 0.0)

        pinned_before = _pinned_squares(board, opponent)
        after = board.copy(stack=False)
        after.push(move)
        gives_check = after.is_check()
        gives_mate = after.is_checkmate()

        moved_piece = after.piece_at(move.to_square)
        moved_value = (
            PIECE_VALUES.get(moved_piece.piece_type, 0.0)
            if moved_piece is not None
            else 0.0
        )

        attackers = after.attackers(opponent, move.to_square)
        defenders = after.attackers(mover, move.to_square)
        attacker_values: List[float] = []
        for square in attackers:
            piece = after.piece_at(square)
            if piece is not None:
                attacker_values.append(_attacker_piece_value(piece))
        min_attacker = min(attacker_values) if attacker_values else None

        is_risky = (
            bool(attackers)
            and not gives_mate
            and (
                not defenders
                or (min_attacker is not None and min_attacker < moved_value)
            )
        )
        risk_note = ""
        if is_risky:
            if not defenders:
                risk_note = "无防守"
            elif min_attacker is not None and min_attacker < moved_value:
                risk_note = "被低子攻击"
            else:
                risk_note = "有风险"

        attacked_targets: List[Tuple[int, chess.Piece]] = []
        try:
            attacked_squares = after.attacks(move.to_square) & after.occupied_co[opponent]
            for square in attacked_squares:
                target = after.piece_at(square)
                if target is not None and target.piece_type != chess.KING:
                    attacked_targets.append((square, target))
        except Exception:
            attacked_targets = []

        major_targets = [
            (square, piece)
            for square, piece in attacked_targets
            if PIECE_VALUES.get(piece.piece_type, 0.0) >= 3.0
        ]
        is_fork = len(major_targets) >= 2 and not gives_mate

        threat_targets = []
        for target_square, target in attacked_targets:
            target_value = PIECE_VALUES.get(target.piece_type, 0.0)
            undefended = not bool(after.attackers(opponent, target_square))
            if target_value > moved_value or (target_value >= 3.0 and undefended):
                threat_targets.append((target_square, target))
        is_threat = bool(threat_targets) and not is_fork and not gives_mate

        is_pin = bool(_pinned_squares(after, opponent) - pinned_before)
        return MoveTactics(
            san=san,
            capture_symbol=capture_symbol,
            capture_value=capture_value,
            gives_check=gives_check,
            gives_mate=gives_mate,
            is_fork=is_fork,
            is_pin=is_pin,
            is_threat=is_threat,
            is_risky=is_risky,
            risk_note=risk_note,
        )
    except Exception:
        return MoveTactics()


def format_move_hint(score: MoveScore, prefix: str = "最佳") -> str:
    """One-line hint for a candidate move (used by the overlay status line)."""
    name = score.san or score.move
    parts = [f"{prefix} {name} {score.label}"]
    tokens = score.tactical_tokens
    if tokens:
        parts.append("".join(tokens))
    if score.gives_mate:
        parts.append("将杀")
    elif score.reply_san:
        parts.append(f"应:{score.reply_san}")
    if score.risk_note:
        parts.append(f"险:{score.risk_note}")
    return " · ".join(parts)


def format_move_card(score: MoveScore, prefix: str = "落点") -> Tuple[str, str]:
    """Two-line text for the hover card drawn directly on the board."""
    name = score.san or score.move
    title = f"{prefix} {name}  {score.label}"
    parts: List[str] = []
    tokens = score.tactical_tokens
    if tokens:
        parts.append("".join(tokens))
    if score.gives_mate:
        parts.append("将杀")
    elif score.reply_san:
        parts.append(f"对手应手: {score.reply_san}")
    else:
        parts.append("对手无应手")
    if score.risk_note:
        parts.append(f"风险: {score.risk_note}")
    return title, " · ".join(parts)


def compute_attack_map(
    board: chess.Board, defender_color: chess.Color
) -> Dict[int, SquareRisk]:
    """
    Return attack-risk information for every relevant square.

    ``defender_color`` is the side that is considering a move (normally
    ``board.turn``).  Each square that is either empty or occupied by a
    defending piece and attacked by at least one enemy piece is included.
    Squares occupied by the attacking side are skipped: the enemy attacking
    its own piece is not a threat.
    """
    attacker_color = not defender_color
    result: Dict[int, SquareRisk] = {}

    for square in chess.SQUARES:
        occupant = board.piece_at(square)
        if occupant is not None and occupant.color == attacker_color:
            continue

        attackers = board.attackers(attacker_color, square)
        if not attackers:
            continue

        attacker_value = 0.0
        for attacker_sq in attackers:
            attacker = board.piece_at(attacker_sq)
            if attacker is not None:
                if attacker.piece_type == chess.KING:
                    attacker_value += ATTACKER_KING_VALUE
                else:
                    attacker_value += PIECE_VALUES.get(attacker.piece_type, 0.0)

        occupant_value = 0.0
        if occupant is not None and occupant.color == defender_color:
            occupant_value = PIECE_VALUES.get(occupant.piece_type, 0.0)

        raw_risk = attacker_value + occupant_value
        risk = min(1.0, raw_risk / RISK_SATURATION)
        result[square] = SquareRisk(
            square=square,
            attacker_count=len(attackers),
            attacker_value=attacker_value,
            occupant_value=occupant_value,
            risk=risk,
        )

    return result


def get_legal_moves_from(
    board: chess.Board, from_square: Tuple[int, int]
) -> List[chess.Move]:
    """
    Return legal moves starting at (file, rank) for the side to move.

    An illegal custom/sandbox position can make python-chess raise; callers
    get an empty list instead of an exception.  The overlay must never crash
    because a user dragged pieces into impossible positions.
    """
    file_idx, rank_idx = from_square
    if not (0 <= file_idx <= 7 and 0 <= rank_idx <= 7):
        return []

    try:
        if not board.is_valid():
            return []
        square = chess.square(file_idx, rank_idx)
        piece = board.piece_at(square)
        if piece is None or piece.color != board.turn:
            return []
        return [move for move in board.legal_moves if move.from_square == square]
    except Exception:
        return []


def group_move_scores(
    top_moves: Optional[List[dict]],
    board: Optional[chess.Board] = None,
) -> Dict[int, MoveScore]:
    """
    Collapse engine MultiPV entries to one best score per destination square.

    Promotions produce several moves to the same destination (``e7e8q``,
    ``e7e8r``, ...).  Only the best-scoring one is shown on the board; that is
    also the move the overlay would prefer to execute.  The dictionary key is
    the python-chess square index of the destination.

    When ``board`` is supplied, tactical facts (capture/check/fork/pin/risk)
    and SAN versions of the engine's PV / expected reply are filled in as well.
    """
    result: Dict[int, MoveScore] = {}
    if not top_moves:
        return result

    for entry in top_moves:
        if not isinstance(entry, dict):
            continue
        uci = entry.get("Move") or entry.get("move")
        if not uci:
            continue
        cp = entry.get("Centipawn", entry.get("centipawn"))
        mate = entry.get("Mate", entry.get("mate"))
        try:
            move = chess.Move.from_uci(str(uci))
        except Exception:
            continue
        raw_pv = entry.get("PV", entry.get("pv", [])) or []
        try:
            pv_uci = tuple(str(item) for item in raw_pv)
        except Exception:
            pv_uci = ()
        if not pv_uci:
            pv_uci = (str(uci),)
        tactics = MoveTactics()
        pv_san: Tuple[str, ...] = ()
        if board is not None:
            try:
                tactics = analyze_move_tactics(board, move)
                pv_san = tuple(pv_to_san(board, list(pv_uci)))
            except Exception:
                tactics = MoveTactics()
                pv_san = ()
        reply_san = pv_san[1] if len(pv_san) > 1 else ""
        candidate = MoveScore(
            move=str(uci),
            to_square=move.to_square,
            cp=int(cp) if cp is not None else None,
            mate=int(mate) if mate is not None else None,
            san=tactics.san or (str(entry.get("San", entry.get("san", ""))) or ""),
            pv=pv_uci,
            pv_san=pv_san,
            reply_san=reply_san,
            capture_symbol=tactics.capture_symbol,
            capture_value=tactics.capture_value,
            gives_check=tactics.gives_check,
            gives_mate=tactics.gives_mate,
            is_fork=tactics.is_fork,
            is_pin=tactics.is_pin,
            is_threat=tactics.is_threat,
            is_risky=tactics.is_risky,
            risk_note=tactics.risk_note,
        )
        previous = result.get(candidate.to_square)
        if previous is None or candidate.sort_key > previous.sort_key:
            result[candidate.to_square] = candidate

    return result
