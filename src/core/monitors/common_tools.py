"""其餘內建工具獨立監控轉接器（預留個別工具日誌與前置檢查擴充點）。"""

from __future__ import annotations

from src.core.monitors.base import BaseToolMonitor


class March7thMonitor(BaseToolMonitor):
    """三月七小助手（崩壞：星穹鐵道）監控器。"""

    tool_name = "三月七小助手"


class OkNteMonitor(BaseToolMonitor):
    """異環 NTE ok-nte 監控器。"""

    tool_name = "ok-nte"


class OkEndfieldMonitor(BaseToolMonitor):
    """明日方舟：終末地 ok-end-field 監控器。"""

    tool_name = "ok-end-field"


class MaaMonitor(BaseToolMonitor):
    """明日方舟 MAA 監控器。"""

    tool_name = "MAA"
