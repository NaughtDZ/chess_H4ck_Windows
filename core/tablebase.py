"""Syzygy endgame tablebase settings, validation and probing."""
from __future__ import annotations

import configparser
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import chess
import chess.syzygy


TABLEBASE_FILENAME = ".tablebase.ini"
SECTION = "tablebase"


@dataclass(frozen=True)
class TablebaseInfo:
    path: str
    max_pieces: int
    wdl_files: int
    dtz_files: int


@dataclass(frozen=True)
class TablebaseResult:
    fen: str
    pieces: int
    max_pieces: int
    wdl: int
    dtz: Optional[int]
    outcome: str
    text: str
    detail: str
    cursed: bool = False
    via_castling: bool = False


def get_tablebase_config_path(
    app_dir: Optional[os.PathLike | str] = None,
) -> Path:
    """Return ``<program directory>/.tablebase.ini``."""
    if app_dir is not None:
        return Path(app_dir) / TABLEBASE_FILENAME
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / TABLEBASE_FILENAME
    return Path(__file__).resolve().parent.parent / TABLEBASE_FILENAME


def load_tablebase_path(
    app_dir: Optional[os.PathLike | str] = None,
) -> str:
    path = get_tablebase_config_path(app_dir)
    if not path.exists():
        return ""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
        if parser.has_section(SECTION):
            return parser.get(SECTION, "path", fallback="").strip()
    except Exception:
        pass
    return ""


def save_tablebase_path(
    folder: str,
    app_dir: Optional[os.PathLike | str] = None,
) -> None:
    path = get_tablebase_config_path(app_dir)
    parser = configparser.ConfigParser(interpolation=None)
    parser[SECTION] = {"path": (folder or "").strip()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            parser.write(handle)
        os.replace(tmp_path, path)
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass


def tablebase_piece_count(filename: str) -> int:
    """Extract piece count from a Syzygy filename like ``KRPvKR.rtbw``."""
    stem = Path(filename).stem
    if "v" not in stem:
        return 0
    left, right = stem.split("v", 1)
    return sum(1 for ch in left + right if ch.isalpha() and ch not in {"v", "V"})


def scan_tablebase_directory(folder: Optional[str]) -> Optional[TablebaseInfo]:
    """Validate a folder and report its tablebase file coverage."""
    if not folder:
        return None
    path = Path(folder).expanduser()
    if not path.is_dir():
        return None
    wdl_files = 0
    dtz_files = 0
    max_pieces = 0
    try:
        entries = list(path.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.is_file():
            continue
        suffix = entry.suffix.lower()
        if suffix == ".rtbw":
            wdl_files += 1
        elif suffix == ".rtbz":
            dtz_files += 1
        else:
            continue
        max_pieces = max(max_pieces, tablebase_piece_count(entry.name))
    if wdl_files == 0:
        return None
    return TablebaseInfo(
        path=str(path.resolve()),
        max_pieces=max_pieces,
        wdl_files=wdl_files,
        dtz_files=dtz_files,
    )


def engine_tablebase_options(path: Optional[str]) -> Dict[str, Any]:
    """UCI options for Stockfish; empty path disables tablebases."""
    if path and Path(path).is_dir():
        return {
            "SyzygyPath": str(Path(path).resolve()),
            "SyzygyProbeDepth": 1,
            "Syzygy50MoveRule": True,
            "SyzygyProbeLimit": 7,
        }
    return {"SyzygyPath": "<empty>"}


class SyzygyTablebase:
    """Owns an opened python-chess Syzygy tablebase and thread-safe probes."""

    def __init__(self) -> None:
        self.path: Optional[str] = None
        self.info: Optional[TablebaseInfo] = None
        self._tb: Optional[chess.syzygy.Tablebase] = None
        self._lock = threading.RLock()
        self.last_reason: str = ""

    @property
    def is_loaded(self) -> bool:
        return self._tb is not None and self.info is not None

    def load(self, folder: str) -> Optional[TablebaseInfo]:
        info = scan_tablebase_directory(folder)
        if info is None:
            self.last_reason = "未找到可用的 .rtbw 残局库文件"
            return None
        try:
            tablebase = chess.syzygy.open_tablebase(info.path)
        except Exception as exc:
            self.last_reason = f"残局库加载失败：{exc}"
            return None
        with self._lock:
            old = self._tb
            self._tb = tablebase
            self.path = info.path
            self.info = info
            self.last_reason = ""
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        return info

    def clear(self) -> None:
        with self._lock:
            old = self._tb
            self._tb = None
            self.path = None
            self.info = None
            self.last_reason = ""
        if old is not None:
            try:
                old.close()
            except Exception:
                pass

    def close(self) -> None:
        self.clear()

    def probe(self, fen: str) -> Optional[TablebaseResult]:
        """Return WDL/DTZ for the position, or None with ``last_reason``."""
        try:
            board = chess.Board(fen)
        except Exception:
            self.last_reason = "当前局面 FEN 无效"
            return None
        if not board.is_valid():
            self.last_reason = "当前局面不合法"
            return None
        with self._lock:
            tb = self._tb
            info = self.info
            if tb is None or info is None:
                self.last_reason = "尚未加载 Syzygy 残局库"
                return None
            pieces = len(board.piece_map())
            if pieces > info.max_pieces:
                self.last_reason = (
                    f"残局库最多支持 {info.max_pieces} 子，当前局面 {pieces} 子"
                )
                return None
            if board.castling_rights:
                result = self._probe_castling(tb, board, pieces, info.max_pieces)
                if result is not None:
                    self.last_reason = ""
                    return result
                self.last_reason = (
                    "残局库不覆盖仍保留易位权的局面；走子失去易位权后生效"
                )
                return None
            try:
                wdl = tb.probe_wdl(board)
                try:
                    dtz = tb.probe_dtz(board)
                except (KeyError, ValueError, OSError):
                    dtz = None
            except KeyError:
                self.last_reason = "当前局面缺少对应的 Syzygy 残局库文件"
                return None
            except Exception as exc:
                self.last_reason = f"残局库查询失败：{exc}"
                return None
            self.last_reason = ""
            return self._make_result(
                board, wdl, dtz, pieces, info.max_pieces, False
            )

    def _probe_castling(
        self,
        tb: chess.syzygy.Tablebase,
        board: chess.Board,
        pieces: int,
        max_pieces: int,
    ) -> Optional[TablebaseResult]:
        """Resolve rare castling positions when every legal move clears rights."""
        moves = list(board.legal_moves)
        if not moves:
            return None
        values = []
        for move in moves:
            child = board.copy(stack=False)
            child.push(move)
            if child.castling_rights:
                return None
            try:
                child_wdl = tb.probe_wdl(child)
            except Exception:
                return None
            values.append(-child_wdl)
        best = max(values)
        return self._make_result(
            board, best, None, pieces, max_pieces, True
        )

    @staticmethod
    def _make_result(
        board: chess.Board,
        wdl: int,
        dtz: Optional[int],
        pieces: int,
        max_pieces: int,
        via_castling: bool,
    ) -> TablebaseResult:
        fen = board.fen()
        if wdl == 0:
            return TablebaseResult(
                fen=fen,
                pieces=pieces,
                max_pieces=max_pieces,
                wdl=0,
                dtz=0 if dtz == 0 else dtz,
                outcome="和棋",
                text="TB 和棋",
                detail=(
                    f"Syzygy 残局库：和棋（{pieces} 子"
                    + ("，通过清除易位权确认" if via_castling else "")
                    + "）"
                ),
                via_castling=via_castling,
            )
        winner = board.turn if wdl > 0 else not board.turn
        winner_is_white = winner == chess.WHITE
        outcome = "白胜" if winner_is_white else "黑胜"
        cursed = abs(wdl) == 1
        star = "*" if cursed else ""
        dtz_text = (
            f" · DTZ {abs(dtz)}" if dtz is not None and dtz != 0 else ""
        )
        detail_dtz = (
            f"，DTZ {abs(dtz)}" if dtz is not None and dtz != 0 else ""
        )
        who = "白方" if winner_is_white else "黑方"
        if cursed:
            detail = (
                f"Syzygy 残局库：{who}胜势，但 50 步规则下理论可和"
                f"（{pieces} 子{detail_dtz}）"
            )
        else:
            detail = (
                f"Syzygy 残局库：{who}必胜"
                f"（{pieces} 子{detail_dtz}）"
            )
        if via_castling:
            detail += "；通过一步合法走子清除易位权后确认"
        return TablebaseResult(
            fen=fen,
            pieces=pieces,
            max_pieces=max_pieces,
            wdl=wdl,
            dtz=dtz,
            outcome=outcome,
            text=f"TB {outcome}{star}{dtz_text}",
            detail=detail,
            cursed=cursed,
            via_castling=via_castling,
        )
