"""資料模型定義：任務、快捷啟動模式、排程規則、應用程式設定與執行期事件。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
import re
from typing import Any, Optional
import uuid


class TaskStatus(str, Enum):
    IDLE = "idle"
    QUEUED = "queued"
    RUNNING = "running"
    STOPPING = "stopping"
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    STOPPED = "stopped"

    @property
    def label(self) -> str:
        return {
            TaskStatus.IDLE: "待機中",
            TaskStatus.QUEUED: "排隊中",
            TaskStatus.RUNNING: "執行中",
            TaskStatus.STOPPING: "中止中",
            TaskStatus.SUCCESS: "已完成",
            TaskStatus.FAILED: "執行失敗",
            TaskStatus.TIMEOUT: "執行超時",
            TaskStatus.STOPPED: "已停止",
        }[self]


class LogLevel(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    SUCCESS = "SUCCESS"
    SYSTEM = "SYSTEM"


TOOL_TYPES: tuple[tuple[str, str], ...] = (
    ("exe", "執行檔 (.exe)"),
    ("python", "Python 腳本 (.py)"),
    ("bat", "批次檔 (.bat / .cmd)"),
    ("powershell", "PowerShell (.ps1)"),
)

WEEKDAY_LABELS: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "日")


def new_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def to_portable_path(path_str: str, base_dir: Optional[Path]) -> str:
    """若路徑位於程式根目錄內，自動轉為相對路徑以支援整包搬移至其他電腦。"""
    raw = (path_str or "").strip()
    if not raw or base_dir is None:
        return raw
    try:
        p = Path(raw)
        if not p.is_absolute():
            return raw
        rel = p.resolve().relative_to(base_dir.resolve())
        return str(rel)
    except ValueError:
        return raw
    except OSError:
        return raw


def resolve_portable_path(path_str: str, base_dir: Optional[Path]) -> str:
    """將儲存的相對路徑還原為以程式根目錄為基準的絕對路徑。"""
    raw = (path_str or "").strip()
    if not raw:
        return ""
    p = Path(raw)
    if p.is_absolute() or base_dir is None:
        return str(p)
    return str((base_dir / p).resolve())


@dataclass
class LaunchMode:
    """單一工具的快捷啟動模式（例如：直接跑一條龍 vs 開啟原工具設定介面）。"""

    label: str
    arguments: str = ""
    executable_override: str = ""  # 相對於工作目錄或絕對路徑的替代執行檔（如 March7th Launcher.exe）

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LaunchMode":
        return cls(
            label=str(data.get("label", "預設啟動")),
            arguments=str(data.get("arguments", "")),
            executable_override=str(data.get("executable_override", "")),
        )


@dataclass
class TaskConfig:
    id: str = field(default_factory=lambda: new_id("task"))
    name: str = ""
    game: str = "未分類"
    tool_type: str = "exe"
    executable_path: str = ""
    arguments: str = ""
    working_dir: str = ""
    python_interpreter: str = ""
    run_as_admin: bool = False
    log_watch_pattern: str = ""
    timeout_minutes: int = 40  # Watchdog 單次執行最大分鐘數（0 表示不限時）
    stall_timeout_minutes: int = 0  # 日誌靜默防卡死分鐘數（0 表示停用）
    post_kill_processes: str = ""  # 選填：結束或超時後主動清理之殘留進程名，逗號分隔（如 YuanShen.exe）
    notes: str = ""
    catalog_id: Optional[str] = None
    launch_modes: list[dict[str, str]] = field(default_factory=list)
    selected_mode: str = ""
    last_run_at: Optional[str] = None
    last_exit_code: Optional[int] = None
    created_at: str = field(default_factory=now_str)

    def get_modes(self) -> list[LaunchMode]:
        modes: list[LaunchMode] = []
        for item in self.launch_modes:
            if isinstance(item, dict) and item.get("label"):
                modes.append(LaunchMode.from_dict(item))
        return modes

    def active_mode(self) -> Optional[LaunchMode]:
        modes = self.get_modes()
        if not modes:
            return None
        for mode in modes:
            if mode.label == self.selected_mode:
                return mode
        return modes[0]

    def resolve_daily_mode(self) -> Optional[LaunchMode]:
        """解析「啟動每日」對應模式：若目前選取模式帶自動參數則優先使用，否則選取首個帶參數模式。"""
        modes = self.get_modes()
        if not modes:
            return None
        selected = next((m for m in modes if m.label == self.selected_mode), None)
        has_any_cli = any(m.arguments.strip() for m in modes)
        if selected is not None and (selected.arguments.strip() or not has_any_cli):
            return selected
        for mode in modes:
            if mode.arguments.strip():
                return mode
        return modes[0]

    def resolve_settings_gui_mode(self) -> LaunchMode:
        """解析「開啟頁面設定」對應模式：優先選取無自動參數的原工具介面模式。"""
        modes = self.get_modes()
        for mode in modes:
            if not mode.arguments.strip():
                return mode
        return LaunchMode(label="開啟頁面設定", arguments="")

    def resolved_executable_path(self, base_dir: Optional[Path] = None, mode_label: Optional[str] = None) -> str:
        base_exe = resolve_portable_path(self.executable_path, base_dir)
        target_mode: Optional[LaunchMode] = None
        if mode_label:
            target_mode = next((m for m in self.get_modes() if m.label == mode_label), None)
        else:
            target_mode = self.active_mode()

        if target_mode and target_mode.executable_override.strip():
            override = target_mode.executable_override.strip()
            override_path = Path(override)
            if override_path.is_absolute():
                return str(override_path)
            cwd = self.resolved_working_dir(base_dir)
            if cwd:
                candidate = Path(cwd) / override_path
                if candidate.exists():
                    return str(candidate)
            if base_exe:
                candidate = Path(base_exe).parent / override_path
                if candidate.exists():
                    return str(candidate)
            return str((Path(cwd) / override_path) if cwd else override_path)
        return base_exe

    def resolved_arguments(self, mode_label: Optional[str] = None) -> str:
        target_mode: Optional[LaunchMode] = None
        if mode_label:
            target_mode = next((m for m in self.get_modes() if m.label == mode_label), None)
        else:
            target_mode = self.active_mode()
        if target_mode is not None:
            return target_mode.arguments
        return self.arguments

    def resolved_working_dir(self, base_dir: Optional[Path] = None) -> str:
        if self.working_dir and self.working_dir.strip():
            return resolve_portable_path(self.working_dir, base_dir)
        exe = resolve_portable_path(self.executable_path, base_dir)
        if exe:
            parent = Path(exe).parent
            if str(parent) and str(parent) != ".":
                return str(parent)
        return ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskConfig":
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        if not filtered.get("id"):
            filtered["id"] = new_id("task")
        if not filtered.get("game"):
            filtered["game"] = "未分類"
        if filtered.get("tool_type") not in {"exe", "python", "bat", "powershell"}:
            filtered["tool_type"] = "exe"
        if not isinstance(filtered.get("launch_modes"), list):
            filtered["launch_modes"] = []
        try:
            filtered["timeout_minutes"] = max(0, min(720, int(filtered.get("timeout_minutes", 40))))
        except (TypeError, ValueError):
            filtered["timeout_minutes"] = 40
        try:
            filtered["stall_timeout_minutes"] = max(0, min(180, int(filtered.get("stall_timeout_minutes", 0))))
        except (TypeError, ValueError):
            filtered["stall_timeout_minutes"] = 0
        return cls(**filtered)


def _coerce_weekday(value: Any) -> Optional[int]:
    """將星期值（0=週一 … 6=週日，允許數字字串）轉為 int；無效值回傳 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        day = value
    elif isinstance(value, str) and value.strip().isdigit():
        day = int(value.strip())
    else:
        return None
    return day if 0 <= day <= 6 else None


@dataclass
class ScheduleRule:
    id: str = field(default_factory=lambda: new_id("sched"))
    name: str = ""
    enabled: bool = True
    task_ids: list[str] = field(default_factory=list)
    frequency: str = "daily"  # "daily" | "weekly"
    weekdays: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    time_hhmm: str = "04:05"
    last_triggered_key: Optional[str] = None
    last_triggered_at: Optional[str] = None
    # 規則啟用或排程內容（時間／星期／頻率）最後變更的時間；錯過判斷以此為下限，避免新規則誤報。
    enabled_at: Optional[str] = None
    # 已提示過「錯過」的應觸發時間鍵（YYYY-MM-DD HH:MM），避免同一次錯過重複提示。
    last_missed_notified: Optional[str] = None

    def normalized_weekdays(self) -> list[int]:
        days = sorted({d for d in (_coerce_weekday(v) for v in self.weekdays) if d is not None})
        return days if days else [0, 1, 2, 3, 4, 5, 6]

    def summary_text(self) -> str:
        if self.frequency == "weekly":
            day_str = " / ".join(WEEKDAY_LABELS[d] for d in self.normalized_weekdays())
            return f"每週 ({day_str}) {self.time_hhmm}"
        return f"每日 {self.time_hhmm}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["weekdays"] = self.normalized_weekdays()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScheduleRule":
        """從設定檔還原規則；型別異常的欄位在此正規化，讓單一壞規則不致於影響排程引擎的其他規則。"""
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        if not filtered.get("id"):
            filtered["id"] = new_id("sched")
        if filtered.get("frequency") not in {"daily", "weekly"}:
            filtered["frequency"] = "daily"
        if not isinstance(filtered.get("task_ids"), list):
            filtered["task_ids"] = []
        if "time_hhmm" in filtered and not isinstance(filtered["time_hhmm"], str):
            # 時間異常時停用觸發（空字串無法解析），等待使用者於介面修正，而非改用預設時間。
            filtered["time_hhmm"] = ""
        if "weekdays" in filtered:
            raw_days = filtered["weekdays"]
            if isinstance(raw_days, list):
                filtered["weekdays"] = [d for d in (_coerce_weekday(v) for v in raw_days) if d is not None]
            else:
                del filtered["weekdays"]
        return cls(**filtered)


DEFAULT_WINDOW_WIDTH = 940
DEFAULT_WINDOW_HEIGHT = 600
LAYOUT_VERSION = 2  # 2：預設視窗縮小為 940x600，日誌移至詳情面板下方

_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)((?:[+-]-?\d+){2})?$")


def migrate_window_geometry(geometry: str) -> str:
    """將舊版儲存的視窗大小限制在新預設以內（僅縮小、不放大），並保留視窗位置。"""
    match = _GEOMETRY_RE.match((geometry or "").strip())
    if match is None:
        return f"{DEFAULT_WINDOW_WIDTH}x{DEFAULT_WINDOW_HEIGHT}"
    width = min(int(match.group(1)), DEFAULT_WINDOW_WIDTH)
    height = min(int(match.group(2)), DEFAULT_WINDOW_HEIGHT)
    return f"{width}x{height}{match.group(3) or ''}"


@dataclass
class AppSettings:
    appearance_mode: str = "Dark"  # "Dark" | "Light" | "System"
    color_scheme: str = "orange"  # Flexoki 8 色：orange / blue / cyan / green / purple / magenta / red / yellow
    sidebar_collapsed: bool = False
    show_log_panel: bool = True
    serialize_execution: bool = True
    cooldown_seconds: int = 5  # 跨遊戲切換冷卻秒數，避免反作弊衝突與搶焦點
    max_log_lines: int = 5000
    window_geometry: str = f"{DEFAULT_WINDOW_WIDTH}x{DEFAULT_WINDOW_HEIGHT}"
    layout_version: int = 1  # 介面版面世代；用於一次性遷移舊版儲存的視窗大小
    github_proxy: str = ""  # 選填 GitHub 下載加速前綴，例如 https://gh-proxy.com/
    discord_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_on_success: bool = True
    notify_on_failure: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        if filtered.get("appearance_mode") not in {"Dark", "Light", "System"}:
            filtered["appearance_mode"] = "Dark"
        if filtered.get("color_scheme") not in {"orange", "blue", "cyan", "green", "purple", "magenta", "red", "yellow"}:
            filtered["color_scheme"] = "orange"
        filtered["sidebar_collapsed"] = bool(filtered.get("sidebar_collapsed", False))
        filtered["show_log_panel"] = bool(filtered.get("show_log_panel", True))
        try:
            filtered["layout_version"] = int(filtered.get("layout_version", 1))
        except (TypeError, ValueError):
            filtered["layout_version"] = 1
        try:
            filtered["max_log_lines"] = max(500, min(50000, int(filtered.get("max_log_lines", 5000))))
        except (TypeError, ValueError):
            filtered["max_log_lines"] = 5000
        try:
            filtered["cooldown_seconds"] = max(0, min(120, int(filtered.get("cooldown_seconds", 5))))
        except (TypeError, ValueError):
            filtered["cooldown_seconds"] = 5
        return cls(**filtered)


@dataclass(frozen=True)
class LogEntry:
    timestamp: str
    task_id: str
    level: LogLevel
    message: str
    source: str = "stdout"  # "stdout" | "file" | "system"

    def format_line(self) -> str:
        prefix = f"[{self.timestamp}] [{self.level.value}]"
        if self.source == "file":
            prefix += " [Log檔]"
        return f"{prefix} {self.message}"


@dataclass(frozen=True)
class UIEvent:
    kind: str  # "status" | "log" | "queue" | "schedule_triggered" | "tasks_changed"
    payload: dict[str, Any]
