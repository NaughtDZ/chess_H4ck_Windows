"""Background full-game Stockfish analysis for review move annotations."""
from __future__ import annotations

import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Optional

import chess
import chess.engine

import config
from core.analysis import analyze_move_tactics
from core.review import ReviewGame
from core.tablebase import engine_tablebase_options, load_tablebase_path


ProgressCallback = Callable[[int, int, str, Optional[float]], None]

MATE_BASE_CP = 10_000.0
MATE_STEP_CP = 10.0
BLUNDER_LOSS_CP = 300.0
MISTAKE_LOSS_CP = 100.0
BEST_TOLERANCE_CP = 15.0
GOOD_GAP_CP = 80.0
BRILLIANT_GAP_CP = 120.0
BRILLIANT_FORCE_GAP_CP = 250.0


def score_to_centipawns(score: chess.engine.PovScore, color: chess.Color) -> float:
    """Convert an engine score to mover-POV centipawns with mate handling."""
    pov = score.pov(color)
    if pov.is_mate():
        mate = pov.mate()
        if mate is None:
            return 0.0
        mate = int(mate)
        if mate > 0:
            return MATE_BASE_CP - mate * MATE_STEP_CP
        # Being mated later is better than being mated sooner.
        return -MATE_BASE_CP - mate * MATE_STEP_CP
    cp = pov.score()
    return float(cp) if cp is not None else 0.0


def classify_move_annotation(
    loss_cp: Optional[float],
    gap_cp: Optional[float] = None,
    is_risky: bool = False,
) -> str:
    """Classify a move from engine centipawn loss (mover's perspective).

    Heuristics:
    - ``??``: loses at least 3 pawns versus the best move.
    - ``?``: loses at least 1 pawn.
    - ``!``: played best (within 15 cp) and is clearly better than the
      second-best move (gap >= 80 cp).
    - ``!!``: best move with a >= 120 cp gap and a risky/sacrificial landing
      square, or a >= 250 cp gap to the second-best move.
    """
    if loss_cp is None:
        return ""
    loss = max(0.0, float(loss_cp))
    if loss >= BLUNDER_LOSS_CP:
        return "??"
    if loss >= MISTAKE_LOSS_CP:
        return "?"
    if loss > BEST_TOLERANCE_CP or gap_cp is None:
        return ""
    gap = float(gap_cp)
    if gap >= BRILLIANT_FORCE_GAP_CP or (
        gap >= BRILLIANT_GAP_CP and is_risky
    ):
        return "!!"
    if gap >= GOOD_GAP_CP:
        return "!"
    return ""


def _open_engine() -> chess.engine.SimpleEngine:
    popen_kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        engine = chess.engine.SimpleEngine.popen_uci(
            config.STOCKFISH_PATH, **popen_kwargs
        )
    except TypeError:
        engine = chess.engine.SimpleEngine.popen_uci(config.STOCKFISH_PATH)
    try:
        engine.configure(
            {
                "Threads": config.REVIEW_ANALYSIS_THREADS,
                "Hash": config.REVIEW_ANALYSIS_HASH_MB,
            }
        )
    except Exception:
        pass
    try:
        engine.configure(engine_tablebase_options(load_tablebase_path()))
    except Exception:
        pass
    return engine


def _info_cp(info: Any, mover: chess.Color) -> Optional[float]:
    if not isinstance(info, dict):
        return None
    score = info.get("score")
    if score is None:
        return None
    try:
        return score_to_centipawns(score, mover)
    except Exception:
        return None


def analyze_game_for_annotations(
    game: ReviewGame,
    on_progress: Optional[ProgressCallback] = None,
    stop_event: Optional[threading.Event] = None,
    engine: Any = None,
    depth: Optional[int] = None,
    time_limit: Optional[float] = None,
) -> None:
    """Analyze every mainline move and fill ReviewMove.annotation fields.

    ``engine`` is injectable for tests; when omitted a separate full-strength
    Stockfish process is started and closed.  Interactive analysis uses its
    own EngineWorker, so this never blocks move scoring or the UI.
    """
    moves = game.moves
    if not moves:
        return
    owns_engine = engine is None
    if owns_engine:
        engine = _open_engine()
    limit = chess.engine.Limit(
        depth=depth if depth is not None else config.REVIEW_ANALYSIS_DEPTH,
        time=(
            time_limit
            if time_limit is not None
            else config.REVIEW_ANALYSIS_TIME_LIMIT_MS / 1000.0
        ),
    )
    try:
        total = len(moves)
        for index, review_move in enumerate(moves, 1):
            if stop_event is not None and stop_event.is_set():
                break
            review_move.annotation = ""
            review_move.eval_best_cp = None
            review_move.eval_played_cp = None
            review_move.eval_loss_cp = None
            board = None
            move = None
            try:
                if review_move.is_edit or not review_move.uci:
                    raise ValueError("edit event")
                board = chess.Board(review_move.fen_before)
                if not board.is_valid():
                    raise ValueError("invalid position")
                move = chess.Move.from_uci(review_move.uci)
                if move not in board.legal_moves:
                    raise ValueError("illegal move")
            except Exception:
                # Sandbox edit events / free moves may not be legal chess
                # moves.  Leave them unannotated instead of aborting the
                # whole review pass.
                if on_progress is not None:
                    try:
                        on_progress(index, total, "", None)
                    except Exception:
                        pass
                if stop_event is not None and stop_event.is_set():
                    break
                continue

            infos = engine.analyse(board, limit, multipv=2)
            if isinstance(infos, dict):
                infos = [infos]
            scored: List[dict] = []
            for info in infos or []:
                if (
                    isinstance(info, dict)
                    and info.get("score") is not None
                    and (info.get("pv") or [])
                ):
                    scored.append(info)
            if not scored:
                raise ValueError(f"第 {index} 步没有得到引擎评分")
            scored.sort(key=lambda item: int(item.get("multipv", 999)))

            best_cp = _info_cp(scored[0], board.turn)
            second_cp = _info_cp(scored[1], board.turn) if len(scored) > 1 else None
            played_info = None
            for info in scored:
                pv = info.get("pv") or []
                if pv and pv[0] == move:
                    played_info = info
                    break
            if played_info is not None:
                played_cp = _info_cp(played_info, board.turn)
            else:
                played_info = engine.analyse(board, limit, root_moves=[move])
                if isinstance(played_info, list):
                    played_info = played_info[0] if played_info else None
                played_cp = _info_cp(played_info, board.turn)

            if best_cp is None or played_cp is None:
                raise ValueError(f"第 {index} 步没有得到引擎评分")
            loss_cp = max(0.0, best_cp - played_cp)
            # Positive when the played (best) move is clearly ahead of the
            # alternative; a worse played move gives a negative gap.
            gap_cp = (
                played_cp - second_cp if second_cp is not None else None
            )
            try:
                is_risky = bool(analyze_move_tactics(board, move).is_risky)
            except Exception:
                is_risky = False
            annotation = classify_move_annotation(loss_cp, gap_cp, is_risky)
            review_move.eval_best_cp = best_cp
            review_move.eval_played_cp = played_cp
            review_move.eval_loss_cp = loss_cp
            review_move.annotation = annotation
            if on_progress is not None:
                try:
                    on_progress(index, total, annotation, loss_cp)
                except Exception:
                    pass
            if stop_event is not None and stop_event.is_set():
                break
    finally:
        if owns_engine:
            try:
                engine.quit()
            except Exception:
                pass
