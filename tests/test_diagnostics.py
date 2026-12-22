"""測試應用程式診斷日誌、未捕捉例外接管與單一實例鎖。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from src.core.notifier import Notifier
from src.core.scheduler import SchedulerEngine
from src.core.task_manager import TaskManager
from src.models import AppSettings, TaskConfig, TaskStatus
from src.storage import ConfigStorage
from src.utils.logging_setup import (
    LOG_BACKUP_COUNT,
    LOG_FILENAME,
    LOG_MAX_BYTES,
    install_exception_hooks,
    setup_logging,
    shutdown_logging,
)
from src.utils.single_instance import SingleInstance, mutex_name_for


def _flush_handlers() -> None:
    for handler in logging.getLogger("src").handlers:
        handler.flush()


class TestFileLogging(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.log_dir = Path(self._tmp.name) / "logs"
        self._orig_excepthook = sys.excepthook
        self._orig_thread_hook = threading.excepthook
        threading.excepthook = lambda _args: None  # 避免測試輸出被假例外洗版

    def tearDown(self) -> None:
        shutdown_logging()
        sys.excepthook = self._orig_excepthook
        threading.excepthook = self._orig_thread_hook
        self._tmp.cleanup()

    def test_setup_writes_rotating_file_and_is_idempotent(self) -> None:
        log_path = setup_logging(self.log_dir)
        self.assertEqual(log_path, self.log_dir / LOG_FILENAME)
        setup_logging(self.log_dir)  # 重複呼叫不可疊加 handler，否則每行會重複寫入

        logging.getLogger("src.core.demo").info("hello 診斷日誌")
        _flush_handlers()

        text = log_path.read_text(encoding="utf-8")
        self.assertEqual(text.count("hello 診斷日誌"), 1)
        self.assertIn("INFO", text)
        handlers = [h for h in logging.getLogger("src").handlers if getattr(h, "_nexora_file_handler", False)]
        self.assertEqual(len(handlers), 1)
        self.assertEqual(handlers[0].maxBytes, LOG_MAX_BYTES)  # type: ignore[attr-defined]
        self.assertEqual(handlers[0].backupCount, LOG_BACKUP_COUNT)  # type: ignore[attr-defined]

    def test_unwritable_log_dir_does_not_raise(self) -> None:
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("a file, not a directory", encoding="utf-8")
        self.assertIsNone(setup_logging(blocker / "logs"))

    def test_background_thread_exception_is_logged(self) -> None:
        log_path = setup_logging(self.log_dir)
        assert log_path is not None
        install_exception_hooks()

        def _boom() -> None:
            raise ValueError("背景執行緒爆炸")

        thread = threading.Thread(target=_boom, name="BoomThread")
        thread.start()
        thread.join()
        _flush_handlers()

        text = log_path.read_text(encoding="utf-8")
        self.assertIn("未捕捉的例外", text)
        self.assertIn("BoomThread", text)
        self.assertIn("背景執行緒爆炸", text)
        self.assertIn("Traceback", text)

    def test_main_thread_exception_is_logged_and_passed_on(self) -> None:
        log_path = setup_logging(self.log_dir)
        assert log_path is not None
        passed: list[type] = []
        sys.excepthook = lambda exc_type, _exc, _tb: passed.append(exc_type)
        install_exception_hooks()

        try:
            raise RuntimeError("主執行緒爆炸")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
        _flush_handlers()

        self.assertIn("主執行緒爆炸", log_path.read_text(encoding="utf-8"))
        self.assertEqual(passed, [RuntimeError])  # 原本的處理（stderr 輸出）仍會執行

    def test_corrupted_settings_file_is_logged(self) -> None:
        log_path = setup_logging(self.log_dir)
        assert log_path is not None
        storage = ConfigStorage(Path(self._tmp.name) / "config")
        storage.settings_path.write_text("{ not json", encoding="utf-8")
        storage.load_settings()
        _flush_handlers()
        text = log_path.read_text(encoding="utf-8")
        self.assertIn("settings.json", text)
        self.assertIn("毀損", text)

    def test_scheduler_loop_error_is_logged_once_per_burst(self) -> None:
        root = Path(self._tmp.name) / "hub"
        root.mkdir()
        storage = ConfigStorage(root / "config")
        engine = SchedulerEngine(storage, TaskManager(storage, AppSettings(), project_root=root))
        with self.assertLogs("src.core.scheduler", level="ERROR") as captured:
            for _ in range(5):
                engine._log_loop_error(RuntimeError("磁碟已滿"))
            engine._log_loop_error(RuntimeError("另一種錯誤"))
        self.assertEqual(len(captured.records), 2)

    def test_notifier_logs_result_without_leaking_secrets(self) -> None:
        settings = AppSettings(discord_webhook_url="https://discord.example/api/webhooks/SECRET-TOKEN")
        settings.notify_on_failure = True
        task = TaskConfig(name="測試任務", game="原神", tool_type="exe", executable_path="x.exe")
        with patch("src.core.notifier.send_discord_webhook", return_value=(False, "Discord 發送失敗（HTTP 404）。")):
            with self.assertLogs("src.core.notifier", level="INFO") as captured:
                Notifier(settings).notify_task_result_async(task, TaskStatus.FAILED, 1, 3.0)
                for thread in threading.enumerate():
                    if thread.name.startswith("Notify-"):
                        thread.join(timeout=5)
        joined = "\n".join(r.getMessage() for r in captured.records)
        self.assertIn("HTTP 404", joined)
        self.assertNotIn("SECRET-TOKEN", joined)


@unittest.skipUnless(os.name == "nt", "單一實例鎖使用 Windows 具名 Mutex")
class TestSingleInstance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root_a = Path(self._tmp.name) / "a"
        self.root_b = Path(self._tmp.name) / "b"
        self.root_a.mkdir()
        self.root_b.mkdir()
        self._held: list[SingleInstance] = []

    def tearDown(self) -> None:
        for inst in self._held:
            inst.release()
        self._tmp.cleanup()

    def _new(self, root: Path, **kwargs) -> SingleInstance:
        inst = SingleInstance(root, **kwargs)
        self._held.append(inst)
        return inst

    def test_second_instance_in_same_folder_is_rejected_until_release(self) -> None:
        first = self._new(self.root_a)
        second = self._new(self.root_a)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())

    def test_different_folders_can_coexist(self) -> None:
        self.assertTrue(self._new(self.root_a).acquire())
        self.assertTrue(self._new(self.root_b).acquire())

    def test_mutex_name_depends_on_folder_not_case(self) -> None:
        self.assertEqual(mutex_name_for(self.root_a), mutex_name_for(Path(str(self.root_a).upper())))
        self.assertNotEqual(mutex_name_for(self.root_a), mutex_name_for(self.root_b))
        self.assertTrue(mutex_name_for(self.root_a).startswith("Local\\Nexora_"))

    def test_pid_file_written_on_acquire(self) -> None:
        pid_file = self.root_a / "config" / ".instance.pid"
        self.assertTrue(self._new(self.root_a, pid_file=pid_file).acquire())
        self.assertEqual(pid_file.read_text(encoding="utf-8"), str(os.getpid()))

    def test_focus_without_window_returns_false(self) -> None:
        pid_file = self.root_a / "config" / ".instance.pid"
        inst = self._new(self.root_a, pid_file=pid_file)
        inst.acquire()
        self.assertFalse(inst.focus_existing())  # 本行程沒有 "Nexora " 開頭的可見視窗

    def test_release_removes_pid_file_and_win32_ctypes_declare_64bit_types(self) -> None:
        import ctypes
        from ctypes import wintypes

        from src.ui import icons
        from src.utils import single_instance, win_admin

        pid_file = self.root_a / "config" / ".instance.pid"
        inst = self._new(self.root_a, pid_file=pid_file)
        self.assertTrue(inst.acquire())
        self.assertTrue(pid_file.exists())
        inst.release()
        self.assertFalse(pid_file.exists())

        shell32 = win_admin._get_shell32()
        self.assertEqual(shell32.ShellExecuteW.restype, ctypes.c_void_p)
        self.assertIsNotNone(shell32.ShellExecuteW.argtypes)

        k32 = single_instance._get_kernel32()
        u32 = single_instance._get_user32()
        self.assertEqual(k32.CreateMutexW.restype, wintypes.HANDLE)
        self.assertEqual(u32.SetForegroundWindow.argtypes, [wintypes.HWND])
        self.assertEqual(u32.IsIconic.argtypes, [wintypes.HWND])

        iu32, igdi32, ishell32 = icons._get_win32_icon_dlls()
        self.assertEqual(iu32.GetDC.restype, wintypes.HDC)
        self.assertIsNotNone(igdi32.GetDIBits.argtypes)
        self.assertIsNotNone(ishell32.ExtractIconExW.argtypes)


if __name__ == "__main__":
    unittest.main()
