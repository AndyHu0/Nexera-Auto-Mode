"""測試 JSON 設定檔讀寫、原子寫入與毀損容錯機制。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from src.models import AppSettings, ScheduleRule, TaskConfig
from src.storage import ConfigStorage


class TestConfigStorage(unittest.TestCase):
    def test_tasks_schedules_settings_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(Path(tmp))

            task = TaskConfig(
                name="BetterGI 一條龍",
                game="原神",
                tool_type="exe",
                executable_path=r"D:\Tools\BetterGI\BetterGI.exe",
                arguments="--startOneDragon",
                run_as_admin=True,
                log_watch_pattern="log/better-genshin-impact*.log",
                notes="每日清體力",
            )
            storage.save_tasks([task])
            loaded_tasks = storage.load_tasks()
            self.assertEqual(len(loaded_tasks), 1)
            self.assertEqual(loaded_tasks[0].name, "BetterGI 一條龍")
            self.assertEqual(loaded_tasks[0].game, "原神")
            self.assertTrue(loaded_tasks[0].run_as_admin)
            self.assertEqual(loaded_tasks[0].resolved_working_dir(), r"D:\Tools\BetterGI")

            rule = ScheduleRule(
                name="凌晨日常",
                enabled=True,
                task_ids=[task.id],
                frequency="weekly",
                weekdays=[0, 2, 4],
                time_hhmm="04:05",
            )
            storage.save_schedules([rule])
            loaded_rules = storage.load_schedules()
            self.assertEqual(len(loaded_rules), 1)
            self.assertEqual(loaded_rules[0].weekdays, [0, 2, 4])
            self.assertEqual(loaded_rules[0].task_ids, [task.id])

            settings = AppSettings(
                appearance_mode="Light",
                color_scheme="cyan",
                sidebar_collapsed=True,
                serialize_execution=False,
                max_log_lines=8000,
            )
            storage.save_settings(settings)
            loaded_settings = storage.load_settings()
            self.assertEqual(loaded_settings.appearance_mode, "Light")
            self.assertEqual(loaded_settings.color_scheme, "cyan")
            self.assertTrue(loaded_settings.sidebar_collapsed)
            self.assertFalse(loaded_settings.serialize_execution)
            self.assertEqual(loaded_settings.max_log_lines, 8000)

    def test_corrupted_json_falls_back_and_backs_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.tasks_path.write_text("{broken json!!!", encoding="utf-8")

            loaded = storage.load_tasks()
            self.assertEqual(loaded, [])
            self.assertTrue((config_dir / "tasks.json.corrupted").exists())


if __name__ == "__main__":
    unittest.main()
