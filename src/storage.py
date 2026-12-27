"""JSON 設定檔讀寫模組，提供原子寫入與毀損容錯。"""

from __future__ import annotations

from datetime import datetime
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

from src.models import AppSettings, ScheduleRule, TaskConfig

logger = logging.getLogger(__name__)

_IO_RETRY_ATTEMPTS = 5
_IO_RETRY_BASE_DELAY_SEC = 0.05
_ATOMIC_WRITE_LOCK = threading.RLock()


def write_text_atomic(path: Path, text: str) -> None:
    """以同目錄唯一暫存檔 + fsync + Windows 鎖檔重試進行原子寫入，失敗自動清理暫存檔。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _ATOMIC_WRITE_LOCK:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as fp:
                tmp_path = Path(fp.name)
                fp.write(text)
                fp.flush()
                os.fsync(fp.fileno())

            last_exc: PermissionError | None = None
            for attempt in range(_IO_RETRY_ATTEMPTS):
                try:
                    os.replace(tmp_path, target)
                    tmp_path = None
                    return
                except PermissionError as exc:
                    last_exc = exc
                    if attempt + 1 < _IO_RETRY_ATTEMPTS:
                        time.sleep(_IO_RETRY_BASE_DELAY_SEC * (attempt + 1))
            assert last_exc is not None
            raise last_exc
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass


def _unique_corrupted_backup_path(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = path.with_name(f"{path.name}.corrupted.{stamp}")
    if not base.exists():
        return base
    for idx in range(1, 1000):
        cand = path.with_name(f"{path.name}.corrupted.{stamp}_{idx}")
        if not cand.exists():
            return cand
    return path.with_name(f"{path.name}.corrupted.{stamp}_{os.getpid()}")


def quarantine_corrupted_file(path: Path, reason: str) -> None:
    """將無法使用的設定檔另存為 `<name>.corrupted.<時間戳>` 備份（失敗時拋出，避免之後的寫入覆寫原檔）。"""
    logger.warning("設定檔 %s 內容已毀損（%s），改用預設值並另存備份。", path.name, reason)
    backup = _unique_corrupted_backup_path(path)
    try:
        os.replace(path, backup)
    except OSError as exc:
        logger.error("備份無效的 %s 失敗，為保護原檔不予覆寫：%s", path.name, exc)
        raise
    logger.warning("已將無效的 %s 另存為 %s", path.name, backup.name)


def read_json_file(path: Path, default: Any, expected_type: type) -> Any:
    """讀取 JSON 設定檔並驗證頂層型別。

    - 檔案不存在或內容為空白：回傳 default。
    - 內容無法解析、或頂層型別不是 expected_type：先備份為 `.corrupted.<時間戳>`，再回傳 default。
    - 暫時性 I/O 錯誤（例如被其他程式鎖住）：重試後仍失敗則重拋，保留原檔，不以預設值覆寫。
    """
    path = Path(path)
    if not path.exists():
        return default
    try:
        text = _read_text_with_retry(path)
    except FileNotFoundError:
        return default
    except UnicodeDecodeError as exc:
        quarantine_corrupted_file(path, f"編碼無法解析：{exc}")
        return default
    except OSError as exc:
        logger.error("讀取設定檔 %s 發生暫時性 I/O 錯誤（保留原檔，不靜默覆寫）：%s", path.name, exc)
        raise

    if not text.strip():
        return default
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        quarantine_corrupted_file(path, f"JSON 解析失敗：{exc}")
        return default
    if not isinstance(parsed, expected_type):
        quarantine_corrupted_file(path, f"頂層型別應為 {expected_type.__name__}，實際為 {type(parsed).__name__}")
        return default
    return parsed


def _read_text_with_retry(path: Path) -> str:
    last_exc: PermissionError | None = None
    for attempt in range(_IO_RETRY_ATTEMPTS):
        try:
            return path.read_text(encoding="utf-8-sig")
        except PermissionError as exc:
            last_exc = exc
            if attempt + 1 < _IO_RETRY_ATTEMPTS:
                time.sleep(_IO_RETRY_BASE_DELAY_SEC * (attempt + 1))
    assert last_exc is not None
    raise last_exc


class ConfigStorage:
    def __init__(self, config_dir: Path | str) -> None:
        self.config_dir = Path(config_dir)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_path = self.config_dir / "tasks.json"
        self.schedules_path = self.config_dir / "schedules.json"
        self.settings_path = self.config_dir / "settings.json"
        self._lock = threading.RLock()

    def _read_json(self, path: Path, default: Any, expected_type: type) -> Any:
        with self._lock:
            return read_json_file(path, default, expected_type)

    def _write_json_atomic(self, path: Path, payload: Any) -> None:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        with self._lock:
            write_text_atomic(path, serialized)

    def load_raw_task_dicts(self) -> list[dict[str, Any]]:
        raw = self._read_json(self.tasks_path, [], list)
        return [item for item in raw if isinstance(item, dict)]

    def load_tasks(self) -> list[TaskConfig]:
        return [TaskConfig.from_dict(item) for item in self.load_raw_task_dicts()]

    def save_tasks(self, tasks: list[TaskConfig]) -> None:
        self._write_json_atomic(self.tasks_path, [t.to_dict() for t in tasks])

    def load_schedules(self) -> list[ScheduleRule]:
        raw = self._read_json(self.schedules_path, [], list)
        rules: list[ScheduleRule] = []
        for item in raw:
            if isinstance(item, dict):
                rules.append(ScheduleRule.from_dict(item))
        return rules

    def save_schedules(self, rules: list[ScheduleRule]) -> None:
        self._write_json_atomic(self.schedules_path, [r.to_dict() for r in rules])

    def load_settings(self) -> AppSettings:
        raw = self._read_json(self.settings_path, {}, dict)
        return AppSettings.from_dict(raw)

    def save_settings(self, settings: AppSettings) -> None:
        self._write_json_atomic(self.settings_path, settings.to_dict())
