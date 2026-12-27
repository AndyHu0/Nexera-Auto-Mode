"""測試 JSON 設定檔讀寫、原子寫入與毀損容錯機制。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.models import AppSettings, ScheduleRule, TaskConfig
from src.storage import ConfigStorage, write_text_atomic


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

    def test_corrupted_json_falls_back_and_backs_up_with_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.tasks_path.write_text("{broken json!!!", encoding="utf-8")

            loaded = storage.load_tasks()
            self.assertEqual(loaded, [])
            backups = list(config_dir.glob("tasks.json.corrupted.*"))
            self.assertEqual(len(backups), 1)

            # 第二次毀損必須產生獨立備份檔，不可覆蓋前次備份
            storage.tasks_path.write_text("{broken again!!!", encoding="utf-8")
            self.assertEqual(storage.load_tasks(), [])
            backups2 = list(config_dir.glob("tasks.json.corrupted.*"))
            self.assertEqual(len(backups2), 2)

    def test_invalid_utf8_bytes_falls_back_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.settings_path.write_bytes(b"\xff\xfe\x00\x80invalid-utf8")

            loaded = storage.load_settings()
            self.assertIsInstance(loaded, AppSettings)
            backups = list(config_dir.glob("settings.json.corrupted.*"))
            self.assertEqual(len(backups), 1)

    def test_utf8_bom_json_loads_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.settings_path.write_bytes('{"color_scheme": "blue"}'.encode("utf-8-sig"))

            loaded = storage.load_settings()
            self.assertEqual(loaded.color_scheme, "blue")

    def test_permission_error_retries_and_does_not_silently_wipe_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.save_settings(AppSettings(color_scheme="green"))

            # 短暫 PermissionError：重試後應成功讀取
            real_read = Path.read_text
            calls = {"n": 0}

            def _flaky_read(self_path, *args, **kwargs):
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise PermissionError("antivirus lock")
                return real_read(self_path, *args, **kwargs)

            with patch.object(Path, "read_text", _flaky_read), patch("src.storage.time.sleep"):
                loaded = storage.load_settings()
            self.assertEqual(loaded.color_scheme, "green")
            self.assertEqual(calls["n"], 3)

            # 持續 PermissionError：應往上拋出，不可將原檔改名為 .corrupted 或靜默回退空值
            with patch.object(Path, "read_text", side_effect=PermissionError("locked")), patch("src.storage.time.sleep"):
                with self.assertRaises(PermissionError):
                    storage.load_settings()
            self.assertTrue(storage.settings_path.exists())
            self.assertEqual(list(config_dir.glob("settings.json.corrupted.*")), [])

    def test_atomic_write_retries_permission_error_and_cleans_tmp_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "data.json"
            real_replace = __import__("os").replace
            attempts = {"n": 0}

            def _flaky_replace(src, dst):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise PermissionError("busy")
                return real_replace(src, dst)

            with patch("src.storage.os.replace", side_effect=_flaky_replace), patch("src.storage.time.sleep"):
                write_text_atomic(target, '{"ok": true}')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}')
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

            # 持續失敗時應清理暫存檔
            with patch("src.storage.os.replace", side_effect=PermissionError("stuck")), patch("src.storage.time.sleep"):
                with self.assertRaises(PermissionError):
                    write_text_atomic(target, '{"ok": false}')
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}')

    def test_stall_timeout_minutes_roundtrip_and_clamping(self) -> None:
        self.assertEqual(TaskConfig.from_dict({"name": "A", "stall_timeout_minutes": 15}).stall_timeout_minutes, 15)
        self.assertEqual(TaskConfig.from_dict({"name": "B", "stall_timeout_minutes": -5}).stall_timeout_minutes, 0)
        self.assertEqual(TaskConfig.from_dict({"name": "C", "stall_timeout_minutes": 999}).stall_timeout_minutes, 180)
        self.assertEqual(TaskConfig.from_dict({"name": "D", "stall_timeout_minutes": "bad"}).stall_timeout_minutes, 0)


if __name__ == "__main__":
    unittest.main()
