"""Review-mode game model and PGN/FEN/last-game helpers."""
from __future__ import annotations

import io
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import chess
import chess.pgn

from core.game_record import MoveRecord


LAST_GAME_FILENAME = ".last_game.json"
STANDARD_START_FEN = chess.STARTING_FEN


class ReviewError(ValueError):
    """Raised when a PGN/FEN/recent game cannot be used for review."""


@dataclass
class ReviewMove:
    uci: str
    san: str
    from_square: str
    to_square: str
    fen_before: str
    fen_after: str
    piece: str = "?"
    color: chess.Color = chess.WHITE
    captured: Optional[str] = None
    promotion: Optional[str] = None
    annotation: str = ""
    eval_best_cp: Optional[float] = None
    eval_played_cp: Optional[float] = None
    eval_loss_cp: Optional[float] = None
    is_edit: bool = False
    imported_annotation: str = ""


@dataclass
class ReviewGame:
    title: str
    source_kind: str  # "recent" | "pgn" | "fen"
    start_fen: str
    moves: List[ReviewMove] = field(default_factory=list)
    result: str = "*"
    headers: Dict[str, str] = field(default_factory=dict)
    saved_at: Optional[str] = None

    @property
    def total_plies(self) -> int:
        return len(self.moves)

    def fen_at(self, ply: int) -> str:
        if ply <= 0 or not self.moves:
            return self.start_fen
        if ply >= len(self.moves):
            return self.moves[-1].fen_after
        return self.moves[ply - 1].fen_after

    def move_at(self, ply: int) -> Optional[ReviewMove]:
        if 1 <= ply <= len(self.moves):
            return self.moves[ply - 1]
        return None

    def records_at(self, ply: int) -> List[MoveRecord]:
        """Move records up to a ply, for LLM context / export helpers."""
        result: List[MoveRecord] = []
        for move in self.moves[: max(0, min(ply, len(self.moves)))]:
            result.append(
                MoveRecord(
                    color=move.color,
                    from_square=move.from_square,
                    to_square=move.to_square,
                    piece=move.piece,
                    uci=move.uci,
                    san=move.san,
                    captured=move.captured,
                    promotion=move.promotion,
                    fen_before=move.fen_before,
                    fen_after=move.fen_after,
                    annotation=move.annotation,
                    is_edit=move.is_edit,
                )
            )
        return result

    def summary(self) -> str:
        return f"{self.title} · 共 {len(self.moves)} 步 · 结果 {self.result or '*'}"


def _capture_info(board: chess.Board, move: chess.Move):
    captured: Optional[str] = None
    if board.is_capture(move):
        if board.is_en_passant(move):
            captured = "p" if board.turn == chess.WHITE else "P"
        else:
            piece = board.piece_at(move.to_square)
            if piece is not None:
                captured = piece.symbol()
    return captured


def _review_move_from_board(board: chess.Board, move: chess.Move) -> ReviewMove:
    before = board.copy(stack=False)
    san = board.san(move)
    piece = board.piece_at(move.from_square)
    captured = _capture_info(board, move)
    promotion = chess.piece_symbol(move.promotion) if move.promotion else None
    board.push(move)
    return ReviewMove(
        uci=move.uci(),
        san=san,
        from_square=chess.square_name(move.from_square),
        to_square=chess.square_name(move.to_square),
        fen_before=before.fen(),
        fen_after=board.fen(),
        piece=piece.symbol() if piece is not None else "?",
        color=piece.color if piece is not None else before.turn,
        captured=captured,
        promotion=promotion,
    )


def record_from_board_move(board: chess.Board, move: chess.Move) -> MoveRecord:
    """Build a normal MoveRecord (with exact FENs) for a legal board move."""
    review_move = _review_move_from_board(board.copy(stack=False), move)
    return MoveRecord(
        color=review_move.color,
        from_square=review_move.from_square,
        to_square=review_move.to_square,
        piece=review_move.piece,
        uci=review_move.uci,
        san=review_move.san,
        captured=review_move.captured,
        promotion=review_move.promotion,
        fen_before=review_move.fen_before,
        fen_after=review_move.fen_after,
    )


def records_to_review_game(
    records: List[MoveRecord],
    title: str = "最近对局",
    result: Optional[str] = None,
    saved_at: Optional[str] = None,
    source_kind: str = "recent",
) -> ReviewGame:
    """Build an immutable review game from the normal-play move records."""
    if not records:
        return ReviewGame(
            title=title,
            source_kind=source_kind,
            start_fen=STANDARD_START_FEN,
            moves=[],
            result=result or "*",
            saved_at=saved_at,
        )
    start_fen = records[0].fen_before or STANDARD_START_FEN
    try:
        chess.Board(start_fen)
    except Exception:
        start_fen = STANDARD_START_FEN

    moves: List[ReviewMove] = []
    fallback_board = chess.Board(start_fen)
    for index, record in enumerate(records, 1):
        if getattr(record, "is_edit", False):
            fen_before = record.fen_before or fallback_board.fen()
            fen_after = record.fen_after
            if not fen_after:
                try:
                    fen_after = chess.Board(fen_before).fen()
                except Exception as exc:
                    raise ReviewError(
                        f"最近对局第 {index} 个编辑步骤无法复盘：{record.text}"
                    ) from exc
            moves.append(
                ReviewMove(
                    uci="",
                    san=record.san or "编辑局面",
                    from_square=record.from_square or "",
                    to_square=record.to_square or "",
                    fen_before=fen_before,
                    fen_after=fen_after,
                    piece=record.piece,
                    color=record.color,
                    is_edit=True,
                )
            )
            try:
                fallback_board = chess.Board(fen_after)
            except Exception:
                pass
            continue
        try:
            move = chess.Move.from_uci(record.uci)
        except Exception as exc:
            raise ReviewError(f"最近对局第 {index} 步走法无效：{record.uci}") from exc

        fen_before = record.fen_before or fallback_board.fen()
        try:
            work = chess.Board(fen_before)
        except Exception:
            work = fallback_board.copy(stack=False)
            fen_before = work.fen()
        if move not in work.legal_moves and work.turn != record.color:
            work.turn = record.color
        move_is_legal = move in work.legal_moves

        fen_after = record.fen_after
        if not fen_after:
            try:
                after_board = work.copy(stack=False)
                if move not in after_board.legal_moves:
                    raise ReviewError("走法不符合局面规则")
                after_board.push(move)
                fen_after = after_board.fen()
            except ReviewError as exc:
                raise ReviewError(
                    f"最近对局第 {index} 步无法复盘：{record.text}"
                ) from exc
            except Exception as exc:
                raise ReviewError(
                    f"最近对局第 {index} 步无法复盘：{record.text}"
                ) from exc

        if move_is_legal:
            san = work.san(move)
            piece = work.piece_at(move.from_square)
            piece_symbol = piece.symbol() if piece is not None else record.piece
            color = piece.color if piece is not None else record.color
            captured = _capture_info(work, move)
            promotion = (
                chess.piece_symbol(move.promotion) if move.promotion else None
            )
        else:
            san = record.san or record.uci
            piece_symbol = record.piece
            color = record.color
            captured = record.captured
            promotion = record.promotion
        moves.append(
            ReviewMove(
                uci=move.uci(),
                san=san,
                from_square=record.from_square,
                to_square=record.to_square,
                fen_before=fen_before,
                fen_after=fen_after,
                piece=piece_symbol,
                color=color,
                captured=captured,
                promotion=promotion,
            )
        )
        try:
            fallback_board = chess.Board(fen_after)
        except Exception:
            pass

    final_result = result
    if not final_result:
        try:
            final_board = chess.Board(moves[-1].fen_after)
            final_result = final_board.result() if final_board.is_game_over() else "*"
        except Exception:
            final_result = "*"
    return ReviewGame(
        title=title,
        source_kind=source_kind,
        start_fen=start_fen,
        moves=moves,
        result=final_result,
        saved_at=saved_at,
    )


def review_game_from_pgn(
    pgn_text: str,
    title: Optional[str] = None,
) -> ReviewGame:
    """Parse the mainline of one PGN game (including a custom setup FEN)."""
    if not pgn_text or not pgn_text.strip():
        raise ReviewError("PGN 内容为空")
    try:
        game = chess.pgn.read_game(io.StringIO(pgn_text))
    except Exception as exc:
        raise ReviewError(f"PGN 解析失败：{exc}") from exc
    if game is None:
        raise ReviewError("PGN 中没有可识别的对局")
    try:
        board = game.board()
    except Exception as exc:
        raise ReviewError(f"PGN 起始局面无效：{exc}") from exc
    if board is None or not board.is_valid():
        raise ReviewError("PGN 起始局面无效")
    start_fen = board.fen()
    moves: List[ReviewMove] = []
    try:
        for index, node in enumerate(game.mainline(), 1):
            move = node.move
            try:
                if move not in board.legal_moves:
                    raise ValueError("非法着法")
                moves.append(_review_move_from_board(board, move))
                moves[-1].annotation = next((v for k, v in QUALITY_NAGS.items() if k in node.nags), "")
                moves[-1].imported_annotation = moves[-1].annotation
            except Exception as exc:
                raise ReviewError(f"PGN 第 {index} 步无法解析：{exc}") from exc
    except ReviewError:
        raise
    if game.errors:
        first_error = "；".join(str(err) for err in game.errors[:2])
        raise ReviewError(f"PGN 解析失败：{first_error}")

    headers = dict(game.headers)
    if not title:
        white = (headers.get("White") or "").strip()
        black = (headers.get("Black") or "").strip()
        if white or black:
            title = f"{white or '白方'} vs {black or '黑方'}"
        else:
            title = "PGN 对局"
    result = headers.get("Result") or "*"
    return ReviewGame(
        title=title,
        source_kind="pgn",
        start_fen=start_fen,
        moves=moves,
        result=result,
        headers=headers,
    )


def review_game_from_fen(fen: str, title: str = "FEN 局面") -> ReviewGame:
    """Build a single-position review session from any legal FEN."""
    text = (fen or "").strip()
    if not text:
        raise ReviewError("FEN 不能为空")
    try:
        board = chess.Board(text)
    except Exception as exc:
        raise ReviewError(f"FEN 格式无效：{exc}") from exc
    if not board.is_valid():
        raise ReviewError("FEN 局面不合法（需要双方各有一个王，且不能是非法局面）")
    result = board.result() if board.is_game_over() else "*"
    return ReviewGame(
        title=title,
        source_kind="fen",
        start_fen=board.fen(),
        moves=[],
        result=result,
    )


def _record_to_dict(record: MoveRecord) -> Dict[str, object]:
    return {
        "color": "w" if record.color == chess.WHITE else "b",
        "from_square": record.from_square,
        "to_square": record.to_square,
        "piece": record.piece,
        "uci": record.uci,
        "san": record.san,
        "captured": record.captured,
        "promotion": record.promotion,
        "fen_before": record.fen_before,
        "fen_after": record.fen_after,
    }


def save_last_game(
    path: os.PathLike | str,
    records: List[MoveRecord],
    result: Optional[str] = None,
    saved_at: Optional[str] = None,
) -> bool:
    """Atomically archive the latest non-empty normal game as JSON."""
    if not records:
        return False
    path = Path(path)
    data = {
        "version": 1,
        "saved_at": saved_at or datetime.now().isoformat(timespec="seconds"),
        "start_fen": records[0].fen_before or STANDARD_START_FEN,
        "result": result or "*",
        "moves": [_record_to_dict(record) for record in records],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
    return True


def load_last_game(path: os.PathLike | str) -> Optional[ReviewGame]:
    """Load the archived latest game, returning None for a missing/bad file."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        records: List[MoveRecord] = []
        for item in data.get("moves") or []:
            color_text = str(item.get("color", "w")).lower()
            records.append(
                MoveRecord(
                    color=chess.WHITE if color_text.startswith("w") else chess.BLACK,
                    from_square=str(item.get("from_square", "")),
                    to_square=str(item.get("to_square", "")),
                    piece=str(item.get("piece", "?")),
                    uci=str(item.get("uci", "")),
                    san=item.get("san"),
                    captured=item.get("captured"),
                    promotion=item.get("promotion"),
                    fen_before=item.get("fen_before"),
                    fen_after=item.get("fen_after"),
                )
            )
        if not records:
            return None
        return records_to_review_game(
            records,
            title="最近对局",
            result=data.get("result") or None,
            saved_at=data.get("saved_at"),
        )
    except Exception:
        return None


def get_last_game_path(app_dir: Optional[os.PathLike | str] = None) -> Path:
    """Return ``<program directory>/.last_game.json``."""
    if app_dir is not None:
        return Path(app_dir) / LAST_GAME_FILENAME
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / LAST_GAME_FILENAME
    return Path(__file__).resolve().parent.parent / LAST_GAME_FILENAME


QUALITY_NAGS = {1: "!", 2: "?", 3: "!!", 4: "??"}


def review_game_to_pgn(game: ReviewGame) -> str:
    """Serialize the mainline of a review game to PGN text."""
    root = chess.pgn.Game()
    for key in ("Event", "Site", "Date", "Round", "White", "Black"):
        if game.headers.get(key):
            root.headers[key] = game.headers[key]
    if not root.headers.get("Event") or root.headers["Event"] == "?":
        root.headers["Event"] = "Chess Assistant Review"
    root.headers["Result"] = game.result or "*"
    try:
        start_board = chess.Board(game.start_fen)
    except Exception as exc:
        raise ReviewError(f"复盘起始局面无效：{exc}") from exc
    if start_board.fen() != chess.Board().fen():
        root.setup(start_board)
    board = start_board.copy(stack=False)
    node = root
    for index, review_move in enumerate(game.moves, 1):
        try:
            move = chess.Move.from_uci(review_move.uci)
            if review_move.is_edit or move not in board.legal_moves:
                raise ValueError("非法着法")
        except ValueError as exc:
            raise ReviewError(f"第 {index} 步无法表示为 PGN，请改用文本导出。") from exc
        node = node.add_variation(move)
        node.nags.update(k for k, v in QUALITY_NAGS.items() if v == review_move.annotation)
        board.push(move)
    return str(root).rstrip() + "\n"
