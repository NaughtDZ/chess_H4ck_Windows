"""Prompts and a minimal OpenAI-compatible chat-completions client."""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import chess


class LLMError(RuntimeError):
    pass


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
    lines: List[str] = [
        "请评价当前局面、上一回合走法，以及程序推荐的下一步走法。",
        "",
        f"【当前局面 FEN】{fen}",
        f"【当前走棋方】{context.get('side_to_move', '未知')}",
        f"【玩家执棋颜色】{context.get('player_color', '未知')}",
    ]
    if context.get("is_sandbox"):
        lines.append("【注意】当前是沙盒自由摆子模式，局面可能不是正常开局演变而来。")
    lines.extend(["", "【棋盘】", context.get("board_ascii", "")])

    # At the initial position there is no previous move at all; omit the
    # section entirely as requested (instead of sending "无").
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
        lines.append("【说明】这是开局阶段，尚无上一回合走法，请不要点评“上一回合”。")

    best_uci = context.get("engine_best_move")
    best_san = _best_move_san(fen, best_uci) if best_uci else None
    eval_str = context.get("engine_eval") or "尚未给出"
    lines.extend(["", "【Stockfish 当前执棋方分析】"])
    if best_uci:
        if best_san:
            lines.append(f"推荐走法：{best_san}（UCI: {best_uci}）")
        else:
            lines.append(f"推荐走法（UCI）：{best_uci}")
        lines.append(f"局面评估（白方视角）：{eval_str}")
    else:
        lines.append("当前没有可用的推荐走法或评估（可能仍在分析，或已是终局/自定义局面）。")

    lines.extend(
        [
            "",
            "请按以下结构用中文回答：",
            "1. 局势评估：说明双方优劣势、王的安全、主要计划和关键弱点。",
            "2. 上一回合点评：如果上面提供了最近走法，评价其质量与意图；开局无最近走法时跳过这一项。",
            "3. 程序推荐走法解析：把推荐走法的原因按【为何现在走】【后续计划】【风险与替代方案】分阶段说明，并给出至少一个合理的替代候选（如存在）。",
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


def chat_completion(
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, str]],
    proxy: Optional[str] = None,
    timeout: float = 60.0,
    disable_thinking: bool = False,
) -> str:
    """POST to an OpenAI-compatible /chat/completions endpoint.

    When ``disable_thinking`` is true, the request includes the common
    OpenAI-compatible ``reasoning_effort: "none"`` hint.  Providers that do
    not implement this field may reject it; the UI toggle lets users opt in
    only where their endpoint supports it.
    """
    url = chat_completions_url(base_url)
    model = (model or "").strip()
    if not model:
        raise LLMError("Model 不能为空")
    payload: Dict[str, Any] = {"model": model, "messages": messages}
    if disable_thinking:
        payload["reasoning_effort"] = "none"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "ChessAssistant/2.8.1",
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
        with response:
            raw = response.read().decode("utf-8", errors="replace")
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
    except Exception as exc:
        raise LLMError(f"请求失败：{exc}") from exc

    try:
        result = json.loads(raw)
    except Exception as exc:
        raise LLMError(f"API 响应不是有效 JSON：{raw[:200]}") from exc
    try:
        message = result["choices"][0]["message"]
        content = message.get("content")
    except Exception as exc:
        raise LLMError(f"API 响应缺少 choices[0].message.content：{raw[:200]}") from exc
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        content = "".join(parts)
    if content is None or not str(content).strip():
        raise LLMError("API 返回了空内容")
    return str(content).strip()
