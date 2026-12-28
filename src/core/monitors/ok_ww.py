"""鳴潮 ok-ww 獨立監控轉接器。"""

from __future__ import annotations

from src.core.monitors.base import BaseToolMonitor, MonitorAction, MonitorDecision

_COMPLETION_MARKER = "Daily Task Completed"
_FATAL_MARKERS: tuple[tuple[str, str], ...] = (
    ("游戏更新成功, 游戏即将重启", "ok-ww 偵測到遊戲更新並重啟，本次任務中止"),
    ("info_set 错误", "ok-ww 流程發生錯誤（info_set 錯誤），請檢查遊戲狀態"),
)
_DISCONNECT_MARKERS: tuple[str, ...] = ("connected:False", "connected:0")


class OkwwMonitor(BaseToolMonitor):
    """ok-ww 專屬監控器：區分任務完成與收尾後正常斷線，即時攔截致命錯誤。"""

    tool_name = "ok-ww"
    default_completion_grace_seconds = 30.0

    def on_log_line(self, line: str, source: str, now: float) -> MonitorDecision:
        if source not in {"stdout", "file"} or not line:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        if _COMPLETION_MARKER in line:
            return self._mark_completed(
                "ok-ww 日常任務已完成",
                now=now,
                grace_seconds=self.default_completion_grace_seconds,
            )

        if self._completed_seen:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        for needle, reason in _FATAL_MARKERS:
            if needle in line:
                return self._mark_fatal(reason)

        if any(needle in line for needle in _DISCONNECT_MARKERS):
            return self._mark_fatal("ok-ww 未連線至遊戲視窗")

        return MonitorDecision(action=MonitorAction.CONTINUE)
