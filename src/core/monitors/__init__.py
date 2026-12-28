"""各工具獨立監控轉接器公開介面與工廠函式。"""

from __future__ import annotations

from pathlib import Path

from src.core.monitors.base import BaseToolMonitor, MonitorAction, MonitorDecision
from src.core.monitors.bettergi import BetterGIMonitor
from src.core.monitors.common_tools import (
    MaaMonitor,
    March7thMonitor,
    OkEndfieldMonitor,
    OkNteMonitor,
)
from src.core.monitors.maa_end import MaaEndMonitor
from src.core.monitors.ok_ww import OkwwMonitor
from src.core.monitors.zzz_onedragon import ZzzOneDragonMonitor
from src.models import TaskConfig

_CATALOG_MONITOR_MAP: dict[str, type[BaseToolMonitor]] = {
    "bettergi": BetterGIMonitor,
    "ok_ww": OkwwMonitor,
    "maa_end": MaaEndMonitor,
    "zzz_onedragon": ZzzOneDragonMonitor,
    "march7th": March7thMonitor,
    "ok_nte": OkNteMonitor,
    "ok_endfield": OkEndfieldMonitor,
    "maa": MaaMonitor,
}


def create_tool_monitor(task: TaskConfig) -> BaseToolMonitor:
    """依任務的 catalog_id 或可執行檔名稱建立對應的獨立監控轉接器。"""
    if task.catalog_id:
        cls = _CATALOG_MONITOR_MAP.get(task.catalog_id)
        if cls is not None:
            return cls()

    exe_name = Path(task.executable_path.replace("\\", "/")).name.lower() if task.executable_path else ""
    if "bettergi" in exe_name:
        return BetterGIMonitor()
    if "ok-ww" in exe_name or "ok_ww" in exe_name:
        return OkwwMonitor()
    if "maaend" in exe_name or "mfaavalonia" in exe_name or "mfawpf" in exe_name:
        return MaaEndMonitor()
    if "onedragon" in exe_name:
        return ZzzOneDragonMonitor()
    if "march7th" in exe_name:
        return March7thMonitor()
    if "ok-nte" in exe_name or "ok_nte" in exe_name:
        return OkNteMonitor()
    if "ok-ef" in exe_name or "ok-end-field" in exe_name or "ok_end_field" in exe_name:
        return OkEndfieldMonitor()
    if exe_name == "maa.exe" or exe_name.startswith("maacli"):
        return MaaMonitor()

    return BaseToolMonitor()


__all__ = [
    "BaseToolMonitor",
    "BetterGIMonitor",
    "MaaEndMonitor",
    "MaaMonitor",
    "March7thMonitor",
    "MonitorAction",
    "MonitorDecision",
    "OkEndfieldMonitor",
    "OkNteMonitor",
    "OkwwMonitor",
    "ZzzOneDragonMonitor",
    "create_tool_monitor",
]
