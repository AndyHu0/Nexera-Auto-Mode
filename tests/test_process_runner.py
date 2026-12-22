"""測試子進程執行、stdout 日誌層級辨識、進程樹中止與串行防衝突佇列。"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import psutil

from src.core.process_runner import ProcessRunner, build_command, split_arguments
from src.core.task_manager import TaskManager
from src.models import AppSettings, LogLevel, TaskConfig, TaskStatus
from src.storage import ConfigStorage


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class TestProcessRunnerAndTaskManager(unittest.TestCase):
    def test_split_arguments_and_build_command(self) -> None:
        self.assertEqual(split_arguments('--startOneDragon --profile "日常 1"'), ["--startOneDragon", "--profile", "日常 1"])
        task = TaskConfig(
            name="TestPy",
            tool_type="python",
            executable_path=r"C:\scripts\run.py",
            arguments="--mode fast",
            python_interpreter=r"C:\venv\python.exe",
        )
        self.assertEqual(
            build_command(task),
            [r"C:\venv\python.exe", "-u", r"C:\scripts\run.py", "--mode", "fast"],
        )

        # PyInstaller frozen 模式下未指定直譯器時不可誤用自身 .exe
        task_default_py = TaskConfig(
            name="FrozenPy",
            tool_type="python",
            executable_path=r"C:\scripts\run.py",
        )
        with patch.object(sys, "frozen", True, create=True), patch("shutil.which", return_value=r"C:\Python\python.exe"):
            self.assertEqual(build_command(task_default_py), [r"C:\Python\python.exe", "-u", r"C:\scripts\run.py"])

    def test_stdout_capture_log_levels_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "demo_ok.py"
            script.write_text(
                "print('開始執行每日任務')\n"
                "print('WARNING: 連線稍慢，準備重試')\n"
                "print('ERROR: 範例錯誤訊息')\n"
                "print('任務完成 SUCCESS')\n",
                encoding="utf-8",
            )

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True))
            task = mgr.add_task(
                TaskConfig(
                    name="示範腳本",
                    game="測試遊戲",
                    tool_type="python",
                    executable_path=str(script),
                    python_interpreter=sys.executable,
                )
            )

            ok, _ = mgr.start_task(task.id)
            self.assertTrue(ok)
            self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.SUCCESS))

            logs = mgr.get_logs(task.id)
            levels = {entry.level for entry in logs}
            self.assertIn(LogLevel.INFO, levels)
            self.assertIn(LogLevel.WARNING, levels)
            self.assertIn(LogLevel.ERROR, levels)
            self.assertIn(LogLevel.SUCCESS, levels)

            exported = mgr.export_logs(task.id, tmp_path / "logs")
            self.assertTrue(exported.exists())
            content = exported.read_text(encoding="utf-8")
            self.assertIn("開始執行每日任務", content)
            self.assertIn("範例錯誤訊息", content)

    def test_nonzero_exit_code_marks_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "demo_fail.py"
            script.write_text("import sys\nprint('ERROR: 模擬失敗')\nsys.exit(2)\n", encoding="utf-8")

            mgr = TaskManager(ConfigStorage(tmp_path / "config"), AppSettings())
            task = mgr.add_task(
                TaskConfig(
                    name="失敗腳本",
                    game="測試遊戲",
                    tool_type="python",
                    executable_path=str(script),
                    python_interpreter=sys.executable,
                )
            )
            mgr.start_task(task.id)
            self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.FAILED))
            self.assertEqual(mgr.get_task(task.id).last_exit_code, 2)  # type: ignore[union-attr]

    def test_stop_task_terminates_entire_process_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            child_pid_file = tmp_path / "child.pid"
            script = tmp_path / "spawn_child.py"
            script.write_text(
                "import subprocess, sys, time\n"
                "from pathlib import Path\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"Path({str(child_pid_file)!r}).write_text(str(child.pid), encoding='utf-8')\n"
                "print('CHILD_STARTED', flush=True)\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )

            mgr = TaskManager(ConfigStorage(tmp_path / "config"), AppSettings())
            task = mgr.add_task(
                TaskConfig(
                    name="子進程測試",
                    game="測試遊戲",
                    tool_type="python",
                    executable_path=str(script),
                    python_interpreter=sys.executable,
                )
            )
            mgr.start_task(task.id)
            self.assertTrue(_wait_until(lambda: child_pid_file.exists(), timeout=6.0))
            child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(psutil.pid_exists(child_pid))

            self.assertTrue(mgr.stop_task(task.id))
            self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.STOPPED, timeout=8.0))
            self.assertTrue(_wait_until(lambda: not psutil.pid_exists(child_pid), timeout=4.0))

    def test_serial_execution_queue_runs_second_after_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            order_file = tmp_path / "order.txt"
            script1 = tmp_path / "t1.py"
            script2 = tmp_path / "t2.py"

            script1.write_text(
                "import time\nfrom pathlib import Path\n"
                f"p = Path({str(order_file)!r})\n"
                "with p.open('a', encoding='utf-8') as f: f.write('1-start\\n')\n"
                "time.sleep(0.4)\n"
                "with p.open('a', encoding='utf-8') as f: f.write('1-end\\n')\n",
                encoding="utf-8",
            )
            script2.write_text(
                "from pathlib import Path\n"
                f"p = Path({str(order_file)!r})\n"
                "with p.open('a', encoding='utf-8') as f: f.write('2-start\\n2-end\\n')\n",
                encoding="utf-8",
            )

            mgr = TaskManager(ConfigStorage(tmp_path / "config"), AppSettings(serialize_execution=True))
            t1 = mgr.add_task(
                TaskConfig(name="任務一", game="測試", tool_type="python", executable_path=str(script1), python_interpreter=sys.executable)
            )
            t2 = mgr.add_task(
                TaskConfig(name="任務二", game="測試", tool_type="python", executable_path=str(script2), python_interpreter=sys.executable)
            )

            mgr.start_task(t1.id)
            mgr.start_task(t2.id)
            self.assertEqual(mgr.get_status(t2.id), TaskStatus.QUEUED)

            self.assertTrue(
                _wait_until(
                    lambda: mgr.get_status(t1.id) == TaskStatus.SUCCESS and mgr.get_status(t2.id) == TaskStatus.SUCCESS,
                    timeout=8.0,
                )
            )
            lines = order_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines, ["1-start", "1-end", "2-start", "2-end"])


class TestRunnerRobustness(unittest.TestCase):
    def _make_runner(self, script: Path, finished: list) -> ProcessRunner:
        task = TaskConfig(
            name="Robust",
            game="測試",
            tool_type="python",
            executable_path=str(script),
            python_interpreter=sys.executable,
        )
        return ProcessRunner(
            task,
            on_log=lambda *_a, **_k: None,
            on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out)),
        )

    def test_stop_requested_before_pid_is_available_still_kills_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "sleepy.py"
            script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
            finished: list = []
            runner = self._make_runner(script, finished)
            runner.stop()  # PID 尚未取得時就要求停止
            t0 = time.time()
            with patch("src.core.process_runner.subprocess.Popen") as mock_popen:
                runner.start()
                self.assertTrue(_wait_until(lambda: bool(finished), timeout=5.0))
                mock_popen.assert_not_called()
            self.assertLess(time.time() - t0, 5.0)
            self.assertTrue(finished[0][1])  # stopped flag

    def test_watchdog_callback_is_ignored_after_process_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "quick.py"
            script.write_text("print('done', flush=True)\n", encoding="utf-8")
            finished: list = []
            runner = self._make_runner(script, finished)
            runner.start()
            self.assertTrue(_wait_until(lambda: bool(finished), timeout=6.0))
            self.assertEqual(finished[0], (0, False, False))
            # 進程已結束後即使 watchdog 回呼延遲到達也不得改寫 _timed_out
            with patch("src.core.process_runner.terminate_process_tree") as mock_kill:
                runner._on_watchdog_timeout("1 秒")
                mock_kill.assert_not_called()
            self.assertFalse(runner._timed_out)

    def test_grandchild_holding_pipe_does_not_block_finish(self) -> None:
        # 孫進程仍在執行時會佔用工作目錄，Windows 無法立即刪除暫存目錄，故忽略清理錯誤。
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            script = Path(tmp) / "spawner.py"
            script.write_text(
                "import subprocess, sys\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(2.5)'])\n"
                "print('parent-done', flush=True)\n",
                encoding="utf-8",
            )
            finished: list = []
            runner = self._make_runner(script, finished)
            t0 = time.time()
            runner.start()
            self.assertTrue(_wait_until(lambda: bool(finished), timeout=4.5))
            self.assertLess(time.time() - t0, 4.5)
            self.assertEqual(finished[0][0], 0)
            # 孫進程結束後，_pump_stdout 的 finally 必須確實關閉 proc.stdout（不殘留 ResourceWarning）
            self.assertTrue(
                _wait_until(lambda: runner._proc is not None and runner._proc.stdout is not None and runner._proc.stdout.closed, timeout=5.0)
            )

    def test_stop_all_with_wait_returns_after_process_tree_is_gone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "long.py"
            script.write_text("import time\nprint('up', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
            mgr = TaskManager(ConfigStorage(tmp_path / "config"), AppSettings())
            task = mgr.add_task(
                TaskConfig(name="長任務", game="測試", tool_type="python", executable_path=str(script), python_interpreter=sys.executable)
            )
            mgr.start_task(task.id)
            self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.RUNNING))
            self.assertTrue(_wait_until(lambda: any(e.message == "up" for e in mgr.get_logs(task.id)), timeout=8.0))
            pid = mgr._runners[task.id].pid
            self.assertIsNotNone(pid)
            self.assertTrue(mgr.stop_all(wait_timeout=10.0))
            self.assertFalse(psutil.pid_exists(pid) and psutil.Process(pid).is_running())


if __name__ == "__main__":
    unittest.main()
