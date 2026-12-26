"""On-demand deep analysis using a separate full-strength Stockfish process."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

import chess
import chess.engine

import config
from core.tablebase import engine_tablebase_options, load_tablebase_path


DeepCallback = Callable[[int, Dict[str, Any]], None]
DeepErrorCallback = Callable[[int, str], None]


def _open_engine() -> chess.engine.SimpleEngine:
    popen_kwargs = {}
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
                "Threads": config.DEEP_ANALYSIS_THREADS,
                "Hash": config.DEEP_ANALYSIS_HASH_MB,
                "UCI_LimitStrength": False,
            }
        )
    except Exception:
        pass
    try:
        engine.configure(engine_tablebase_options(load_tablebase_path()))
    except Exception:
        pass
    return engine


def parse_deep_info(
    board: chess.Board,
    info: Dict[str, Any],
    elapsed: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Convert a python-chess Info dict to a JSON-friendly UI snapshot."""
    if not isinstance(info, dict):
        return None
    depth = info.get("depth")
    score = info.get("score")
    pv = info.get("pv") or []
    if depth is None and score is None and not pv:
        return None
    white_mate = None
    white_cp = None
    eval_str = "分析中"
    if score is not None:
        white_score = score.white()
        if white_score.is_mate():
            white_mate = white_score.mate()
            eval_str = f"杀棋 #{white_mate}"
        elif white_score.score() is not None:
            white_cp = int(white_score.score())
            eval_str = f"{white_cp / 100.0:+.2f}"
        else:
            eval_str = "分析中"
    best_move = None
    from_sq = None
    to_sq = None
    if pv:
        best_move = pv[0].uci()
        if len(best_move) >= 4:
            from_sq = best_move[:2]
            to_sq = best_move[2:4]
    return {
        "fen": board.fen(),
        "depth": depth,
        "seldepth": info.get("seldepth"),
        "white_mate": white_mate,
        "white_cp": white_cp,
        "eval_str": eval_str,
        "best_move": best_move,
        "from_sq": from_sq,
        "to_sq": to_sq,
        "pv": [move.uci() for move in pv],
        "nodes": info.get("nodes"),
        "nps": info.get("nps"),
        "elapsed": elapsed,
    }


class DeepAnalysisWorker:
    """Run deep analysis off the Tk thread with progress and cancellation."""

    def __init__(
        self,
        on_progress: Optional[DeepCallback] = None,
        on_done: Optional[DeepCallback] = None,
        on_error: Optional[DeepErrorCallback] = None,
        on_cancelled: Optional[Callable[[int], None]] = None,
    ):
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.on_cancelled = on_cancelled
        self._lock = threading.Lock()
        self._job_counter = 0
        self._stop_event: Optional[threading.Event] = None
        self._analysis = None
        self._thread: Optional[threading.Thread] = None

    def start(
        self,
        fen: str,
        time_limit_s: Optional[float] = None,
        depth: Optional[int] = None,
    ) -> int:
        """Start a deep search and return its job id (callbacks carry the id)."""
        self.stop()
        self._job_counter += 1
        job_id = self._job_counter
        stop_event = threading.Event()
        self._stop_event = stop_event
        limit_time = (
            float(time_limit_s)
            if time_limit_s is not None
            else config.DEEP_ANALYSIS_TIME_LIMIT_MS / 1000.0
        )
        limit_depth = (
            int(depth) if depth is not None else int(config.DEEP_ANALYSIS_DEPTH)
        )
        thread = threading.Thread(
            target=self._run,
            args=(job_id, fen, limit_time, limit_depth, stop_event),
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return job_id

    def stop(self) -> None:
        with self._lock:
            stop_event = self._stop_event
            analysis = self._analysis
        if stop_event is not None:
            stop_event.set()
        if analysis is not None:
            try:
                analysis.stop()
            except Exception:
                pass
        self._stop_event = None

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    @staticmethod
    def _safe(callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception as exc:
            print(f"[Deep] callback error: {exc}")

    def _run(
        self,
        job_id: int,
        fen: str,
        time_limit_s: float,
        depth: int,
        stop_event: threading.Event,
    ) -> None:
        engine = None
        current_analysis = None
        try:
            board = chess.Board(fen)
            if not board.is_valid():
                self._safe(self.on_error, job_id, "当前局面不合法，无法深度分析")
                return
            if board.is_game_over():
                self._safe(self.on_error, job_id, "当前对局已经结束")
                return
            engine = _open_engine()
            limit = chess.engine.Limit(time=time_limit_s, depth=depth)
            started = time.monotonic()
            last_info: Optional[Dict[str, Any]] = None
            last_emit = 0.0
            last_depth = None
            with engine.analysis(board, limit) as analysis:
                current_analysis = analysis
                with self._lock:
                    self._analysis = analysis
                if stop_event.is_set():
                    analysis.stop()
                while not stop_event.is_set():
                    try:
                        info = analysis.get()
                    except chess.engine.AnalysisComplete:
                        break
                    except Exception:
                        if stop_event.is_set():
                            break
                        raise
                    parsed = parse_deep_info(
                        board, info, time.monotonic() - started
                    )
                    if parsed is None:
                        continue
                    last_info = parsed
                    now = time.monotonic()
                    progress_due = (
                        parsed.get("depth") != last_depth
                        or now - last_emit >= 0.2
                        or parsed.get("white_mate") is not None
                    )
                    if progress_due and not stop_event.is_set():
                        self._safe(self.on_progress, job_id, parsed)
                        last_depth = parsed.get("depth")
                        last_emit = now
                    if parsed.get("white_mate") is not None:
                        # A proven mate is a terminal answer; stop searching
                        # early instead of waiting out the full time budget.
                        analysis.stop()
                        break
                if last_info is None:
                    try:
                        raw_final = analysis.info
                    except Exception:
                        raw_final = {}
                    last_info = parse_deep_info(
                        board, raw_final, time.monotonic() - started
                    )
                try:
                    analysis.wait()
                except Exception:
                    pass
            if stop_event.is_set():
                self._safe(self.on_cancelled, job_id)
                return
            if last_info is None:
                self._safe(self.on_error, job_id, "没有得到分析结果")
                return
            last_info["elapsed"] = time.monotonic() - started
            self._safe(self.on_done, job_id, last_info)
        except Exception as exc:
            if stop_event.is_set():
                self._safe(self.on_cancelled, job_id)
            else:
                self._safe(self.on_error, job_id, str(exc))
        finally:
            with self._lock:
                if self._analysis is current_analysis:
                    self._analysis = None
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass
            if self._thread is threading.current_thread():
                self._thread = None
