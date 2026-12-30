"""
Stockfish AI Engine worker module.
Runs in a background thread to prevent GUI freezes.
Provides real-time best move suggestions and position evaluations, plus
per-destination scoring of the selected piece's candidate moves.

The engine is driven through python-chess's UCI client (``chess.engine``),
which supports multi-PV analysis restricted to a set of root moves.  That is
what makes it possible to score exactly the destinations of the selected piece
instead of the engine's overall top-N moves.
"""
import os
import sys
import subprocess
import queue
import threading
from typing import Callable, Optional, Dict, Any, List
import chess
import chess.engine

import config
from core.analysis import group_move_scores, MoveScore
from core.tablebase import engine_tablebase_options


def strength_options(
    unlimited: bool,
    elo: int,
    elo_min: int,
    elo_max: int,
) -> Dict[str, Any]:
    """Translate the UI strength setting into Stockfish UCI options.

    Stockfish has no "max strength" UCI_Elo value: full strength is obtained by
    disabling UCI_LimitStrength.  When limiting is enabled, UCI_Elo is clamped
    to the range the running engine actually reports.
    """
    if unlimited:
        return {"UCI_LimitStrength": False}
    try:
        value = int(elo)
    except (TypeError, ValueError):
        value = elo_min
    value = max(int(elo_min), min(int(elo_max), value))
    return {"UCI_LimitStrength": True, "UCI_Elo": value}


def analysis_limit(unlimited: bool) -> chess.engine.Limit:
    """Fixed main-analysis budget for the selected strength mode."""
    if unlimited:
        return chess.engine.Limit(
            depth=config.ENGINE_UNLIMITED_DEPTH,
            time=config.ENGINE_UNLIMITED_TIME_LIMIT_MS / 1000.0,
        )
    return chess.engine.Limit(
        depth=config.ENGINE_DEFAULT_DEPTH,
        time=config.ENGINE_TIME_LIMIT_MS / 1000.0,
    )


def move_eval_limit(unlimited: bool) -> chess.engine.Limit:
    """Fixed per-destination MultiPV budget, with a hard time cap."""
    if unlimited:
        return chess.engine.Limit(
            depth=config.ENGINE_UNLIMITED_MOVE_EVAL_DEPTH,
            time=config.ENGINE_UNLIMITED_MOVE_EVAL_TIME_LIMIT_MS / 1000.0,
        )
    return chess.engine.Limit(
        depth=config.ENGINE_MOVE_EVAL_DEPTH,
        time=config.ENGINE_MOVE_EVAL_TIME_LIMIT_MS / 1000.0,
    )


# Prevent any background child processes (Stockfish) from opening CMD/console windows
if sys.platform == "win32":
    _orig_popen = subprocess.Popen
    def _hidden_popen(*args, **kwargs):
        if "creationflags" not in kwargs:
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        if "startupinfo" not in kwargs:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = si
        return _orig_popen(*args, **kwargs)
    subprocess.Popen = _hidden_popen


class EngineWorker:
    def __init__(
        self,
        callback: Optional[Callable[[Optional[str], str, Optional[str], Optional[str]], None]] = None,
        move_score_callback: Optional[
            Callable[[int, str, str, Dict[int, MoveScore], Optional[str]], None]
        ] = None,
    ):
        """
        :param callback: Function called on the worker thread with
                         (best_move, eval_str, from_sq, to_sq) for the main analysis.
        :param move_score_callback: Function called on the worker thread with
                         (request_id, fen, from_square, scores_by_square, error)
                         after scoring the destination squares of one piece.
        """
        self.callback = callback
        self.move_score_callback = move_score_callback
        self._queue: "queue.Queue[Optional[tuple]]" = queue.Queue()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self._lock = threading.Lock()
        self.latest_best_move: Optional[str] = None
        self.latest_from_sq: Optional[str] = None
        self.latest_to_sq: Optional[str] = None
        self.latest_eval_str: str = "就绪"
        self.latest_analysis_fen: Optional[str] = None
        self.latest_pv: List[str] = []
        # Top MultiPV lines for the most recent main analysis.  Each entry is
        # {"pv": [uci, ...], "depth": int|None, "white_cp": int|None,
        #  "white_mate": int|None}; review mode uses three of them.
        self.latest_analysis_lines: List[Dict[str, Any]] = []
        # AI playing strength.  Stockfish reports its real UCI_Elo range at
        # startup; these values are fallbacks until then.
        self.ai_unlimited: bool = bool(config.DEFAULT_AI_UNLIMITED)
        self.ai_elo: int = int(config.DEFAULT_AI_ELO)
        self.elo_min: int = int(config.ENGINE_ELO_MIN)
        self.elo_max: int = int(config.ENGINE_ELO_MAX)
        self.applied_strength_options: Optional[Dict[str, Any]] = None
        self.engine_threads: int = int(config.ENGINE_THREADS)
        self.engine_hash_mb: int = int(config.ENGINE_HASH_MB)
        self.tablebase_path: Optional[str] = None
        self.applied_tablebase_path: Optional[str] = None

    @property
    def is_running(self) -> bool:
        """True once a Stockfish process has been initialised successfully."""
        return self._running and self._engine is not None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> bool:
        """Start the background analysis worker thread."""
        if self._running:
            return True

        if not os.path.exists(config.STOCKFISH_PATH):
            print(f"[Engine] Error: Stockfish not found at {config.STOCKFISH_PATH}")
            return False

        try:
            if not self._init_engine():
                return False
            self._running = True
            self._thread = threading.Thread(target=self._worker_loop, daemon=True)
            self._thread.start()
            print("[Engine] Stockfish engine successfully initialized and running.")
            return True
        except Exception as e:
            print(f"[Engine] Exception initializing Stockfish: {e}")
            return False

    def stop(self) -> None:
        """Stop worker and release engine resources."""
        self._running = False
        self._queue.put(None)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        engine = self._engine
        self._engine = None
        if engine is not None:
            try:
                engine.quit()
            except Exception:
                try:
                    engine.close()
                except Exception:
                    pass

    def _init_engine(self) -> bool:
        """Create or re-create the python-chess UCI engine instance."""
        try:
            old_engine = self._engine
            self._engine = None
            if old_engine is not None:
                try:
                    old_engine.quit()
                except Exception:
                    pass

            popen_kwargs: Dict[str, Any] = {}
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            try:
                engine = chess.engine.SimpleEngine.popen_uci(
                    config.STOCKFISH_PATH, **popen_kwargs
                )
            except TypeError:
                # Older Python / python-chess combinations may not forward
                # creationflags through asyncio subprocess handling.  The
                # module-level Popen wrapper still hides the console window.
                if not popen_kwargs:
                    raise
                engine = chess.engine.SimpleEngine.popen_uci(config.STOCKFISH_PATH)
            try:
                engine.configure({
                    "Threads": self.engine_threads,
                    "Hash": self.engine_hash_mb,
                })
            except Exception:
                pass
            self._read_engine_strength_bounds(engine)
            self._apply_strength_options(engine)
            self.applied_tablebase_path = None
            self._apply_tablebase_options(engine)
            self._engine = engine
            return True
        except Exception as e:
            print(f"[Engine] Error initializing Stockfish: {e}")
            return False

    # Public compatibility alias (used by older code paths/tests)
    _init_stockfish = _init_engine

    def _read_engine_strength_bounds(self, engine) -> None:
        """Read the actual UCI_Elo spin range reported by the running engine."""
        try:
            elo_opt = engine.options.get("UCI_Elo")
            if elo_opt is not None:
                self.elo_min = int(getattr(elo_opt, "min", self.elo_min))
                self.elo_max = int(getattr(elo_opt, "max", self.elo_max))
        except Exception:
            pass

    def _apply_strength_options(self, engine=None) -> None:
        engine = engine or self._engine
        if engine is None:
            return
        options = strength_options(
            self.ai_unlimited, self.ai_elo, self.elo_min, self.elo_max
        )
        try:
            engine.configure(options)
            self.applied_strength_options = dict(options)
        except Exception as e:
            print(f"[Engine] Failed to apply AI strength options: {e}")

    def get_elo_bounds(self):
        """Return the UCI_Elo range of the running engine."""
        return self.elo_min, self.elo_max

    def set_strength(self, unlimited: bool, elo: int) -> None:
        """Queue an AI strength update for the worker thread.

        The engine options are changed on the worker thread so a GUI click
        never blocks while an analyse() call is in progress.
        """
        self.ai_unlimited = bool(unlimited)
        try:
            self.ai_elo = int(elo)
        except (TypeError, ValueError):
            self.ai_elo = int(config.DEFAULT_AI_ELO)
        self._discard_pending_tasks({"set_strength"})
        self._queue.put(("set_strength", self.ai_unlimited, self.ai_elo))

    def _apply_resource_options(self, engine=None) -> None:
        """Apply Threads/Hash to the running engine."""
        engine = engine or self._engine
        if engine is None:
            return
        try:
            engine.configure(
                {
                    "Threads": int(self.engine_threads),
                    "Hash": int(self.engine_hash_mb),
                }
            )
        except Exception as exc:
            print(f"[Engine] Failed to apply engine resource options: {exc}")

    def set_resources(self, threads: int, hash_mb: int) -> None:
        """Queue a Threads/Hash update for the worker thread."""
        try:
            self.engine_threads = int(threads)
        except (TypeError, ValueError):
            self.engine_threads = int(config.ENGINE_THREADS)
        try:
            self.engine_hash_mb = int(hash_mb)
        except (TypeError, ValueError):
            self.engine_hash_mb = int(config.ENGINE_HASH_MB)
        self._discard_pending_tasks({"set_resources"})
        self._queue.put(
            ("set_resources", self.engine_threads, self.engine_hash_mb)
        )

    def set_tablebase_path(self, path: Optional[str]) -> None:
        """Change Syzygy path; options are applied on the worker thread."""
        self.tablebase_path = path or None
        self.applied_tablebase_path = None

    def _apply_tablebase_options(self, engine=None) -> None:
        engine = engine or self._engine
        if engine is None:
            return
        if self.applied_tablebase_path == self.tablebase_path:
            return
        options = engine_tablebase_options(self.tablebase_path)
        try:
            engine.configure(options)
            self.applied_tablebase_path = self.tablebase_path
        except Exception as exc:
            print(f"[Engine] Failed to apply Syzygy options: {exc}")

    # ------------------------------------------------------------------
    # Request queue
    # ------------------------------------------------------------------

    def _discard_pending_tasks(self, kinds: Optional[set] = None) -> None:
        """
        Drop outdated queued tasks so analysis stays real-time.

        ``kinds`` limits the removal to tasks of those kinds (e.g. only
        ``"move_scores"``).  ``None`` drops every pending task.  The stop
        sentinel (``None``) is always preserved.
        """
        kept = []
        while True:
            try:
                task = self._queue.get_nowait()
            except queue.Empty:
                break
            if task is None:
                kept.append(task)
            elif kinds is None and task[0] in {"set_strength", "set_resources"}:
                # Strength/resource changes are configuration, not stale
                # analysis. Keep them when a new position discards queued work.
                kept.append(task)
            elif kinds is None or task[0] in kinds:
                continue
            else:
                kept.append(task)
        for task in kept:
            self._queue.put(task)

    def request_analysis(
        self, fen: str, is_bottom_turn: bool, multipv: int = 1
    ) -> None:
        """
        Queue a new position for analysis.
        Clears pending outdated requests to keep analysis real-time.

        ``multipv`` > 1 asks Stockfish for several candidate lines in the
        same search (review mode uses 3); the normal live hint stays at 1.
        """
        try:
            line_count = max(1, min(5, int(multipv)))
        except (TypeError, ValueError):
            line_count = 1
        self._discard_pending_tasks()
        self._queue.put(("analysis", fen, is_bottom_turn, line_count))

    def request_move_scores(
        self,
        fen: str,
        from_square: str,
        moves: List[str],
        request_id: int,
    ) -> None:
        """
        Queue a request that scores every candidate destination of one piece.

        ``moves`` are UCI move strings of the selected piece (including all
        promotion variants).  The result is one best score per destination
        square and is delivered through ``move_score_callback``.
        """
        # Only replace an older score request; keep a pending analysis of the
        # current position so the status bar still receives its update.
        self._discard_pending_tasks({"move_scores"})
        self._queue.put(("move_scores", fen, from_square, list(moves), request_id))

    def cancel_move_scores(self) -> None:
        """Remove pending (not yet running) score requests."""
        self._discard_pending_tasks({"move_scores"})

    def _worker_loop(self) -> None:
        """Background worker thread loop."""
        while self._running:
            try:
                task = self._queue.get(timeout=0.2)
                if task is None or not self._running:
                    break

                kind = task[0]
                if kind == "analysis":
                    if len(task) >= 4:
                        _, fen, is_bottom_turn, multipv = task[:4]
                    else:
                        _, fen, is_bottom_turn = task[:3]
                        multipv = 1
                    self._perform_analysis(fen, is_bottom_turn, multipv)
                elif kind == "set_strength":
                    _, unlimited, elo = task
                    self.ai_unlimited = unlimited
                    self.ai_elo = elo
                    self._apply_strength_options()
                elif kind == "set_resources":
                    _, threads, hash_mb = task
                    self.engine_threads = threads
                    self.engine_hash_mb = hash_mb
                    self._apply_resource_options()
                elif kind == "move_scores":
                    _, fen, from_square, moves, request_id = task
                    self._perform_move_scores(fen, from_square, moves, request_id)
            except queue.Empty:
                continue
            except Exception as e:
                print(f"[Engine Worker] Error in loop: {e}")

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def _perform_analysis(
        self, fen: str, is_bottom_turn: bool, multipv: int = 1
    ) -> None:
        """Analyze the position with Stockfish, with crash tolerance/recovery.

        The complete best PV is kept for the Shift preview, and ``multipv``
        candidate lines are captured for review-mode suggestions.
        """
        if not self._engine:
            if not self._init_engine():
                return

        best_move = None
        eval_str = "自定义局面"
        from_sq = None
        to_sq = None

        try:
            board = chess.Board(fen)
            if not board.is_valid():
                # Sandbox positions without both kings etc. cannot be analyzed
                # by a real chess engine.
                self._emit_analysis(
                    fen, None, "自定义局面", None, None, pv=[], lines=[]
                )
                return

            try:
                line_count = max(1, min(5, int(multipv)))
            except (TypeError, ValueError):
                line_count = 1
            with self._lock:
                self._apply_tablebase_options()
                raw_infos = self._engine.analyse(
                    board,
                    analysis_limit(self.ai_unlimited),
                    multipv=line_count,
                )
            infos = raw_infos if isinstance(raw_infos, list) else [raw_infos]
            infos = [info for info in infos if isinstance(info, dict)]
            info = infos[0] if infos else {}

            pov_score = info.get("score")
            if pov_score is not None:
                white_score = pov_score.white()
                if white_score.is_mate():
                    eval_str = f"杀棋 #{white_score.mate()}"
                elif white_score.score() is not None:
                    eval_str = f"{white_score.score() / 100.0:+.2f}"
            depth = info.get("depth")
            if depth is not None:
                eval_str = f"{eval_str} · d{depth}"

            lines: List[Dict[str, Any]] = []
            for line_info in infos:
                line_pv = line_info.get("pv") or []
                if not line_pv:
                    continue
                line_score = line_info.get("score")
                white_cp = None
                white_mate = None
                if line_score is not None:
                    white_score = line_score.white()
                    if white_score.is_mate():
                        white_mate = white_score.mate()
                    elif white_score.score() is not None:
                        white_cp = int(white_score.score())
                lines.append(
                    {
                        "pv": [move.uci() for move in line_pv],
                        "depth": line_info.get("depth"),
                        "white_cp": white_cp,
                        "white_mate": white_mate,
                    }
                )

            # The first line is the recommendation; its full PV is also used
            # by the Shift continuation-arrow preview.
            pv = lines[0]["pv"] if lines else []
            if pv:
                best_move = pv[0]

            if best_move and len(best_move) >= 4:
                from_sq = best_move[:2]
                to_sq = best_move[2:4]

            self._emit_analysis(
                fen,
                best_move,
                eval_str,
                from_sq,
                to_sq,
                pv=pv,
                lines=lines,
            )

        except chess.engine.EngineTerminatedError:
            print("[Engine] Engine process terminated; restarting.")
            self._init_engine()
        except Exception as e:
            # Non-standard custom positions are common in sandbox mode; show a
            # neutral label rather than tearing down the engine for them.
            print(f"[Engine] Analysis error: {e}")
            self._emit_analysis(
                fen, None, "自定义局面", None, None, pv=[], lines=[]
            )

    def _emit_analysis(
        self,
        fen: str,
        best_move: Optional[str],
        eval_str: str,
        from_sq: Optional[str],
        to_sq: Optional[str],
        pv: Optional[List[str]] = None,
        lines: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.latest_best_move = best_move
        self.latest_from_sq = from_sq
        self.latest_to_sq = to_sq
        self.latest_eval_str = eval_str
        self.latest_analysis_fen = fen
        self.latest_pv = list(pv or [])
        self.latest_analysis_lines = list(lines or [])
        if self.callback:
            self.callback(best_move, eval_str, from_sq, to_sq)

    def _perform_move_scores(
        self,
        fen: str,
        from_square: str,
        moves: List[str],
        request_id: int,
    ) -> None:
        """
        Score all candidate destinations of the selected piece with one
        multi-PV search restricted to those root moves.  Scores are returned
        from the mover's point of view.
        """
        scores: Dict[int, MoveScore] = {}
        error: Optional[str] = None

        if not self._engine:
            if not self._init_engine():
                if self.move_score_callback:
                    self.move_score_callback(
                        request_id, fen, from_square, scores, "Stockfish 未就绪"
                    )
                return

        if not moves:
            if self.move_score_callback:
                self.move_score_callback(request_id, fen, from_square, scores, None)
            return

        top_moves: List[dict] = []
        try:
            board = chess.Board(fen)
            if not board.is_valid():
                error = "局面不合法"
            else:
                root_moves = [chess.Move.from_uci(uci) for uci in moves]
                with self._lock:
                    self._apply_tablebase_options()
                    infos = self._engine.analyse(
                        board,
                        move_eval_limit(self.ai_unlimited),
                        multipv=max(1, len(root_moves)),
                        root_moves=root_moves,
                    )
                if isinstance(infos, dict):
                    infos = [infos]
                for info in infos:
                    pv = info.get("pv") or []
                    if not pv:
                        continue
                    score = info.get("score")
                    if score is None:
                        continue
                    pov = score.pov(board.turn)
                    top_moves.append({
                        "Move": pv[0].uci(),
                        "Centipawn": pov.score(),
                        "Mate": pov.mate(),
                        "PV": [move.uci() for move in pv],
                    })
        except Exception as ex:
            error = str(ex)
            print(f"[Engine] Move-score analysis error: {ex}")
            if isinstance(ex, chess.engine.EngineTerminatedError):
                self._init_engine()

        if error is None:
            try:
                scores = group_move_scores(top_moves, board)
            except Exception as ex:
                error = str(ex)
                scores = {}

        if self.move_score_callback:
            self.move_score_callback(request_id, fen, from_square, scores, error)
