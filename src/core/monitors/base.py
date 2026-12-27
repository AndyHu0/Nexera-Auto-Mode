"""各工具獨立監控轉接器之核心資料結構與基礎類別。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from src.models import LogLevel, TaskConfig

LogCallback = Callable[[str, str, Optional[LogLevel]], None]


class MonitorAction(str, Enum):
    """監控器對單行日誌或週期性 tick 所做出的處置決策。"""

    CONTINUE = "continue"
    COMPLETE = "complete"
    FATAL = "fatal"
    STALL_TIMEOUT = "stall_timeout"


@dataclass(frozen=True)
class MonitorDecision:
    action: MonitorAction = MonitorAction.CONTINUE
    reason: str = ""
    grace_seconds: float = 0.0


class BaseToolMonitor:
    """通用監控轉接器基類，提供日誌靜默超時保護與生命週期掛鉤。"""

    tool_name: str = "通用工具"
    default_completion_grace_seconds: float = 20.0

    def __init__(self) -> None:
        self._completed_seen: bool = False
        self._completed_at: Optional[float] = None
        self._completed_reason: str = ""
        self._fatal_reason: Optional[str] = None
        self._stall_reason: Optional[str] = None

    @property
    def completed_seen(self) -> bool:
        return self._completed_seen

    def _mark_completed(self, reason: str, now: float, grace_seconds: Optional[float] = None) -> MonitorDecision:
        if not self._completed_seen:
            self._completed_seen = True
            self._completed_at = now
            self._completed_reason = reason
            return MonitorDecision(
                action=MonitorAction.COMPLETE,
                reason=reason,
                grace_seconds=(
                    self.default_completion_grace_seconds if grace_seconds is None else float(grace_seconds)
                ),
            )
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def _mark_fatal(self, reason: str) -> MonitorDecision:
        if self._completed_seen:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        if self._fatal_reason is None:
            self._fatal_reason = reason
            return MonitorDecision(action=MonitorAction.FATAL, reason=reason)
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def _mark_stall(self, reason: str) -> MonitorDecision:
        if self._completed_seen:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        if self._stall_reason is None:
            self._stall_reason = reason
            return MonitorDecision(action=MonitorAction.STALL_TIMEOUT, reason=reason)
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def pre_start_check(self, task: TaskConfig, cwd: str, on_log: LogCallback) -> Optional[str]:
        """啟動子進程前的前置檢查。回傳非空錯誤訊息時將中止啟動並判定失敗。"""
        return None

    def effective_stall_timeout_seconds(
        self,
        task: TaskConfig,
        stall_seconds_override: Optional[float] = None,
    ) -> float:
        """計算生效中的日誌靜默超時秒數（<= 0 表示停用）。"""
        if stall_seconds_override is not None:
            return max(0.0, float(stall_seconds_override))
        return float(max(0, task.stall_timeout_minutes)) * 60.0

    def on_log_line(self, line: str, source: str, now: float) -> MonitorDecision:
        """處理來自子進程 stdout 或外部日誌檔的單行內容。"""
        if source not in {"stdout", "file"} or not line:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def on_tick(
        self,
        now: float,
        started_at: float,
        last_activity_at: float,
        task: TaskConfig,
        stall_seconds_override: Optional[float] = None,
    ) -> MonitorDecision:
        """週期性健康檢查：預設依日誌靜默時間判斷是否卡死。"""
        if self._completed_seen or self._fatal_reason is not None or self._stall_reason is not None:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        limit_sec = self.effective_stall_timeout_seconds(task, stall_seconds_override=stall_seconds_override)
        if limit_sec <= 0:
            return MonitorDecision(action=MonitorAction.CONTINUE)
        idle_sec = max(0.0, now - last_activity_at)
        if idle_sec >= limit_sec:
            if stall_seconds_override is not None:
                limit_label = f"{limit_sec:.1f} 秒"
            else:
                limit_label = f"{task.stall_timeout_minutes} 分鐘"
            return self._mark_stall(f"{self.tool_name} 連續 {limit_label} 無新日誌輸出（日誌靜默超時，疑似卡死）")
        return MonitorDecision(action=MonitorAction.CONTINUE)

    def resolve_final_outcome(
        self,
        exit_code: Optional[int],
        stopped_by_user: bool,
        timed_out: bool,
        task: TaskConfig,
    ) -> tuple[Optional[int], bool, str]:
        """在主進程退出並補讀完尾端日誌後，綜合決定最終 (exit_code, timed_out, reason)。"""
        if stopped_by_user:
            return exit_code, False, ""
        if self._stall_reason is not None:
            code = exit_code if exit_code not in (None, 0) else -1
            return code, True, self._stall_reason
        if timed_out:
            reason = (
                f"超過總時長 Watchdog 上限（{task.timeout_minutes} 分鐘）"
                if task.timeout_minutes > 0
                else "觸發 Watchdog 超時上限"
            )
            return exit_code, True, reason
        if self._fatal_reason is not None:
            code = exit_code if exit_code not in (None, 0) else 1
            return code, False, self._fatal_reason
        if self._completed_seen:
            return 0, False, ""
        return exit_code, False, ""

    def extra_post_kill_processes(self, task: TaskConfig) -> tuple[str, ...]:
        """回傳除任務設定外需額外確認清理的進程名。"""
        return ()
