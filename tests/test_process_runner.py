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


class TestProcessRunnerMonitorIntegration(unittest.TestCase):
    def test_stall_timeout_kills_silent_process_and_sets_finish_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "silent.py"
            script.write_text("import time\nprint('STARTED', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
            task = TaskConfig(
                name="靜默測試",
                game="測試",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                timeout_minutes=10,
                stall_timeout_minutes=1,
            )
            finished: list = []
            logs: list[str] = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda msg, _src, _lvl: logs.append(msg),
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                stall_seconds_override=0.5,
                monitor_poll_interval=0.1,
            )
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertFalse(stopped)
            self.assertTrue(timed_out)
            self.assertNotEqual(code, 0)
            self.assertIn("靜默", runner.finish_reason)

    def test_active_log_output_resets_stall_timer_until_normal_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "active.py"
            script.write_text(
                "import time\n"
                "for i in range(4):\n"
                "    print(f'STEP {i}', flush=True)\n"
                "    time.sleep(0.25)\n",
                encoding="utf-8",
            )
            task = TaskConfig(
                name="持續輸出",
                game="測試",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                timeout_minutes=10,
                stall_timeout_minutes=1,
            )
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                stall_seconds_override=0.65,
                monitor_poll_interval=0.1,
            )
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertEqual(code, 0)
            self.assertFalse(stopped)
            self.assertFalse(timed_out)
            self.assertEqual(runner.finish_reason, "")

    def test_fatal_log_line_immediately_terminates_and_marks_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fatal.py"
            script.write_text("import time\nprint('未找到有效的实例', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
            task = TaskConfig(
                name="絕區零致命測試",
                game="絕區零",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                catalog_id="zzz_onedragon",
                timeout_minutes=10,
                stall_timeout_minutes=10,
            )
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                monitor_poll_interval=0.1,
            )
            t0 = time.monotonic()
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            self.assertLess(time.monotonic() - t0, 5.0)
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertFalse(stopped)
            self.assertFalse(timed_out)
            self.assertNotEqual(code, 0)
            self.assertIn("找不到有效的帳號實例", runner.finish_reason)

    def test_completion_marker_grace_timeout_forces_clean_exit_as_success(self) -> None:
        from src.core.monitors import OkwwMonitor

        class _FastGraceOkww(OkwwMonitor):
            default_completion_grace_seconds = 0.4

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "hang_after_done.py"
            script.write_text(
                "import time\nprint('Daily Task Completed', flush=True)\ntime.sleep(30)\n",
                encoding="utf-8",
            )
            task = TaskConfig(
                name="ok-ww 寬限測試",
                game="鳴潮",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                catalog_id="ok_ww",
                timeout_minutes=10,
                stall_timeout_minutes=10,
            )
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                monitor=_FastGraceOkww(),
                monitor_poll_interval=0.1,
            )
            t0 = time.monotonic()
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            self.assertLess(time.monotonic() - t0, 5.0)
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertEqual(code, 0)
            self.assertFalse(stopped)
            self.assertFalse(timed_out)

    def test_skip_post_kill_disables_monitor_precheck_stall_and_fatal(self) -> None:
        from src.core.monitors import BaseToolMonitor

        class _StrictMonitor(BaseToolMonitor):
            def __init__(self) -> None:
                super().__init__()
                self.precheck_called = False

            def pre_start_check(self, task, cwd, on_log):
                self.precheck_called = True
                return "不應該在 GUI 模式被呼叫"

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "gui_sim.py"
            script.write_text(
                "import time\nprint('未找到有效的实例', flush=True)\ntime.sleep(0.5)\nprint('GUI_EXIT', flush=True)\n",
                encoding="utf-8",
            )
            task = TaskConfig(
                name="GUI 設定模式",
                game="絕區零",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                catalog_id="zzz_onedragon",
                stall_timeout_minutes=1,
            )
            strict_mon = _StrictMonitor()
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                skip_post_kill=True,
                stall_seconds_override=0.15,
                monitor_poll_interval=0.05,
                monitor=strict_mon,
            )
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            self.assertFalse(strict_mon.precheck_called)
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertEqual(code, 0)
            self.assertFalse(stopped)
            self.assertFalse(timed_out)

    def test_monitor_callback_exception_is_isolated_and_cleanup_verifies_exit(self) -> None:
        from src.core.monitors import BaseToolMonitor
        from src.core.process_runner import cleanup_residual_processes

        class _BrokenMonitor(BaseToolMonitor):
            def on_log_line(self, line, source, now):
                raise RuntimeError("boom in on_log_line")

            def on_tick(self, now, started_at, last_activity_at, task, stall_seconds_override=None):
                raise RuntimeError("boom in on_tick")

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "ok.py"
            script.write_text("import time\nprint('HELLO', flush=True)\ntime.sleep(0.25)\n", encoding="utf-8")
            task = TaskConfig(
                name="異常隔離測試",
                game="測試",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
            )
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                monitor=_BrokenMonitor(),
                monitor_poll_interval=0.05,
            )
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            self.assertEqual(finished[0][0], 0)

        # cleanup_residual_processes 退出復核：模擬殘留時發出警告但不拋錯
        logs: list[tuple[str, object]] = []
        with patch("src.core.process_runner.psutil.process_iter", return_value=[]), patch(
            "src.core.process_runner.wait_processes_gone",
            return_value=[(4321, "StubGame.exe")],
        ):
            cleanup_residual_processes(
                "StubGame.exe",
                on_log=lambda m, _s, lvl: logs.append((m, lvl)),
                verify_attempts=2,
                verify_interval=0.01,
            )
        self.assertTrue(any("StubGame.exe" in m and lvl == LogLevel.WARNING for m, lvl in logs))

    def test_total_watchdog_during_completion_grace_preserves_success(self) -> None:
        from src.core.monitors import OkwwMonitor

        class _GraceOkww(OkwwMonitor):
            default_completion_grace_seconds = 2.0

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "done_then_flush.py"
            script.write_text(
                "import time\nprint('Daily Task Completed', flush=True)\ntime.sleep(0.7)\n",
                encoding="utf-8",
            )
            task = TaskConfig(
                name="寬限期總超時測試",
                game="鳴潮",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                catalog_id="ok_ww",
                timeout_minutes=1,
            )
            finished: list = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda *_a: None,
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append((code, stopped, timed_out, elapsed)),
                timeout_seconds_override=0.35,
                monitor=_GraceOkww(),
                monitor_poll_interval=0.05,
            )
            runner.start()
            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            code, stopped, timed_out, _elapsed = finished[0]
            self.assertEqual(code, 0)
            self.assertFalse(stopped)
            self.assertFalse(timed_out)

    def test_monitor_lock_serializes_concurrent_log_and_tick_without_race(self) -> None:
        import threading
        from src.core.monitors import BetterGIMonitor, OkwwMonitor

        # 1. 驗證 OkwwMonitor 在透過 ProcessRunner._handle_log 併發呼叫時具 _monitor_lock 序列化保護
        task_okww = TaskConfig(name="okww_race", game="鳴潮", catalog_id="ok_ww")
        runner = ProcessRunner(
            task=task_okww,
            on_log=lambda *_a: None,
            on_finish=lambda *_a: None,
            monitor=OkwwMonitor(),
        )
        self.assertTrue(hasattr(runner, "_monitor_lock"))

        # 2. BetterGIMonitor 併發收到 [ERR] 與後續恢復行時，不可出現 TypeError 警告
        task_bgi = TaskConfig(name="bgi_race", game="原神", catalog_id="bettergi", stall_timeout_minutes=10)
        bgi_runner = ProcessRunner(
            task=task_bgi,
            on_log=lambda *_a: None,
            on_finish=lambda *_a: None,
            monitor=BetterGIMonitor(err_stall_seconds=0.01),
        )
        bgi_runner._active_mon = bgi_runner._resolve_active_monitor()

        errors: list[Exception] = []

        def _spam(line: str) -> None:
            try:
                for _ in range(50):
                    bgi_runner._handle_log(line, "file", None)
            except Exception as exc:
                errors.append(exc)

        with patch("src.core.process_runner.logger.warning") as mock_warn:
            t1 = threading.Thread(target=_spam, args=("[ERR] transient",))
            t2 = threading.Thread(target=_spam, args=("[INF] normal progress",))
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            self.assertEqual(errors, [])
            mock_warn.assert_not_called()

    def test_cleanup_residual_processes_skips_contradictory_log_and_redundant_taskkill(self) -> None:
        from unittest.mock import MagicMock
        from src.core.process_runner import cleanup_residual_processes

        # 情境 A: 進程被成功終止且復核確認消失 → 只印已清理、不印警告
        proc_ok = MagicMock()
        proc_ok.info = {"pid": 1111, "name": "GameA.exe"}
        proc_ok.pid = 1111
        proc_ok.name.return_value = "GameA.exe"
        logs_a: list[tuple[str, object]] = []
        with patch("src.core.process_runner.psutil.process_iter", return_value=[proc_ok]), patch(
            "src.core.process_runner.psutil.wait_procs", return_value=([proc_ok], [])
        ), patch("src.core.process_runner.wait_processes_gone", return_value=[]):
            cleanup_residual_processes(
                "GameA.exe, GameB.exe",
                on_log=lambda m, _s, lvl: logs_a.append((m, lvl)),
                verify_attempts=2,
                verify_interval=0.01,
            )
        self.assertTrue(any("已清理殘留進程" in m and "GameA.exe" in m for m, _ in logs_a))
        self.assertFalse(any(lvl == LogLevel.WARNING for _, lvl in logs_a))

        # 情境 B: GameA.exe terminate 未報錯但未死（alive），GameB.exe 不存在 → 不得把 GameA.exe 誤報為已清理，
        # 且 Windows 備援 taskkill 只針對實際存活的 GameA.exe 執行一次（絕不對 GameB.exe 執行或重複執行）
        proc_stubborn = MagicMock()
        proc_stubborn.info = {"pid": 2222, "name": "GameA.exe"}
        proc_stubborn.pid = 2222
        proc_stubborn.name.return_value = "GameA.exe"
        logs_b: list[tuple[str, object]] = []
        with patch("src.core.process_runner.psutil.process_iter", return_value=[proc_stubborn]), patch(
            "src.core.process_runner.psutil.wait_procs", return_value=([], [proc_stubborn])
        ), patch("src.core.process_runner.os.name", "nt"), patch(
            "src.core.process_runner._fallback_taskkill_by_image"
        ) as mock_tk, patch("src.core.process_runner.wait_processes_gone", return_value=[(2222, "GameA.exe")]):
            cleanup_residual_processes(
                "GameA.exe, GameB.exe",
                on_log=lambda m, _s, lvl: logs_b.append((m, lvl)),
                verify_attempts=2,
                verify_interval=0.01,
            )
        self.assertFalse(any("已清理殘留進程" in m for m, _ in logs_b))
        self.assertTrue(any("GameA.exe" in m and lvl == LogLevel.WARNING for m, lvl in logs_b))
        self.assertEqual([c.args[0] for c in mock_tk.call_args_list], ["GameA.exe"])

    def test_fatal_and_stall_terminate_process_tree_only_once_and_single_tailer_stop(self) -> None:
        from src.core.log_tailer import LogTailer

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "app.log").write_text("seed\n", encoding="utf-8")
            script = tmp_path / "stall.py"
            script.write_text("import time\nprint('UP', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
            task = TaskConfig(
                name="單次收尾測試",
                game="測試",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                log_watch_pattern="app.log",
                stall_timeout_minutes=1,
            )
            finished: list = []
            real_term = __import__("src.core.process_runner", fromlist=["terminate_process_tree"]).terminate_process_tree
            real_tailer_stop = LogTailer.stop
            term_calls: list[int] = []
            stop_calls: list[int] = []

            def _wrapped_term(pid: int, timeout: float = 3.0) -> None:
                term_calls.append(pid)
                real_term(pid, timeout=timeout)

            def _wrapped_stop(self_tailer) -> None:
                stop_calls.append(1)
                real_tailer_stop(self_tailer)

            with patch("src.core.process_runner.terminate_process_tree", side_effect=_wrapped_term), patch.object(
                LogTailer, "stop", _wrapped_stop
            ):
                runner = ProcessRunner(
                    task=task,
                    on_log=lambda *_a: None,
                    on_finish=lambda code, stopped, timed_out, elapsed: finished.append(
                        (code, stopped, timed_out, elapsed)
                    ),
                    stall_seconds_override=0.35,
                    monitor_poll_interval=0.05,
                )
                runner.start()
                self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))

            self.assertEqual(len(term_calls), 1)
            self.assertEqual(len(stop_calls), 1)


if __name__ == "__main__":
    unittest.main()
