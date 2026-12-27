"""明日方舟：終末地 MaaEnd 獨立監控轉接器。"""

from __future__ import annotations

import re

from src.core.monitors.base import BaseToolMonitor, MonitorAction, MonitorDecision

_TASKS_COMPLETED_RE = re.compile(r"kind:\s*tasks-completed", re.IGNORECASE)
_NO_TASK_MARKERS: tuple[str, ...] = (
    "没有可以启动的任务",
    "没有启用的任务",
    "没有可执行任务",
    "没有可执行的任务",
)
_LAUNCH_FAIL_MARKERS: tuple[str, ...] = (
    "快捷键开始任务：失败",
    "任务启动失败",
)


class MaaEndMonitor(BaseToolMonitor):
    """MaaEnd 專屬監控器：偵測佇列完成訊號並將常見致命日誌轉譯為可操作原因。"""

    tool_name = "MaaEnd"
    default_completion_grace_seconds = 15.0

    def on_log_line(self, line: str, source: str, now: float) -> MonitorDecision:
        if source not in {"stdout", "file"} or not line:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        if _TASKS_COMPLETED_RE.search(line):
            return self._mark_completed(
                "MaaEnd 任務佇列已完成",
                now=now,
                grace_seconds=self.default_completion_grace_seconds,
            )

        if self._completed_seen:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        if "资源加载失败" in line:
            return self._mark_fatal("MaaEnd 資源載入失敗，請檢查安裝檔是否完整")
        if any(marker in line for marker in _NO_TASK_MARKERS):
            return self._mark_fatal("MaaEnd 沒有可執行的任務，請先於原工具介面勾選日常項目")
        if "resolution check failed" in line.casefold():
            return self._mark_fatal("遊戲解析度檢查失敗，請將遊戲解析度調整為 16:9")
        if any(marker in line for marker in _LAUNCH_FAIL_MARKERS):
            return self._mark_fatal("MaaEnd 任務啟動失敗，請檢查遊戲視窗與權限狀態")

        return MonitorDecision(action=MonitorAction.CONTINUE)
