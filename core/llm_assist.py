"""Prompts and a minimal OpenAI-compatible chat-completions client."""
from __future__ import annotations

import json
import select
import socket
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

import chess


class LLMError(RuntimeError):
    pass


class LLMStopped(Exception):
    """Raised when the user presses the panel's Stop button."""


POSITION_SYSTEM_PROMPT = (
    "你是一名严谨、表达清晰的国际象棋教练和分析师。"
    "只根据用户提供的棋盘、走法和 Stockfish 数据进行分析，不要编造未给出的变例或引擎数值。"
    "请使用中文，分点回答，重点给出可执行的思路。"
)

SUMMARY_SYSTEM_PROMPT = (
    "你是一名国际象棋复盘教练。请根据完整棋谱进行复盘，"
    "区分事实与推测，不要编造棋谱中没有的走法。请使用中文，结构清晰、具体、避免空话。"
)


def board_ascii(fen: str) -> str:
    """Return an easy-to-read board diagram with rank/file labels."""
    try:
        board = chess.Board(fen)
    except Exception:
        return "(无法解析棋盘)"
    rows: List[str] = []
    for rank in range(7, -1, -1):
        squares = []
        for file_idx in range(8):
            piece = board.piece_at(chess.square(file_idx, rank))
            squares.append(piece.symbol() if piece else ".")
        rows.append(f"{rank + 1}  " + " ".join(squares))
    rows.append("   a b c d e f g h")
    return "\n".join(rows)


def _best_move_san(fen: str, uci: Optional[str]) -> Optional[str]:
    if not uci:
        return None
    try:
        board = chess.Board(fen)
        move = chess.Move.from_uci(uci)
        if move in board.legal_moves:
            return board.san(move)
    except Exception:
        pass
    return None


def build_position_messages(context: Dict[str, Any]) -> List[Dict[str, str]]:
    """Build messages for the in-game, single-position evaluation."""
    fen = context.get("fen", "")
    window_mode = context.get("window_mode")
    if window_mode == "review":
        opening_line = "请结合复盘上下文，评价当前局面、当前选中步与前后计划，以及程序推荐的下一步走法。"
    elif window_mode == "live":
        opening_line = "请结合最近多步走法，评价当前局面、近期下得怎么样，以及程序推荐的下一步走法。"
    else:
        opening_line = "请评价当前局面、上一回合走法，以及程序推荐的下一步走法。"
    lines: List[str] = [
        opening_line,
        "",
        f"【当前局面 FEN】{fen}",
        f"【当前走棋方】{context.get('side_to_move', '未知')}",
        f"【玩家执棋颜色】{context.get('player_color', '未知')}",
    ]
    if context.get("is_sandbox"):
        lines.append("【注意】当前是沙盒自由摆子模式，局面可能不是正常开局演变而来。")
    if context.get("is_review"):
        lines.append(
            "【注意】当前处于复盘模式：上面的 FEN 是当前精确局面；下面的走法窗口只包含"
            "用户设置的前后步数，可能来自主线或你正在研究的变体分支，不要猜测窗口之外的走法。"
        )
    lines.extend(["", "【棋盘】", context.get("board_ascii", "")])

    if context.get("window_start_fen"):
        lines.append(f"【所给历史第一步之前的 FEN】{context['window_start_fen']}")
    if window_mode == "review":
        before_limit = int(context.get("context_before_limit", 0) or 0)
        after_limit = int(context.get("context_after_limit", 0) or 0)
        before_moves = list(context.get("window_before_moves") or [])
        after_moves = list(context.get("window_after_moves") or [])
        selected_move = context.get("window_selected_move")
        current_ply = int(context.get("window_current_ply", 0) or 0)
        total_plies = int(context.get("window_total_plies", 0) or 0)
        lines.extend(["", "【复盘上下文】"])
        anchor = context.get("variation_anchor")
        lines.append("线路：原主线" if anchor is None else f"线路：主线第 {anchor} 步后接临时变体，分支不是原局实战。")
        lines.append(
            f"当前选中第 {current_ply} / {total_plies} 步；上面的 FEN 是第 {current_ply} 步走完后的当前局面。"
        )
        if selected_move:
            lines.append(f"当前选中步：{selected_move}")
        else:
            lines.append("当前选中步：第 0 步（起始局面，尚未走子）")
        lines.append(
            f"【选中步之前（最多 {before_limit} 步，不含选中步，按时间顺序）】"
        )
        lines.extend(before_moves or ["（设置为 0，不提供前文）" if not before_limit else "（没有更早的已记录走法）"])
        lines.append(
            f"【选中步之后（最多 {after_limit} 步，当前主线/变体后续，按时间顺序）】"
        )
        lines.extend(after_moves or ["（设置为 0，不提供后续）" if not after_limit else "（没有更多已记录的后续走法）"])
        lines.append(
            "（注意：当前 FEN 是选中步走完后的局面；“之后”的走法是原主线或当前变体已记录的后续，"
            "仅用于理解计划和后续变化，不代表这些后续着法已经发生。）"
        )
        if context.get("review_source_kind") == "sandbox":
            lines.append(
                "【说明】当前复盘来自沙盒记录：`— 删除/放置/切换棋子/切换走棋方` 是编辑步骤，"
                "也属于局面历史；`最近走法` 之外不要猜测未给出的走法。"
            )
        lines.append("只根据以上窗口和 FEN 分析，不要猜测窗口之外的走法。")
    elif window_mode == "live":
        before_limit = int(context.get("context_before_limit", 0) or 0)
        before_moves = list(context.get("window_before_moves") or [])
        if before_moves:
            if context.get("is_sandbox"):
                window_title = (
                    f"最近最多 {before_limit} 步沙盒记录"
                    "（含走子/编辑步骤，截至当前局面，按时间顺序）"
                )
            else:
                window_title = (
                    f"最近最多 {before_limit} 步走法"
                    "（截至当前局面，含最后一步，按时间顺序）"
                )
            lines.extend(
                [
                    "",
                    f"【{window_title}】",
                ]
            )
            lines.extend(before_moves)
        elif before_limit == 0 and int(context.get("move_count", 0) or 0) > 0:
            lines.append("")
            lines.append(
                "【说明】用户将 AI 上下文步数设为 0，本次不发送更早走法；"
                "请只根据当前局面分析，不要猜测历史。"
            )
        elif context.get("is_initial_position", True):
            lines.append("")
            lines.append(
                "【说明】这是开局阶段，尚无上一回合走法，请不要点评“上一回合”。"
            )
        else:
            lines.append("")
            lines.append(
                "【说明】当前没有已记录的更早走法；请不要猜测“上一回合”或未给出的历史。"
            )
    else:
        # Backward-compatible fallback for callers that only provide the
        # legacy last_white / last_black fields.
        last_white = context.get("last_white")
        last_black = context.get("last_black")
        if last_white or last_black:
            lines.extend(["", "【最近走法】"])
            if last_white:
                lines.append(f"白方最近一步：{last_white}")
            if last_black:
                lines.append(f"黑方最近一步：{last_black}")
        else:
            lines.append("")
            if context.get("is_initial_position", True):
                lines.append(
                    "【说明】这是开局阶段，尚无上一回合走法，请不要点评“上一回合”。"
                )
            else:
                lines.append(
                    "【说明】这是复盘/自定义起始局面，没有提供更早的走法；"
                    "请不要猜测“上一回合”或未给出的历史。"
                )

    best_uci = context.get("engine_best_move")
    if context.get("game_over"):
        best_uci = None
        lines[0] = "当前为终局，请结合提供的记录分析胜负或和棋原因，不要推荐下一步。"
        lines.append(f"【终局结果】{context.get('result_text', '未知')}")
    best_san = _best_move_san(fen, best_uci) if best_uci else None
    eval_str = context.get("engine_eval") or "尚未给出"
    is_tablebase = str(eval_str).startswith("TB ")
    lines.extend(
        [
            "",
            "【Syzygy 残局库结果】"
            if is_tablebase
            else "【Stockfish 当前执棋方分析】",
        ]
    )
    if is_tablebase:
        lines.append(f"残局库结论（白方视角）：{str(eval_str)[3:]}")
        lines.append(
            "说明：Syzygy 给出胜负/和棋与 DTZ 进度，不代表精确将杀步数。"
        )
    if best_uci:
        if best_san:
            lines.append(f"推荐走法：{best_san}（UCI: {best_uci}）")
        else:
            lines.append(f"推荐走法（UCI）：{best_uci}")
        if not is_tablebase:
            lines.append(f"局面评估（白方视角）：{eval_str}")
    else:
        if is_tablebase:
            lines.append("当前暂无引擎推荐走法（不影响残局库结论）。")
        else:
            lines.append("当前没有可用的推荐走法或评估（可能仍在分析，或已是终局/自定义局面）。")

    if window_mode == "review":
        move_instruction = (
            "2. 复盘窗口点评：结合当前选中步与前后走法窗口，评价这一步及前后计划的得失；"
            "如果窗口里带有 !/!!/?/?? 标注，请结合标注说明，但不要编造未给出的走法。"
        )
    elif window_mode == "live":
        move_instruction = (
            "2. 最近走法点评：结合最近多步走法评价近期的计划、局势变化和可能的失误；"
            "如果没有提供最近走法，跳过这一项。"
        )
    else:
        move_instruction = (
            "2. 上一回合点评：如果上面提供了最近走法，评价其质量与意图；"
            "如果没有提供最近走法，跳过这一项。"
        )
    lines.extend(
        [
            "",
            "请按以下结构用中文回答：",
            "1. 局势评估：说明双方优劣势、王的安全、主要计划和关键弱点。",
            move_instruction,
            "3. 程序推荐走法解析：把推荐走法的原因按【为何现在走】【后续计划】【风险与替代方案】分阶段说明，并给出至少一个合理的替代候选（如存在）。" if best_uci else "3. 暂无引擎推荐，不要编造评分或推荐。",
            "4. 学习建议：用一两句话总结最值得记住的要点。",
        ]
    )
    return [
        {"role": "system", "content": POSITION_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def build_summary_messages(context: Dict[str, Any]) -> List[Dict[str, str]]:
    """Build messages for the manual full-game summary."""
    lines: List[str] = [
        "请对下面这盘棋做完整复盘分析。",
        "",
        f"【最终 FEN】{context.get('fen', '')}",
        f"【结果】{context.get('result_text', '未知')}",
        f"【步数】{context.get('move_count', 0)}",
        f"【玩家执棋颜色】{context.get('player_color', '未知')}",
        "",
        "【全局棋谱】",
        context.get("moves_text") or "(暂无走法)",
        "",
        "请按以下结构用中文回答：",
        "1. 开局阶段：双方的布局意图与完成度。",
        "2. 中局阶段：关键转折点、战术机会和主要失误。",
        "3. 残局阶段：如果有残局，说明关键计划、技术处理和结果。",
        "4. 关键着法点评：列出 3–6 个最值得复盘的回合，说明原因和更好的替代方案（如能确定）。",
        "5. 总结与建议：概括双方表现，并给出针对玩家的具体改进建议。",
    ]
    if context.get("is_review"):
        lines.insert(
            6,
            "【注意】当前处于复盘模式：棋谱只到当前复盘步骤；若在研究中盘变体，"
            "棋谱可能包含临时变化，不一定是原对局的最终结果。",
        )
    return [
        {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def build_followup_messages(
    history: List[Dict[str, str]], question: str
) -> List[Dict[str, str]]:
    """Append a user question to a copy of one page's own chat history."""
    return [dict(message) for message in history] + [
        {"role": "user", "content": question}
    ]


def chat_completions_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("Base URL 不能为空")
    if base.lower().endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        return "".join(parts)
    return str(content)


def _extract_message_content(result: Dict[str, Any], raw_snippet: str) -> str:
    try:
        content = result["choices"][0]["message"].get("content")
    except Exception as exc:
        raise LLMError(
            f"API 响应缺少 choices[0].message.content：{raw_snippet}"
        ) from exc
    text = _content_to_text(content)
    if not text.strip():
        raise LLMError("API 返回了空内容")
    return text.strip()


def _get_response_socket(response: Any):
    """Best-effort access to the raw socket behind a urllib response."""
    try:
        fp = response.fp
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None:
            return sock
    except Exception:
        pass
    try:
        return response.fp.raw._sock
    except Exception:
        return None


def _iter_stream_lines(response: Any, stop_event: Optional[threading.Event]):
    """Yield response lines promptly while polling a stop flag.

    A short select() on the raw socket lets the UI's Stop button take effect
    even while a local model is producing no tokens.  The response object's
    own timeout is intentionally disabled for streaming: there is no total
    generation-time limit.
    """
    if stop_event is not None and stop_event.is_set():
        raise LLMStopped()
    sock = _get_response_socket(response)
    if sock is None:
        while True:
            if stop_event is not None and stop_event.is_set():
                raise LLMStopped()
            line = response.readline()
            if not line:
                break
            yield line
        return

    while True:
        if stop_event is not None and stop_event.is_set():
            raise LLMStopped()
        try:
            if response.isclosed():
                break
        except Exception:
            pass
        buffered = False
        try:
            fp = response.fp
            if fp is None:
                break
            if hasattr(fp, "peek"):
                buffered = bool(fp.peek(0))
        except Exception:
            buffered = False
        if not buffered:
            try:
                if hasattr(sock, "pending") and sock.pending() > 0:
                    buffered = True
            except Exception:
                pass
        ready = buffered
        if not ready:
            try:
                readable, _, _ = select.select([sock], [], [], 0.1)
                ready = bool(readable)
            except (OSError, ValueError):
                # A closed/non-selectable socket: fall back to a normal read
                # which will return EOF or raise a useful error.
                ready = True
        if not ready:
            continue
        line = response.readline()
        if not line:
            break
        yield line


def _consume_stream(
    response: Any,
    on_chunk: Optional[Callable[[str], None]],
    stop_event: Optional[threading.Event],
) -> str:
    """Parse OpenAI SSE chat-completion deltas, with a non-stream fallback."""
    content_parts: List[str] = []
    data_lines: List[str] = []
    raw_lines: List[str] = []
    saw_sse = False

    def emit(text: str) -> None:
        if text:
            content_parts.append(text)
            if on_chunk is not None:
                on_chunk(text)

    def dispatch_event() -> bool:
        nonlocal data_lines, saw_sse
        if not data_lines:
            return False
        payload = "\n".join(data_lines).strip()
        data_lines = []
        if not payload:
            return False
        if payload == "[DONE]":
            return True
        try:
            obj = json.loads(payload)
        except Exception:
            # Some compatible servers put an error text in a data event.
            raise LLMError(f"API 流式响应不是有效 JSON：{payload[:200]}")
        if isinstance(obj, dict) and obj.get("error"):
            raise LLMError(f"API 流式响应错误：{obj.get('error')}")
        choices = obj.get("choices") if isinstance(obj, dict) else None
        if not choices:
            return False
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta")
            message = choice.get("message")
            container = delta if isinstance(delta, dict) else message
            if isinstance(container, dict):
                content = container.get("content")
                if content:
                    emit(_content_to_text(content))
        return False

    done = False
    for raw_line in _iter_stream_lines(response, stop_event):
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line.startswith("data:"):
            saw_sse = True
            data_lines.append(line[5:].lstrip())
        elif (
            line.startswith(":")
            or line.startswith("event:")
            or line.startswith("id:")
            or line.startswith("retry:")
        ):
            continue
        elif line.strip() == "":
            if dispatch_event():
                done = True
                break
        else:
            raw_lines.append(line)
    if not done:
        dispatch_event()

    content = "".join(content_parts).strip()
    if not content and raw_lines and not saw_sse:
        # A server that ignored stream=true and returned one JSON body.
        raw = "\n".join(raw_lines)
        try:
            result = json.loads(raw)
        except Exception as exc:
            raise LLMError(f"API 响应不是有效 JSON：{raw[:200]}") from exc
        content = _extract_message_content(result, raw[:200])
        emit(content)
        content = "".join(content_parts).strip()
    if not content:
        raise LLMError("API 返回了空内容")
    return content


def chat_completion(
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, str]],
    proxy: Optional[str] = None,
    timeout: Optional[float] = 60.0,
    disable_thinking: bool = False,
    stream: bool = False,
    on_chunk: Optional[Callable[[str], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> str:
    """POST to an OpenAI-compatible /chat/completions endpoint.

    With ``stream=True`` the request asks for SSE chunks and calls
    ``on_chunk`` for every content delta; ``timeout=None`` disables the
    total/read timeout and ``stop_event`` lets the UI stop a local model
    generation without waiting for a timeout.  When ``disable_thinking`` is
    true, the request includes ``reasoning_effort: "none"``.
    """
    url = chat_completions_url(base_url)
    model = (model or "").strip()
    if not model:
        raise LLMError("Model 不能为空")
    if stop_event is not None and stop_event.is_set():
        raise LLMStopped()
    payload: Dict[str, Any] = {"model": model, "messages": messages}
    if disable_thinking:
        payload["reasoning_effort"] = "none"
    if stream:
        payload["stream"] = True
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json" if stream else "application/json",
            "User-Agent": "ChessAssistant/2.21",
    }
    if api_key and api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")

    opener = None
    proxy = (proxy or "").strip()
    if proxy:
        if "://" not in proxy:
            proxy = "http://" + proxy
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )

    try:
        if opener is not None:
            response = opener.open(request, timeout=timeout)
        else:
            response = urllib.request.urlopen(request, timeout=timeout)
        if stream:
            with response:
                return _consume_stream(response, on_chunk, stop_event)
        with response:
            raw = response.read().decode("utf-8", errors="replace")
    except LLMStopped:
        raise
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:
            detail = ""
        detail = " ".join(detail.split())[:500]
        raise LLMError(f"API 返回 HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"无法连接 API：{exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise LLMError("API 请求超时，请检查网络或稍后重试") from exc
    except LLMError:
        raise
    except Exception as exc:
        raise LLMError(f"请求失败：{exc}") from exc

    try:
        result = json.loads(raw)
    except Exception as exc:
        raise LLMError(f"API 响应不是有效 JSON：{raw[:200]}") from exc
    return _extract_message_content(result, raw[:200])
