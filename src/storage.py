"""JSON 設定檔讀寫模組，提供原子寫入與毀損容錯。"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from src.models import AppSettings, ScheduleRule, TaskConfig

logger = logging.getLogger(__name__)


class ConfigStorage:
    def __init__(self, config_dir: Path | str) -> None:
        self.config_dir = Path(config_dir)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_path = self.config_dir / "tasks.json"
        self.schedules_path = self.config_dir / "schedules.json"
        self.settings_path = self.config_dir / "settings.json"

    def _read_json(self, path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            text = path.read_text(encoding="utf-8")
            if not text.strip():
                return default
            return json.loads(text)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("設定檔 %s 無法讀取或已毀損，改用預設值：%s", path.name, exc)
            backup = path.with_suffix(path.suffix + ".corrupted")
            try:
                if not backup.exists():
                    path.replace(backup)
                    logger.warning("已將毀損的 %s 另存為 %s", path.name, backup.name)
            except OSError as move_exc:
                logger.warning("備份毀損的 %s 失敗：%s", path.name, move_exc)
            return default

    def _write_json_atomic(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(serialized)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, path)

    def load_tasks(self) -> list[TaskConfig]:
        raw = self._read_json(self.tasks_path, [])
        if not isinstance(raw, list):
            return []
        tasks: list[TaskConfig] = []
        for item in raw:
            if isinstance(item, dict):
                tasks.append(TaskConfig.from_dict(item))
        return tasks

    def save_tasks(self, tasks: list[TaskConfig]) -> None:
        self._write_json_atomic(self.tasks_path, [t.to_dict() for t in tasks])

    def load_schedules(self) -> list[ScheduleRule]:
        raw = self._read_json(self.schedules_path, [])
        if not isinstance(raw, list):
            return []
        rules: list[ScheduleRule] = []
        for item in raw:
            if isinstance(item, dict):
                rules.append(ScheduleRule.from_dict(item))
        return rules

    def save_schedules(self, rules: list[ScheduleRule]) -> None:
        self._write_json_atomic(self.schedules_path, [r.to_dict() for r in rules])

    def load_settings(self) -> AppSettings:
        raw = self._read_json(self.settings_path, {})
        if not isinstance(raw, dict):
            return AppSettings()
        return AppSettings.from_dict(raw)

    def save_settings(self, settings: AppSettings) -> None:
        self._write_json_atomic(self.settings_path, settings.to_dict())
