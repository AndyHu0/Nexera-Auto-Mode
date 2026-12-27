"""內建開源二遊自動化項目官方目錄（支援 GitHub Release 一鍵下載、更新與本機收納）。"""

from __future__ import annotations

from dataclasses import dataclass

from src.models import LaunchMode


@dataclass(frozen=True)
class CatalogTool:
    id: str
    game: str
    name: str
    repo: str
    homepage: str
    description: str
    asset_patterns: tuple[str, ...]
    exclude_patterns: tuple[str, ...]
    exe_candidates: tuple[str, ...]
    preserve_paths: tuple[str, ...]
    run_as_admin: bool
    log_watch_pattern: str
    default_arguments: str
    launch_modes: tuple[LaunchMode, ...]
    default_mode: str
    notes: str
    default_post_kill_processes: str = ""
    default_stall_timeout_minutes: int = 10


CATALOG_TOOLS: tuple[CatalogTool, ...] = (
    CatalogTool(
        id="bettergi",
        game="原神",
        name="BetterGI (Better Genshin Impact)",
        repo="babalae/better-genshin-impact",
        homepage="https://github.com/babalae/better-genshin-impact",
        description="原神全自動一條龍、自動拾取、自動劇情、七聖召喚與採集工具（C# / WPF）。",
        asset_patterns=("BetterGI*.7z", "BetterGI*.zip", "*.7z", "*.zip"),
        exclude_patterns=("*linux*", "*macos*", "*darwin*", "*arm64*", "*android*", "*.apk"),
        exe_candidates=("BetterGI.exe",),
        preserve_paths=("User", "config"),
        run_as_admin=True,
        log_watch_pattern="log/better-genshin-impact*.log",
        default_arguments="--startOneDragon",
        launch_modes=(
            LaunchMode(label="直接跑一條龍", arguments="--startOneDragon"),
            LaunchMode(label="開啟設定介面", arguments=""),
        ),
        default_mode="直接跑一條龍",
        notes="首次安裝建議先切換至「開啟設定介面」完成遊戲路徑與一條龍清單設定。",
        default_post_kill_processes=(
            "BetterGI.exe, YuanShen.exe, GenshinImpact.exe, "
            "Genshin Impact Cloud.exe, Genshin Impact Cloud Game.exe"
        ),
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="march7th",
        game="崩壞：星穹鐵道",
        name="三月七小助手 (March7thAssistant)",
        repo="moesnow/March7thAssistant",
        homepage="https://github.com/moesnow/March7thAssistant",
        description="星穹鐵道完整一條龍、每日實訓、模擬宇宙、忘卻之庭與多帳號自動排程工具。",
        asset_patterns=(
            "*full*.zip",
            "*full*.7z",
            "March7thAssistant*.zip",
            "March7thAssistant*.7z",
            "*.zip",
            "*.7z",
        ),
        exclude_patterns=("*android*", "*.apk", "*linux*", "*macos*"),
        exe_candidates=("March7th Assistant.exe", "March7th Launcher.exe"),
        preserve_paths=("userdata", "config.yaml", "config"),
        run_as_admin=True,
        log_watch_pattern="userdata/logs/*.log",
        default_arguments="main",
        launch_modes=(
            LaunchMode(label="完整一條龍 (CLI)", arguments="main", executable_override="March7th Assistant.exe"),
            LaunchMode(label="僅每日實訓 (CLI)", arguments="daily", executable_override="March7th Assistant.exe"),
            LaunchMode(label="開啟圖形介面", arguments="", executable_override="March7th Launcher.exe"),
        ),
        default_mode="完整一條龍 (CLI)",
        notes="首次使用請先切換為「開啟圖形介面」完成初始確認與設定，之後即可用 CLI 模式自動連跑。",
        default_post_kill_processes="StarRail.exe, March7th Assistant.exe, March7th Launcher.exe",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="maa",
        game="明日方舟",
        name="MAA (MaaAssistantArknights)",
        repo="MaaAssistantArknights/MaaAssistantArknights",
        homepage="https://github.com/MaaAssistantArknights/MaaAssistantArknights",
        description="明日方舟全自動日常清體、基建換班、公招計算、肉鴿與保全派駐助手。",
        asset_patterns=("MAA-*-win-x64.zip", "*win-x64*.zip", "*win-x64*.7z", "*.zip"),
        exclude_patterns=("*linux*", "*macos*", "*osx*", "*arm64*", "*win-arm*", "*ota*"),
        exe_candidates=("MAA.exe",),
        preserve_paths=("config", "data"),
        run_as_admin=False,
        log_watch_pattern="debug/gui.log",
        default_arguments="",
        launch_modes=(
            LaunchMode(label="啟動 MAA 主程式", arguments=""),
        ),
        default_mode="啟動 MAA 主程式",
        notes="更新版本時會自動保留 config 與 data 資料夾，不遺失既有模擬器與排班設定。",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="maa_end",
        game="明日方舟：終末地",
        name="MaaEnd (終末地小助手)",
        repo="MaaEnd/MaaEnd",
        homepage="https://github.com/MaaEnd/MaaEnd",
        description="基於 MaaFramework 與視覺 AI 的《明日方舟：終末地》一鍵日常、清體、戰鬥與拾取助手。",
        asset_patterns=("*win-x86_64*.zip", "*win-x64*.zip", "*win*.zip", "*win*.7z", "*.zip", "*.7z"),
        exclude_patterns=("*linux*", "*macos*", "*osx*", "*arm64*", "*android*", "*.apk"),
        exe_candidates=("MaaEnd.exe", "MFAAvalonia.exe", "MFAWPF.exe", "*MaaEnd*.exe"),
        preserve_paths=("config", "data"),
        run_as_admin=True,
        log_watch_pattern="debug/*.log",
        default_arguments="--autostart --quit-after-run",
        launch_modes=(
            LaunchMode(label="自動啟動日常並退出 (CLI)", arguments="--autostart --quit-after-run"),
            LaunchMode(label="自動啟動日常 (--autostart)", arguments="--autostart"),
            LaunchMode(label="開啟主介面", arguments=""),
        ),
        default_mode="自動啟動日常並退出 (CLI)",
        notes="首次使用建議先切換為「開啟主介面」設定遊戲路徑與日常流程，之後即可用 --autostart --quit-after-run 無人值守執行。",
        default_post_kill_processes="MaaEnd.exe, MFAAvalonia.exe, Endfield.exe",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="ok_endfield",
        game="明日方舟：終末地",
        name="ok-end-field (終末地 ok-script)",
        repo="AliceJump/ok-end-field",
        homepage="https://github.com/AliceJump/ok-end-field",
        description="基於 ok-script 框架的《明日方舟：終末地》影像識別自動化與日常掛機工具。",
        asset_patterns=(
            "*Global*.zip",
            "*Global*.7z",
            "*Global*.exe",
            "*China*.zip",
            "*China*.7z",
            "*China*.exe",
            "*.zip",
            "*.7z",
            "*.exe",
        ),
        exclude_patterns=("*linux*", "*macos*", "*android*"),
        exe_candidates=("ok-ef.exe", "ok-end-field.exe", "*end*field*.exe", "*ok*.exe"),
        preserve_paths=("config", "configs"),
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-end-field/working/logs/*.log",
        default_arguments="-t 1 -e",
        launch_modes=(
            LaunchMode(label="自動日常並退出 (-t 1 -e)", arguments="-t 1 -e"),
            LaunchMode(label="開啟設定介面", arguments=""),
        ),
        default_mode="自動日常並退出 (-t 1 -e)",
        notes="與 ok-ww / ok-nte 同屬 ok-script 生態，支援 -t 1 -e 執行日常後自動退出；首次使用請先切換「開啟設定介面」。",
        default_post_kill_processes="ok-ef.exe, ok-end-field.exe, Endfield.exe",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="zzz_onedragon",
        game="絕區零",
        name="絕區零 OneDragon (一條龍)",
        repo="OneDragon-Anything/ZenlessZoneZero-OneDragon",
        homepage="https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon",
        description="絕區零自動日常、惡名狩獵、零號空洞、自動戰鬥與一條龍流程工具。",
        asset_patterns=(
            "*WithRuntime-Full*.zip",
            "*WithRuntime-Full*.7z",
            "*WithRuntime*.zip",
            "*WithRuntime*.7z",
            "*.zip",
            "*.7z",
        ),
        exclude_patterns=("*RuntimeLauncher.zip", "*linux*", "*macos*", "*android*"),
        exe_candidates=(
            "OneDragon-RuntimeLauncher.exe",
            "OneDragon-Launcher.exe",
            "OneDragon-Installer.exe",
        ),
        preserve_paths=("config",),
        run_as_admin=True,
        log_watch_pattern=".log/log.txt",
        default_arguments="-o -c",
        launch_modes=(
            LaunchMode(label="直接跑一條龍並關閉遊戲 (CLI)", arguments="-o -c"),
            LaunchMode(label="直接跑一條龍 (CLI)", arguments="-o"),
            LaunchMode(label="開啟設定介面", arguments=""),
        ),
        default_mode="直接跑一條龍並關閉遊戲 (CLI)",
        notes="預設以 -o -c 直接執行一條龍並於完成後自動關閉遊戲與退出；首次使用請點「開啟頁面設定」完成初始配置。",
        default_post_kill_processes="ZenlessZoneZero.exe, OneDragon-RuntimeLauncher.exe, OneDragon-Launcher.exe",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="ok_ww",
        game="鳴潮",
        name="ok-ww (OK-Wuthering-Waves)",
        repo="ok-oldking/ok-wuthering-waves",
        homepage="https://github.com/ok-oldking/ok-wuthering-waves",
        description="鳴潮背景自動日常、清體力、聲骸刷取與自動戰鬥工具（支援國際服 / 國服）。",
        asset_patterns=(
            "ok-ww-win32-Global*.7z",
            "ok-ww-win32-Global*.zip",
            "ok-ww-win32-China*.7z",
            "*.7z",
            "*.zip",
        ),
        exclude_patterns=("*linux*", "*macos*", "*android*"),
        exe_candidates=("ok-ww.exe", "ok-ww.cmd", "ok-ww.bat"),
        preserve_paths=("data/config", "config", "configs"),
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-ww/working/logs/*.log",
        default_arguments="-t DailyTask -e",
        launch_modes=(
            LaunchMode(label="自動日常並退出 (CLI)", arguments="-t DailyTask -e"),
            LaunchMode(label="無介面後台日常 (-h)", arguments="-t DailyTask -e -h"),
            LaunchMode(label="開啟設定介面", arguments=""),
        ),
        default_mode="自動日常並退出 (CLI)",
        notes="已支援直連內嵌 Python 或 ok-ww.exe 啟動，預設 -t DailyTask -e 跑完自動退出；首次使用請先切換「開啟設定介面」。",
        default_post_kill_processes="ok-ww.exe, Client-Win64-Shipping.exe",
        default_stall_timeout_minutes=10,
    ),
    CatalogTool(
        id="ok_nte",
        game="異環 NTE",
        name="ok-nte (異環自動化工具)",
        repo="BnanZ0/ok-nte",
        homepage="https://github.com/BnanZ0/ok-nte",
        description="《異環》(Neverness to Everness) 畫面識別自動日常、週常、釣魚與副本掛機工具。",
        asset_patterns=(
            "ok-nte*win*full*.zip",
            "ok-nte*win*full*.7z",
            "ok-nte*full*.zip",
            "ok-nte*full*.7z",
            "ok-nte*win*.zip",
            "ok-nte*win*.7z",
            "*.zip",
            "*.7z",
            "*.exe",
        ),
        exclude_patterns=("*linux*", "*macos*", "*android*"),
        exe_candidates=("ok-nte.exe", "ok-nte.cmd", "ok-nte.bat", "*nte*.exe", "*nte*.cmd"),
        preserve_paths=("data/config", "config", "configs"),
        run_as_admin=True,
        log_watch_pattern="logs/*.log;data/apps/ok-nte/working/logs/*.log",
        default_arguments="-t 1 -e",
        launch_modes=(
            LaunchMode(label="自動日常並退出 (-t 1 -e)", arguments="-t 1 -e"),
            LaunchMode(label="開啟設定介面", arguments=""),
        ),
        default_mode="自動日常並退出 (-t 1 -e)",
        notes="基於 ok-script 框架，支援 -t 1 -e 執行首項日常任務後自動退出；首次使用請先切換「開啟設定介面」。",
        default_post_kill_processes="ok-nte.exe",
        default_stall_timeout_minutes=10,
    ),
)

CATALOG_BY_ID: dict[str, CatalogTool] = {tool.id: tool for tool in CATALOG_TOOLS}
