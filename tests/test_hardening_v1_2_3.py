"""V1.2.3 回歸測試：設定檔解析失敗不覆寫、任務結束寫檔失敗不卡佇列、Profile 損毀保留備份、
偵測遊戲不覆蓋有效手動路徑、tools/ 不進版控、JSON 頂層型別不符先備份。"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.core.config_adapters import OkScriptConfigAdapter
from src.core.machine_profiles import MachineProfileManager
from src.core.scheduler import SchedulerEngine
from src.core.task_manager import TaskManager
from src.models import AppSettings, ScheduleRule, TaskConfig, TaskStatus
from src.storage import ConfigStorage


def _wait_until(predicate, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


# ----------------------------------------------------------------------
# 項目 7：JSON 頂層型別不符時先備份，不得直接覆寫
# ----------------------------------------------------------------------
class TestTopLevelTypeMismatchBacksUp(unittest.TestCase):
    def test_tasks_dict_top_level_is_backed_up_before_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.tasks_path.write_text("{}", encoding="utf-8")

            self.assertEqual(storage.load_tasks(), [])
            backups = list(config_dir.glob("tasks.json.corrupted.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "{}")
            self.assertFalse(storage.tasks_path.exists())

    def test_schedules_null_top_level_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.schedules_path.write_text("null", encoding="utf-8")

            self.assertEqual(storage.load_schedules(), [])
            backups = list(config_dir.glob("schedules.json.corrupted.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "null")

    def test_settings_list_top_level_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            storage = ConfigStorage(config_dir)
            storage.settings_path.write_text("[]", encoding="utf-8")

            self.assertIsInstance(storage.load_settings(), AppSettings)
            backups = list(config_dir.glob("settings.json.corrupted.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "[]")


# ----------------------------------------------------------------------
# 項目 1：ok-script 設定檔解析失敗時不得覆寫（含 devices.json）
# ----------------------------------------------------------------------
class TestOkScriptSaveRefusesUnparseableFiles(unittest.TestCase):
    def _adapter(self, root: Path) -> OkScriptConfigAdapter:
        adapter = OkScriptConfigAdapter(
            root,
            tool_id="ok_nte",
            game="異環 NTE",
            title="ok-nte (異環)",
            config_rel_dir="configs",
            exe_hint="NTE.exe",
        )
        adapter.configs_dir.mkdir(parents=True, exist_ok=True)
        return adapter

    def test_save_refuses_when_basic_options_is_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = self._adapter(Path(tmp))
            broken = '{"Start/Stop": "F9", "Launch with DX11": true,}'  # 尾逗號：非標準 JSON
            adapter.basic_path.write_text(broken, encoding="utf-8")

            with self.assertRaises(RuntimeError):
                adapter.save({"Start/Stop": "F10"})
            self.assertEqual(adapter.basic_path.read_text(encoding="utf-8"), broken)

    def test_save_refuses_when_devices_json_is_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = self._adapter(Path(tmp))
            broken = '{"pc_full_path": "C:/Games/NTE.exe",}'
            adapter.devices_path.write_text(broken, encoding="utf-8")
            adapter.basic_path.write_text('{"Start/Stop": "F9"}', encoding="utf-8")

            with self.assertRaises(RuntimeError):
                adapter.save({"pc_full_path": "D:/NTE/NTE.exe"})
            self.assertEqual(adapter.devices_path.read_text(encoding="utf-8"), broken)

    def test_load_reports_unparseable_files_as_not_initialized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = self._adapter(Path(tmp))
            adapter.basic_path.write_text('{"Start/Stop": "F9",}', encoding="utf-8")

            self.assertFalse(adapter.load().initialized)

    def test_save_still_creates_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = self._adapter(Path(tmp))
            adapter.save({"pc_full_path": "D:/NTE/NTE.exe", "Start/Stop": "F10"})

            devices = json.loads(adapter.devices_path.read_text(encoding="utf-8"))
            basic = json.loads(adapter.basic_path.read_text(encoding="utf-8"))
            self.assertEqual(devices["pc_full_path"], "D:/NTE/NTE.exe")
            self.assertEqual(basic["Start/Stop"], "F10")


# ----------------------------------------------------------------------
# 項目 3：machine_profiles 損毀或讀不到時不得覆寫
# ----------------------------------------------------------------------
class TestMachineProfileCorruption(unittest.TestCase):
    def test_corrupted_profile_is_backed_up_before_new_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            cfg.mkdir()
            profile = cfg / "machine_profiles.json"
            original = '{"machines": {"HOME-PC": {"march7th": "D:/Games/StarRail.exe"}}'  # 截斷
            profile.write_text(original, encoding="utf-8")

            mp = MachineProfileManager(cfg, root)
            mp.record_tool_path("bettergi", "E:/Genshin/YuanShen.exe", machine_id="LAB-PC")

            backups = list(cfg.glob("machine_profiles.json.corrupted.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), original)
            self.assertEqual(mp.get_machine_paths("LAB-PC"), {"bettergi": "E:/Genshin/YuanShen.exe"})

    def test_unreadable_profile_refuses_write_and_keeps_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            cfg.mkdir()
            profile = cfg / "machine_profiles.json"
            original = json.dumps({"machines": {"HOME-PC": {"march7th": "D:/Games/StarRail.exe"}}})
            profile.write_text(original, encoding="utf-8")

            real_read_text = Path.read_text

            def _locked_read_text(self_path, *args, **kwargs):
                if self_path == profile:
                    raise PermissionError("locked by another process")
                return real_read_text(self_path, *args, **kwargs)

            mp = MachineProfileManager(cfg, root)
            with (
                patch("src.storage.time.sleep"),
                patch.object(Path, "read_text", _locked_read_text),
                self.assertRaises(PermissionError),
            ):
                mp.record_tool_path("bettergi", "E:/Genshin/YuanShen.exe", machine_id="LAB-PC")

            self.assertEqual(profile.read_text(encoding="utf-8"), original)
            self.assertEqual(list(cfg.glob("machine_profiles.json.corrupted.*")), [])


# ----------------------------------------------------------------------
# 項目 2：任務結束時寫檔失敗，不得讓佇列停住或任務卡在執行中
# ----------------------------------------------------------------------
class TestTaskFinishSurvivesPersistFailure(unittest.TestCase):
    def test_queue_advances_when_tasks_json_write_fails_at_finish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace = tmp_path / "trace.txt"

            def _script(name: str, hold: float) -> Path:
                path = tmp_path / f"{name}.py"
                path.write_text(
                    "import time\n"
                    f"open({str(trace)!r}, 'a', encoding='utf-8').write({name!r} + '\\n')\n"
                    f"time.sleep({hold})\n",
                    encoding="utf-8",
                )
                return path

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True, cooldown_seconds=0), project_root=tmp_path)
            task_a = mgr.add_task(
                TaskConfig(name="A", game="G", tool_type="python", executable_path=str(_script("A", 0.8)), python_interpreter=sys.executable)
            )
            task_b = mgr.add_task(
                TaskConfig(name="B", game="G", tool_type="python", executable_path=str(_script("B", 0.0)), python_interpreter=sys.executable)
            )

            # 只讓「任務結束時」的寫檔失敗（模擬防毒或同步程式鎖住 tasks.json）
            fail_writes = {"on": False}
            real_save = storage.save_tasks

            def _flaky_save(tasks: list[TaskConfig]) -> None:
                if fail_writes["on"]:
                    raise PermissionError("tasks.json locked")
                real_save(tasks)

            storage.save_tasks = _flaky_save  # type: ignore[method-assign]
            mgr.start_task(task_a.id)
            fail_writes["on"] = True
            mgr.start_task(task_b.id)  # A 執行中，B 排入佇列

            self.assertTrue(
                _wait_until(lambda: mgr.get_status(task_b.id) == TaskStatus.SUCCESS, timeout=20.0),
                "A 結束時寫檔失敗後，佇列中的 B 應仍被派發並完成",
            )
            self.assertEqual(mgr.get_status(task_a.id), TaskStatus.SUCCESS)
            self.assertFalse(mgr.has_active_tasks())
            self.assertEqual(trace.read_text(encoding="utf-8").splitlines(), ["A", "B"])
            mgr.stop_all(wait_timeout=5)


# ----------------------------------------------------------------------
# 項目 6：偵測遊戲不得覆蓋仍有效的手動路徑（只補空白或已失效的）
# ----------------------------------------------------------------------
class TestDetectKeepsValidManualPaths(unittest.TestCase):
    def test_detect_button_path_does_not_overwrite_existing_paths(self) -> None:
        from src.ui.views import workbench_view

        fake_view = SimpleNamespace(
            machine_profiles=MagicMock(),
            list_panel=MagicMock(),
            after=MagicMock(),
            winfo_exists=lambda: False,
            winfo_toplevel=MagicMock(),
        )
        fake_view.machine_profiles.auto_detect_and_apply.return_value = {}

        class _ImmediateThread:
            def __init__(self, target, name=None, daemon=None) -> None:
                self._target = target

            def start(self) -> None:
                self._target()

        with patch.object(workbench_view.threading, "Thread", _ImmediateThread):
            workbench_view.WorkbenchView._auto_detect_local_games(fake_view)

        kwargs = fake_view.machine_profiles.auto_detect_and_apply.call_args.kwargs
        self.assertFalse(kwargs.get("overwrite_existing", False))

    def test_auto_detect_keeps_valid_manual_path_and_replaces_invalid_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manual = root / "manual" / "YuanShen.exe"
            manual.parent.mkdir(parents=True)
            manual.write_bytes(b"MZ")
            detected = root / "detected" / "YuanShen.exe"
            detected.parent.mkdir(parents=True)
            detected.write_bytes(b"MZ")

            cfg_dir = root / "config"
            cfg_dir.mkdir()
            bgi_config = root / "tools" / "bettergi" / "User" / "config.json"
            bgi_config.parent.mkdir(parents=True)
            bgi_config.write_text(
                json.dumps({"GenshinStartConfig": {"InstallPath": str(manual)}}, ensure_ascii=False),
                encoding="utf-8",
            )

            mp = MachineProfileManager(cfg_dir, root)
            with patch("src.core.machine_profiles.detect_local_game_exes", return_value={"bettergi": str(detected)}):
                mp.auto_detect_and_apply()
            data = json.loads(bgi_config.read_text(encoding="utf-8"))
            self.assertEqual(data["GenshinStartConfig"]["InstallPath"], str(manual))

            # 手動路徑已失效（檔案不存在）時才允許補上偵測結果
            manual.unlink()
            with patch("src.core.machine_profiles.detect_local_game_exes", return_value={"bettergi": str(detected)}):
                mp.auto_detect_and_apply()
            data = json.loads(bgi_config.read_text(encoding="utf-8"))
            self.assertEqual(data["GenshinStartConfig"]["InstallPath"], str(detected))


# ----------------------------------------------------------------------
# 項目 5：tools/ 必須列入 .gitignore
# ----------------------------------------------------------------------
class TestGitignoreCoversTools(unittest.TestCase):
    def test_tools_directory_is_ignored_by_git(self) -> None:
        git = shutil.which("git")
        root = Path(__file__).resolve().parents[1]
        if git is None or not (root / ".git").exists():
            self.skipTest("需要 git 工作區才能驗證 .gitignore")
        proc = subprocess.run(
            [git, "check-ignore", "-q", "tools/bettergi/User/config.json"],
            cwd=root,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, "tools/ 應列入 .gitignore")


# ----------------------------------------------------------------------
# 項目 4：單一排程規則資料異常不得影響其他規則（另見 test_scheduler.py）
# ----------------------------------------------------------------------
class _RecordingTaskManager:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def enqueue_tasks(self, task_ids: list[str], reason: str = "") -> int:
        self.calls.append(list(task_ids))
        return len(task_ids)


class TestBadScheduleRuleIsolation(unittest.TestCase):
    def test_malformed_rule_on_disk_does_not_block_other_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(Path(tmp))
            storage.schedules_path.write_text(
                json.dumps(
                    [
                        {
                            "id": "bad",
                            "name": "壞規則",
                            "enabled": True,
                            "task_ids": ["t1"],
                            "frequency": "weekly",
                            "weekdays": ["x", None],
                            "time_hhmm": None,
                        },
                        {
                            "id": "good",
                            "name": "正常規則",
                            "enabled": True,
                            "task_ids": ["t2"],
                            "frequency": "daily",
                            "time_hhmm": "04:05",
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            mgr = _RecordingTaskManager()
            eng = SchedulerEngine(storage, mgr)  # type: ignore[arg-type]

            from datetime import datetime

            eng.evaluate_at(datetime(2026, 12, 23, 4, 5, 30))
            self.assertIn(["t2"], mgr.calls)

    def test_rule_raising_in_memory_does_not_block_other_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(Path(tmp))
            mgr = _RecordingTaskManager()
            eng = SchedulerEngine(storage, mgr)  # type: ignore[arg-type]
            eng._rules.insert(0, ScheduleRule(id="bad", name="壞", task_ids=["t1"], time_hhmm=None))  # type: ignore[arg-type]
            eng._rules.append(ScheduleRule(id="good", name="好", task_ids=["t2"], time_hhmm="04:05"))

            from datetime import datetime

            eng.evaluate_at(datetime(2026, 12, 23, 4, 5, 10))
            self.assertIn(["t2"], mgr.calls)


if __name__ == "__main__":
    unittest.main()
