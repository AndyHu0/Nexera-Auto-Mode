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
    post_kill_processes: str = ""
    stall_timeout_minutes: int = 0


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
        post_kill_processes="",
        stall_timeout_minutes=0,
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
        post_kill_processes="",
        stall_timeout_minutes=10,
    ),
    ToolPreset(
        label="明日方舟：終末地 — MaaEnd",
        name="終末地 MaaEnd 日常",
        game="明日方舟：終末地",
        tool_type="exe",
        arguments="--autostart --quit-after-run",
        run_as_admin=True,
        log_watch_pattern="debug/*.log",
        notes="選擇 MaaEnd.exe / MFAAvalonia.exe；預設以 --autostart --quit-after-run 無人值守執行並於完成後退出。",
        post_kill_processes="MaaEnd.exe, MFAAvalonia.exe, Endfield.exe",
        stall_timeout_minutes=10,
    ),
    ToolPreset(
        label="明日方舟：終末地 — ok-end-field",
        name="終末地 ok-end-field",
        game="明日方舟：終末地",
        tool_type="exe",
        arguments="-t 1 -e",
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-end-field/working/logs/*.log",
        notes="選擇 ok-ef.exe 或 ok-end-field.exe；參數 -t 1 -e 跑完日常自動退出。",
        post_kill_processes="ok-ef.exe, ok-end-field.exe, Endfield.exe",
        stall_timeout_minutes=10,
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
        post_kill_processes=(
            "BetterGI.exe, YuanShen.exe, GenshinImpact.exe, "
            "Genshin Impact Cloud.exe, Genshin Impact Cloud Game.exe"
        ),
        stall_timeout_minutes=10,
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
        post_kill_processes="StarRail.exe, March7th Assistant.exe, March7th Launcher.exe",
        stall_timeout_minutes=10,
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
        post_kill_processes="ZenlessZoneZero.exe, OneDragon-RuntimeLauncher.exe, OneDragon-Launcher.exe",
        stall_timeout_minutes=10,
    ),
    ToolPreset(
        label="鳴潮 — ok-ww (OK-Wuthering-Waves)",
        name="鳴潮 ok-ww 日常",
        game="鳴潮",
        tool_type="exe",
        arguments="-t DailyTask -e",
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-ww/working/logs/*.log",
        notes="選擇 ok-ww.exe；參數 -t DailyTask -e 自動日常並於完成後退出。",
        post_kill_processes="ok-ww.exe, Client-Win64-Shipping.exe",
        stall_timeout_minutes=10,
    ),
    ToolPreset(
        label="異環 NTE — ok-nte",
        name="異環 ok-nte 自動化",
        game="異環 NTE",
        tool_type="exe",
        arguments="-t 1 -e",
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-nte/working/logs/*.log",
        notes="選擇 ok-nte.exe；參數 -t 1 -e 執行首項日常後自動退出。",
        post_kill_processes="ok-nte.exe",
        stall_timeout_minutes=10,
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
        post_kill_processes="",
        stall_timeout_minutes=10,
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
        post_kill_processes="",
        stall_timeout_minutes=10,
    ),
)
