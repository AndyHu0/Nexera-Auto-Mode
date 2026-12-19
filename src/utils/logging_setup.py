"""應用程式診斷日誌：輪替寫入 logs/nexora.log，並接管未捕捉例外，避免打包成無主控台 exe 後錯誤無聲消失。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
from types import TracebackType
from typing import Optional

LOG_FILENAME = "nexora.log"
LOG_MAX_BYTES = 1024 * 1024
LOG_BACKUP_COUNT = 5
_HANDLER_MARK = "_nexora_file_handler"
_LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"

_root_logger = logging.getLogger("src")
_crash_logger = logging.getLogger("nexora.crash")


def setup_logging(log_dir: Path, level: int = logging.INFO) -> Optional[Path]:
    """建立輪替檔案日誌（1 MB × 5 份）；可重複呼叫。無法寫入時回傳 None，不影響程式啟動。"""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / LOG_FILENAME
        handler = RotatingFileHandler(
            log_path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
        )
    except OSError:
        return None

    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    setattr(handler, _HANDLER_MARK, True)

    for logger in (_root_logger, _crash_logger):
        for old in [h for h in logger.handlers if getattr(h, _HANDLER_MARK, False)]:
            logger.removeHandler(old)
            old.close()
        logger.setLevel(level)
        logger.addHandler(handler)
    return log_path


def shutdown_logging() -> None:
    """關閉並移除檔案 handler（測試與程式結束時使用）。"""
    for logger in (_root_logger, _crash_logger):
        for old in [h for h in logger.handlers if getattr(h, _HANDLER_MARK, False)]:
            logger.removeHandler(old)
            old.close()


def log_unhandled(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: Optional[TracebackType],
    where: str = "主執行緒",
) -> None:
    _crash_logger.error("未捕捉的例外（%s）", where, exc_info=(exc_type, exc, tb))


def install_exception_hooks() -> None:
    """接管主執行緒與背景執行緒的未捕捉例外，寫入日誌後再交還原本的處理（保留 stderr 輸出）。"""
    previous_hook = sys.excepthook

    def _excepthook(exc_type, exc, tb):  # type: ignore[no-untyped-def]
        if not issubclass(exc_type, KeyboardInterrupt):
            log_unhandled(exc_type, exc, tb)
        previous_hook(exc_type, exc, tb)

    sys.excepthook = _excepthook

    previous_thread_hook = threading.excepthook

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit and args.exc_value is not None:
            name = args.thread.name if args.thread is not None else "未知執行緒"
            log_unhandled(args.exc_type, args.exc_value, args.exc_traceback, where=f"執行緒 {name}")
        previous_thread_hook(args)

    threading.excepthook = _thread_hook
