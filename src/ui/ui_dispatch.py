"""背景執行緒回呼 Tk 的安全交接佇列：背景執行緒只把函式放入佇列，實際操作 Tk 元件一律由主執行緒的輪詢迴圈執行。"""

from __future__ import annotations

import logging
import queue
from typing import Any, Callable

logger = logging.getLogger(__name__)

_pending: "queue.SimpleQueue[Callable[[], None]]" = queue.SimpleQueue()


def post_to_ui(fn: Callable[[], None]) -> None:
    """可於任何執行緒呼叫：僅排入佇列，不接觸 Tk。"""
    _pending.put(fn)


def run_if_alive(widget: Any, fn: Callable[[], None]) -> None:
    """於主執行緒執行 fn，前提是 widget 仍存在（避免視窗關閉後回呼）。"""
    try:
        alive = bool(widget.winfo_exists())
    except Exception:
        return
    if alive:
        fn()


def drain_ui_queue(max_items: int = 200) -> int:
    """由主執行緒的輪詢迴圈呼叫，依序執行待處理的回呼；單一回呼失敗只記錄，不影響後續。"""
    executed = 0
    for _ in range(max_items):
        try:
            fn = _pending.get_nowait()
        except queue.Empty:
            break
        executed += 1
        try:
            fn()
        except Exception:
            logger.exception("主執行緒回呼執行失敗")
    return executed
