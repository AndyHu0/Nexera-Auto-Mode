"""原神 BetterGI 獨立監控轉接器。"""

from __future__ import annotations

import os
from typing import Callable, Optional

import psutil

from src.core.monitors.base import BaseToolMonitor, LogCallback, MonitorAction, MonitorDecision
from src.models import LogLevel, TaskConfig

_BETTERGI_PROCESS_NAME = "BetterGI.exe"
_COMPLETION_MARKER = "一条龙和配置组任务结束"
_DEFAULT_ERR_STALL_SECONDS = 300.0


def _default_find_bettergi() -> list[tuple[int, str]]:
    my_pid = os.getpid()
    found: list[tuple[int, str]] = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            pname = (proc.info["name"] or "").strip()
            if pid != my_pid and pname.lower() == _BETTERGI_PROCESS_NAME.lower():
                found.append((pid, pname))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def _default_cleanup_bettergi(on_log: LogCallback) -> list[str]:
    from src.core.process_runner import cleanup_residual_processes

    return cleanup_residual_processes(_BETTERGI_PROCESS_NAME, on_log=on_log)


class BetterGIMonitor(BaseToolMonitor):
    """BetterGI 專屬監控器：單實例衝突前置清理、收尾判定與 [ERR] 後加速卡死偵測。"""

    tool_name = "BetterGI"
    default_completion_grace_seconds = 15.0

    def __init__(
        self,
        err_stall_seconds: float = _DEFAULT_ERR_STALL_SECONDS,
        find_existing_fn: Optional[Callable[[], list[tuple[int, str]]]] = None,
        cleanup_existing_fn: Optional[Callable[[LogCallback], list[str]]] = None,
    ) -> None:
        super().__init__()
        self._err_stall_seconds = max(1.0, float(err_stall_seconds))
        self._last_err_at: Optional[float] = None
        self._find_existing_fn = find_existing_fn or _default_find_bettergi
        self._cleanup_existing_fn = cleanup_existing_fn or _default_cleanup_bettergi

    def pre_start_check(self, task: TaskConfig, cwd: str, on_log: LogCallback) -> Optional[str]:
        existing = self._find_existing_fn()
        if not existing:
            return None

        pids_str = ", ".join(str(pid) for pid, _ in existing)
        on_log(
            f"[Monitor] 偵測到既有 {_BETTERGI_PROCESS_NAME}（PID: {pids_str}），"
            "BetterGI 為單實例程式，先嘗試關閉舊實例以避免啟動參數被忽略...",
            "system",
            LogLevel.WARNING,
        )
        self._cleanup_existing_fn(on_log)
        remaining = self._find_existing_fn()
        if remaining:
            rem_pids = ", ".join(str(pid) for pid, _ in remaining)
            return (
                f"偵測到執行中的 {_BETTERGI_PROCESS_NAME}（PID: {rem_pids}）且無法自動關閉"
                "（可能是權限不一致），請先手動關閉或以管理員權限啟動 Nexora 後再試。"
            )
        return None

    def on_log_line(self, line: str, source: str, now: float) -> MonitorDecision:
        if source not in {"stdout", "file"} or not line:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        if _COMPLETION_MARKER in line:
            self._last_err_at = None
            return self._mark_completed(
                "BetterGI 一條龍與配置組任務已完成",
                now=now,
                grace_seconds=self.default_completion_grace_seconds,
            )
        if "[ERR]" in line:
            self._last_err_at = now
        elif self._last_err_at is not None and (now - self._last_err_at) >= self._err_stall_seconds:
            # 出現 [ERR] 後仍持續順利推進超過加速門檻，視為已從該偶發錯誤恢復
            self._last_err_at = None
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def on_tick(
        self,
        now: float,
        started_at: float,
        last_activity_at: float,
        task: TaskConfig,
        stall_seconds_override: Optional[float] = None,
    ) -> MonitorDecision:
        if self._completed_seen or self._fatal_reason is not None or self._stall_reason is not None:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        general_stall_sec = self.effective_stall_timeout_seconds(
            task, stall_seconds_override=stall_seconds_override
        )
        # 尊重使用者停用靜默防卡死（0）的設定，一併停用 [ERR] 加速靜默
        if general_stall_sec <= 0:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        idle_sec = max(0.0, now - last_activity_at)
        if self._last_err_at is not None:
            threshold = min(self._err_stall_seconds, general_stall_sec)
            if idle_sec >= threshold:
                return self._mark_stall("BetterGI 出現 [ERR] 後長時間無新日誌輸出（疑似卡死）")

        return super().on_tick(
            now=now,
            started_at=started_at,
            last_activity_at=last_activity_at,
            task=task,
            stall_seconds_override=stall_seconds_override,
        )
