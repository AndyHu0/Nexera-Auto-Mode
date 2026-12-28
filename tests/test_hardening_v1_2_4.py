"""V1.2.4 低嚴重度修復回歸測試：批次啟動一致性、設定檔鎖定處理、日誌解碼、UI 執行緒交接、提權結束追蹤、依賴與內建工具完整性。"""

from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import src.storage as storage_mod
from src.core.log_tailer import decode_bytes
from src.core.process_runner import ProcessRunner
from src.core.task_manager import TaskManager
from src.models import AppSettings, TaskConfig, TaskStatus
from src.storage import ConfigLockedError, ConfigStorage
from src.ui.ui_dispatch import drain_ui_queue, post_to_ui, run_if_alive

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# (1) 排程與「全部執行」須遵守 serialize_execution，與手動啟動一致
# ---------------------------------------------------------------------------
class _FakeRunner:
    instances: list["_FakeRunner"] = []

    def __init__(self, task, on_log, on_finish, **kwargs) -> None:  # noqa: ANN001
        self.task = task
        self.on_finish = on_finish
        self.pid = None
        self.finish_reason = ""
        _FakeRunner.instances.append(self)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.on_finish(-1, True, False, 0.0)

    def join(self, timeout=None) -> bool:  # noqa: ANN001
        return True

    def finish(self, code: int = 0) -> None:
        self.on_finish(code, False, False, 0.0)


class TestBatchLaunchFollowsSerializeSetting(unittest.TestCase):
    def setUp(self) -> None:
        _FakeRunner.instances = []
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.exe = self.root / "tool.exe"
        self.exe.write_bytes(b"")
        self._patch = patch("src.core.task_manager.ProcessRunner", _FakeRunner)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _manager(self, serialize: bool) -> tuple[TaskManager, list[str]]:
        storage = ConfigStorage(self.root / "config")
        mgr = TaskManager(storage, AppSettings(serialize_execution=serialize, cooldown_seconds=0), project_root=self.root)
        ids = [
            mgr.add_task(TaskConfig(name=f"T{i}", game=f"G{i}", executable_path=str(self.exe), tool_type="exe")).id
            for i in range(3)
        ]
        return mgr, ids

    def test_run_all_launches_in_parallel_when_serialize_disabled(self) -> None:
        mgr, ids = self._manager(serialize=False)
        self.assertEqual(mgr.enqueue_tasks(ids, reason="手動全部依序啟動每日"), 3)
        self.assertEqual(len(_FakeRunner.instances), 3)
        self.assertEqual(mgr.get_queue_snapshot(), [])
        for tid in ids:
            self.assertEqual(mgr.get_status(tid), TaskStatus.RUNNING)

    def test_schedule_launches_in_parallel_when_serialize_disabled(self) -> None:
        mgr, ids = self._manager(serialize=False)
        self.assertEqual(mgr.enqueue_tasks(ids[:2], reason="定時排程：測試"), 2)
        self.assertEqual(len(_FakeRunner.instances), 2)
        self.assertEqual(mgr.get_queue_snapshot(), [])

    def test_manual_start_matches_batch_when_serialize_disabled(self) -> None:
        mgr, ids = self._manager(serialize=False)
        self.assertTrue(mgr.start_task(ids[0])[0])
        self.assertTrue(mgr.start_task(ids[1])[0])
        self.assertEqual(len(_FakeRunner.instances), 2)
        self.assertEqual(mgr.get_queue_snapshot(), [])

    def test_run_all_still_queues_in_order_when_serialize_enabled(self) -> None:
        mgr, ids = self._manager(serialize=True)
        self.assertEqual(mgr.enqueue_tasks(ids, reason="手動全部依序啟動每日"), 3)
        self.assertEqual(len(_FakeRunner.instances), 1)
        self.assertEqual(mgr.get_queue_snapshot(), ids[1:])
        self.assertEqual(mgr.get_status(ids[1]), TaskStatus.QUEUED)

        # 第一個結束後，佇列依原順序派發下一個
        _FakeRunner.instances[0].finish(0)
        self.assertEqual(len(_FakeRunner.instances), 2)
        self.assertEqual(_FakeRunner.instances[1].task.id, ids[1])
        self.assertEqual(mgr.get_queue_snapshot(), ids[2:])


# ---------------------------------------------------------------------------
# (2) settings.json / tasks.json 被鎖定：重試、詢問，且絕不以預設值覆寫原檔
# ---------------------------------------------------------------------------
class TestLockedConfigHandling(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.config_dir = Path(self._tmp.name) / "config"
        seed = ConfigStorage(self.config_dir)
        seed.save_settings(AppSettings(color_scheme="green"))
        seed.save_tasks([TaskConfig(name="保留的任務", game="G", executable_path="x.exe")])
        self.settings_bytes = (self.config_dir / "settings.json").read_bytes()
        self.tasks_bytes = (self.config_dir / "tasks.json").read_bytes()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _always_locked(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
        raise PermissionError("檔案正被其他程式使用")

    def test_declined_retry_aborts_without_touching_settings(self) -> None:
        asked: list[tuple[str, str]] = []

        def decline(name: str, exc: OSError) -> bool:
            asked.append((name, type(exc).__name__))
            return False

        storage = ConfigStorage(self.config_dir, on_locked=decline)
        with patch.object(storage_mod, "read_json_file", side_effect=self._always_locked), patch(
            "src.storage.time.sleep"
        ) as sleep:
            with self.assertRaises(ConfigLockedError):
                storage.load_settings()
        self.assertEqual(asked, [("settings.json", "PermissionError")])
        self.assertEqual(sleep.call_count, 5)  # 自動重試 5 次間隔後才詢問
        self.assertEqual((self.config_dir / "settings.json").read_bytes(), self.settings_bytes)
        self.assertEqual(list(self.config_dir.glob("settings.json.corrupted.*")), [])

    def test_declined_retry_aborts_startup_without_touching_tasks(self) -> None:

        storage = ConfigStorage(self.config_dir, on_locked=lambda name, exc: False)
        with patch.object(storage_mod, "read_json_file", side_effect=self._always_locked), patch(
            "src.storage.time.sleep"
        ):
            with self.assertRaises(ConfigLockedError):
                TaskManager(storage, AppSettings(), project_root=self.config_dir.parent)
        self.assertEqual((self.config_dir / "tasks.json").read_bytes(), self.tasks_bytes)
        self.assertEqual(list(self.config_dir.glob("tasks.json.corrupted.*")), [])

    def test_retry_choice_recovers_when_lock_is_released(self) -> None:
        real_read = storage_mod.read_json_file
        calls = {"n": 0}

        def flaky(path, default, expected_type):  # noqa: ANN001
            calls["n"] += 1
            if calls["n"] <= 6:  # 6 次都失敗 -> 自動重試用盡 -> 詢問使用者
                raise PermissionError("locked")
            return real_read(path, default, expected_type)

        asked: list[str] = []

        def retry_once(name: str, exc: OSError) -> bool:
            asked.append(name)
            return True

        storage = ConfigStorage(self.config_dir, on_locked=retry_once)
        with patch.object(storage_mod, "read_json_file", side_effect=flaky), patch("src.storage.time.sleep"):
            loaded = storage.load_settings()
        self.assertEqual(loaded.color_scheme, "green")
        self.assertEqual(asked, ["settings.json"])
        self.assertEqual(calls["n"], 7)

    def test_default_storage_still_raises_permission_error_for_callers(self) -> None:
        storage = ConfigStorage(self.config_dir)
        with patch.object(Path, "read_text", side_effect=PermissionError("locked")), patch("src.storage.time.sleep"):
            with self.assertRaises(PermissionError):
                storage.load_tasks()
        self.assertEqual((self.config_dir / "tasks.json").read_bytes(), self.tasks_bytes)

    def test_corrupted_file_still_quarantined_not_treated_as_lock(self) -> None:
        (self.config_dir / "settings.json").write_text("{不是 json", encoding="utf-8")
        asked: list[str] = []
        storage = ConfigStorage(self.config_dir, on_locked=lambda name, exc: asked.append(name) or False)
        self.assertEqual(storage.load_settings().color_scheme, AppSettings().color_scheme)
        self.assertEqual(asked, [])
        self.assertEqual(len(list(self.config_dir.glob("settings.json.corrupted.*"))), 1)


# ---------------------------------------------------------------------------
# (3) 日誌解碼：UTF-8、GBK、Big5 都必須正確
# ---------------------------------------------------------------------------
class TestLogDecoding(unittest.TestCase):
    def test_utf8_chinese_round_trips(self) -> None:
        for text in ("錯誤：任務執行完成", "错误：任务执行完成", "Mixed 混合 ASCII 123"):
            with self.subTest(text=text):
                self.assertEqual(decode_bytes(text.encode("utf-8")), text)

    def test_gbk_simplified_round_trips(self) -> None:
        for text in ("错误：任务执行完成", "错误：无法打开配置文件", "执行失败，请重试", "游戏资讯已载入"):
            with self.subTest(text=text):
                self.assertEqual(decode_bytes(text.encode("gbk")), text)

    def test_big5_traditional_is_not_misdecoded_as_gb(self) -> None:
        for text in ("錯誤：任務執行完成", "工作視窗已載入資料", "錯誤：無法開啟設定檔", "執行失敗，請重試"):
            with self.subTest(text=text):
                self.assertEqual(decode_bytes(text.encode("cp950")), text)

    def test_ascii_and_empty(self) -> None:
        self.assertEqual(decode_bytes(b"plain ascii line"), "plain ascii line")
        self.assertEqual(decode_bytes(b""), "")


# ---------------------------------------------------------------------------
# (4) 背景執行緒不得直接操作 Tk：回呼必須經由主執行緒佇列
# ---------------------------------------------------------------------------
class TestUiDispatchQueue(unittest.TestCase):
    def setUp(self) -> None:
        drain_ui_queue(max_items=10_000)

    def test_post_from_thread_runs_only_on_drain_in_main_thread(self) -> None:
        seen: list[int] = []
        worker = threading.Thread(target=lambda: post_to_ui(lambda: seen.append(threading.get_ident())))
        worker.start()
        worker.join()
        self.assertEqual(seen, [])  # 尚未在主執行緒輪詢，不會執行
        self.assertEqual(drain_ui_queue(), 1)
        self.assertEqual(seen, [threading.get_ident()])

    def test_failing_callback_does_not_block_later_callbacks(self) -> None:
        results: list[str] = []

        def boom() -> None:
            raise RuntimeError("expected")

        post_to_ui(boom)
        post_to_ui(lambda: results.append("after"))
        with self.assertLogs("src.ui.ui_dispatch", level="ERROR"):
            drain_ui_queue()
        self.assertEqual(results, ["after"])

    def test_run_if_alive_skips_destroyed_widget(self) -> None:
        class _Widget:
            def __init__(self, alive: bool) -> None:
                self.alive = alive

            def winfo_exists(self) -> bool:
                if self.alive is None:
                    raise RuntimeError("destroyed")
                return self.alive

        calls: list[str] = []
        run_if_alive(_Widget(True), lambda: calls.append("alive"))
        run_if_alive(_Widget(False), lambda: calls.append("dead"))
        run_if_alive(_Widget(None), lambda: calls.append("error"))
        self.assertEqual(calls, ["alive"])

    def test_catalog_safe_ui_never_calls_tk_from_worker_thread(self) -> None:
        from src.ui.views.tool_hub_view import _CatalogToolMixin

        tk_calls: list[str] = []

        class _Row(_CatalogToolMixin):
            def __init__(self) -> None:
                self.ran: list[str] = []

            def winfo_exists(self) -> bool:
                tk_calls.append(f"winfo_exists@{threading.current_thread().name}")
                return True

            def after(self, *_args) -> None:  # noqa: ANN002
                tk_calls.append(f"after@{threading.current_thread().name}")

        row = _Row()
        worker = threading.Thread(
            target=lambda: row._safe_ui(lambda: row.ran.append("ui")),
            name="Worker",
        )
        worker.start()
        worker.join()
        self.assertEqual(tk_calls, [])  # 背景執行緒內沒有任何 Tk 呼叫
        drain_ui_queue()
        self.assertEqual(row.ran, ["ui"])
        self.assertEqual(tk_calls, [f"winfo_exists@{threading.current_thread().name}"])


# ---------------------------------------------------------------------------
# (5) 管理員提權：必須等提權後的實際行程結束，才回報結果並放行佇列
# ---------------------------------------------------------------------------
class _FakeElevated:
    def __init__(self, end_on_terminate: bool = True, exit_code: int = 0) -> None:
        self._done = threading.Event()
        self._end_on_terminate = end_on_terminate
        self._exit_code = exit_code
        self.pid = 4242
        self.terminate_calls = 0
        self.closed = False

    def wait(self, timeout_ms: int) -> bool:
        return self._done.wait(timeout_ms / 1000.0)

    def exit_code(self):  # noqa: ANN201
        return self._exit_code

    def terminate(self, exit_code: int = 1) -> bool:
        self.terminate_calls += 1
        if self._end_on_terminate:
            self._done.set()
        return True

    def end(self) -> None:
        self._done.set()

    def close(self) -> None:
        self.closed = True


class TestElevatedRunnerWaitsForRealExit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.exe = self.root / "admin_tool.exe"
        self.exe.write_bytes(b"")
        self.task = TaskConfig(name="提權工具", game="G", executable_path=str(self.exe), tool_type="exe", run_as_admin=True)
        self._patches = [
            patch("src.core.process_runner.is_admin", return_value=False),
            patch("src.core.process_runner._ELEVATED_POLL_MS", 5),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _runner(self, finished: list) -> ProcessRunner:  # noqa: ANN001
        return ProcessRunner(
            task=self.task,
            on_log=lambda *_a: None,
            on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out)),
            base_dir=self.root,
        )

    def test_exit_is_reported_only_after_elevated_process_ends(self) -> None:
        fake = _FakeElevated(exit_code=0)
        finished: list = []
        runner = self._runner(finished)
        with patch("src.core.process_runner.launch_elevated_process", return_value=(fake, "已透過 UAC 啟動")):
            worker = threading.Thread(target=runner._run)
            worker.start()
            time.sleep(0.1)  # 提權工具仍在執行：不得回報完成（亦即佇列不會被放行）
            self.assertEqual(finished, [])
            fake.end()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(finished, [(0, False, False)])
        self.assertTrue(fake.closed)

    def test_nonzero_exit_code_is_propagated(self) -> None:
        fake = _FakeElevated(exit_code=3)
        fake.end()
        finished: list = []
        with patch("src.core.process_runner.launch_elevated_process", return_value=(fake, "ok")):
            self._runner(finished)._run()
        self.assertEqual(finished, [(3, False, False)])

    def test_launch_failure_reports_failure_immediately(self) -> None:
        finished: list = []
        with patch(
            "src.core.process_runner.launch_elevated_process",
            return_value=(None, "存取被拒絕或使用者取消了 UAC 權限確認。"),
        ):
            self._runner(finished)._run()
        self.assertEqual(finished, [(-1, False, False)])

    def test_stop_requests_termination_but_waits_for_exit(self) -> None:
        # terminate 無效（權限不足）：行程仍在執行時不得放行佇列
        fake = _FakeElevated(end_on_terminate=False)
        finished: list = []
        runner = self._runner(finished)
        with patch("src.core.process_runner.launch_elevated_process", return_value=(fake, "ok")):
            worker = threading.Thread(target=runner._run)
            worker.start()
            time.sleep(0.05)
            runner.stop()
            time.sleep(0.1)
            self.assertEqual(fake.terminate_calls, 1)
            self.assertEqual(finished, [])
            fake.end()
            worker.join(5)
        self.assertEqual(len(finished), 1)
        self.assertTrue(finished[0][1])  # stopped_by_user

    def test_elevated_process_wait_maps_win32_results(self) -> None:
        from src.utils import win_admin

        class _FakeK32:
            def __init__(self, results: list[int]) -> None:
                self.results = results
                self.exit_value = 7

            def WaitForSingleObject(self, handle, ms):  # noqa: ANN001, ANN201
                return self.results.pop(0)

            def GetExitCodeProcess(self, handle, ptr):  # noqa: ANN001, ANN201
                ptr._obj.value = self.exit_value  # byref() 物件的實際參考
                return 1

            def CloseHandle(self, handle):  # noqa: ANN001, ANN201
                return 1

        fake = _FakeK32([win_admin._WAIT_TIMEOUT, win_admin._WAIT_OBJECT_0])
        with patch.object(win_admin, "_get_kernel32", return_value=fake):
            proc = win_admin.ElevatedProcess(handle=123)
            self.assertFalse(proc.wait(10))
            self.assertTrue(proc.wait(10))
            self.assertEqual(proc.exit_code(), 7)
            proc.close()
            proc.close()  # 重複關閉不應再次呼叫


# ---------------------------------------------------------------------------
# (6) 依賴版本範圍、start 腳本的需求雜湊重裝，以及 vendor/7zr.exe 完整性
# ---------------------------------------------------------------------------
class TestDependencyAndVendorPins(unittest.TestCase):
    def test_requirements_have_upper_bounds(self) -> None:
        lines = [ln.strip() for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 4)
        for line in lines:
            with self.subTest(requirement=line):
                self.assertRegex(line, r">=\d+(\.\d+)*,<\d+$")

    def test_start_scripts_reinstall_when_requirements_hash_changes(self) -> None:
        for name in ("start.bat", "start_admin.bat"):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                self.assertIn("Get-FileHash -Algorithm SHA256", text)
                self.assertIn("requirements.sha256", text)
                self.assertRegex(text, r'if "%INSTALLED_HASH%"=="%REQ_HASH%" goto :launch')
                self.assertIn("pip install -r requirements.txt", text)

    def test_vendor_7zr_matches_recorded_sha256(self) -> None:
        recorded = (ROOT / "vendor" / "7zr.exe.sha256").read_text(encoding="ascii").split()[0]
        actual = hashlib.sha256((ROOT / "vendor" / "7zr.exe").read_bytes()).hexdigest().upper()
        self.assertEqual(actual, recorded)
        readme = (ROOT / "vendor" / "README.md").read_text(encoding="utf-8")
        self.assertIn(recorded, readme)
        self.assertIn("https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe", readme)


if __name__ == "__main__":
    unittest.main()
