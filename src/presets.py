"""常見開源二遊自動化工具預設範本。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolPreset:
    label: str
    name: str
    game: str
    tool_type: str
    arguments: str
    run_as_admin: bool
    log_watch_pattern: str
    notes: str


TOOL_PRESETS: tuple[ToolPreset, ...] = (
    ToolPreset(
        label="自訂工具 / 腳本（空白範本）",
        name="",
        game="其他遊戲",
        tool_type="exe",
        arguments="",
        run_as_admin=False,
        log_watch_pattern="",
        notes="",
    ),
    ToolPreset(
        label="明日方舟 — MAA (MaaAssistantArknights)",
        name="MAA 每日自動清體",
        game="明日方舟",
        tool_type="exe",
        arguments="",
        run_as_admin=False,
        log_watch_pattern="debug/gui.log",
        notes="選擇 MAA.exe 或 MaaCli；GUI 模式可透過 debug/gui.log 即時追蹤日誌。",
    ),
    ToolPreset(
        label="明日方舟：終末地 — MaaEnd",
        name="終末地 MaaEnd 日常",
        game="明日方舟：終末地",
        tool_type="exe",
        arguments="",
        run_as_admin=True,
        log_watch_pattern="debug/*.log",
        notes="選擇 MaaEnd.exe / MFAAvalonia.exe；建議以管理員權限執行。",
    ),
    ToolPreset(
        label="明日方舟：終末地 — ok-end-field",
        name="終末地 ok-end-field",
        game="明日方舟：終末地",
        tool_type="exe",
        arguments="",
        run_as_admin=True,
        log_watch_pattern="logs/*.log",
        notes="選擇 ok-ef.exe 或 ok-end-field.exe；建議以管理員權限執行。",
    ),
    ToolPreset(
        label="原神 — BetterGI (Better Genshin Impact)",
        name="BetterGI 一條龍",
        game="原神",
        tool_type="exe",
        arguments="--startOneDragon",
        run_as_admin=True,
        log_watch_pattern="log/better-genshin-impact*.log",
        notes="選擇 BetterGI.exe；常見參數 --startOneDragon 或留空啟動主介面。",
    ),
    ToolPreset(
        label="崩壞：星穹鐵道 — 三月七小助手 (March7thAssistant)",
        name="三月七小助手 完整一條龍",
        game="崩壞：星穹鐵道",
        tool_type="exe",
        arguments="main",
        run_as_admin=True,
        log_watch_pattern="userdata/logs/*.log",
        notes="選擇 March7th Assistant.exe（參數 main 直接開跑），或改選 .py 搭配工具內建 Python。",
    ),
    ToolPreset(
        label="絕區零 — OneDragon 一條龍",
        name="絕區零 OneDragon",
        game="絕區零",
        tool_type="exe",
        arguments="-o -c",
        run_as_admin=True,
        log_watch_pattern=".log/log.txt",
        notes="選擇 OneDragon-RuntimeLauncher.exe 或 OneDragon-Launcher.exe；參數 -o -c 直接跑一條龍並於完成後自動關閉遊戲與退出。",
    ),
    ToolPreset(
        label="鳴潮 — ok-ww (OK-Wuthering-Waves)",
        name="鳴潮 ok-ww 日常",
        game="鳴潮",
        tool_type="exe",
        arguments="",
        run_as_admin=True,
        log_watch_pattern="logs/*.log",
        notes="選擇 ok-ww.exe；需管理員權限以對遊戲視窗執行自動化操作。",
    ),
    ToolPreset(
        label="異環 NTE — ok-nte",
        name="異環 ok-nte 自動化",
        game="異環 NTE",
        tool_type="exe",
        arguments="",
        run_as_admin=True,
        log_watch_pattern="logs/*.log",
        notes="選擇 ok-nte.exe；需管理員權限以對遊戲視窗執行自動化操作。",
    ),
    ToolPreset(
        label="蔚藍檔案 — BAAS / BAAH",
        name="蔚藍檔案自動日常",
        game="蔚藍檔案",
        tool_type="exe",
        arguments="",
        run_as_admin=False,
        log_watch_pattern="logs/*.log",
        notes="選擇 BAAH.exe 或 BlueArchiveAutoScript 啟動程式。",
    ),
    ToolPreset(
        label="碧藍航線 — ALAS (AzurLaneAutoScript)",
        name="ALAS 自動排程",
        game="碧藍航線",
        tool_type="python",
        arguments="",
        run_as_admin=False,
        log_watch_pattern="log/*.txt",
        notes="選擇 alas.py 並指定 ALAS 目錄內的 toolkit/Python/python.exe。",
    ),
)
