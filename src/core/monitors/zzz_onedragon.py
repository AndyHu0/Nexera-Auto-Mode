"""絕區零 OneDragon (ZZZ-OD) 獨立監控轉接器。"""

from __future__ import annotations

from src.core.monitors.base import BaseToolMonitor, MonitorAction, MonitorDecision

_COMPLETION_MARKER = "指令[ 一条龙 ] 执行成功"
_FATAL_MARKERS: tuple[tuple[str, str], ...] = (
    ("未找到有效的实例", "OneDragon 找不到有效的帳號實例，請檢查配置"),
    ("请先结束其他运行中的功能 再启动", "OneDragon 偵測到前次殘留功能未結束，無法啟動"),
    ("运行应用 one_dragon 失败", "OneDragon 一條龍執行發生未預期異常"),
    ("指令[ 一条龙 ] 执行失败", "OneDragon 一條龍執行失敗"),
)


class ZzzOneDragonMonitor(BaseToolMonitor):
    """絕區零 OneDragon 專屬監控器：偵測一條龍完成訊號與四類致命異常。"""

    tool_name = "絕區零 OneDragon"
    default_completion_grace_seconds = 20.0

    def on_log_line(self, line: str, source: str, now: float) -> MonitorDecision:
        if source not in {"stdout", "file"} or not line:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        if _COMPLETION_MARKER in line:
            return self._mark_completed(
                "絕區零 OneDragon 一條龍已完成",
                now=now,
                grace_seconds=self.default_completion_grace_seconds,
            )

        if self._completed_seen:
            return MonitorDecision(action=MonitorAction.CONTINUE)

        for needle, reason in _FATAL_MARKERS:
            if needle in line:
                return self._mark_fatal(reason)

        return MonitorDecision(action=MonitorAction.CONTINUE)
