"""測試 Watchdog 超時強制中止、跨遊戲冷卻等待與 Discord/Telegram 通知邏輯。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from src.core.notifier import Notifier, send_discord_webhook, send_telegram_message
from src.core.process_runner import ProcessRunner
from src.core.task_manager import TaskManager
from src.models import AppSettings, TaskConfig, TaskStatus
from src.storage import ConfigStorage


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class TestWatchdogCooldownAndNotifier(unittest.TestCase):
    def test_watchdog_kills_hanging_task_and_marks_timed_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "hang.py"
            script.write_text("import time\nprint('START', flush=True)\ntime.sleep(30)\n", encoding="utf-8")

            task = TaskConfig(
                name="卡死模擬",
                game="測試",
                tool_type="python",
                executable_path=str(script),
                python_interpreter=sys.executable,
                timeout_minutes=1,
            )

            finished: list[tuple] = []
            logs: list[str] = []
            runner = ProcessRunner(
                task=task,
                on_log=lambda msg, _src, _lvl: logs.append(msg),
                on_finish=lambda code, stopped, timed_out, elapsed: finished.append(
                    (code, stopped, timed_out, elapsed)
                ),
                timeout_seconds_override=0.6,
            )
            runner.start()

            self.assertTrue(_wait_until(lambda: len(finished) == 1, timeout=6.0))
            code, stopped, timed_out, elapsed = finished[0]
            self.assertFalse(stopped)
            self.assertTrue(timed_out)
            self.assertGreaterEqual(elapsed, 0.5)
            self.assertTrue(any("Watchdog" in line for line in logs))

    def test_queue_cooldown_delays_next_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ts_file = tmp_path / "timestamps.txt"
            s1 = tmp_path / "s1.py"
            s2 = tmp_path / "s2.py"
            s1.write_text(f"import time; open({str(ts_file)!r}, 'a').write(f'1:{{time.monotonic()}}\\n')\n", encoding="utf-8")
            s2.write_text(f"import time; open({str(ts_file)!r}, 'a').write(f'2:{{time.monotonic()}}\\n')\n", encoding="utf-8")

            mgr = TaskManager(
                ConfigStorage(tmp_path / "config"),
                AppSettings(serialize_execution=True, cooldown_seconds=1),
                project_root=tmp_path,
            )
            t1 = mgr.add_task(
                TaskConfig(name="T1", game="G", tool_type="python", executable_path=str(s1), python_interpreter=sys.executable)
            )
            t2 = mgr.add_task(
                TaskConfig(name="T2", game="G", tool_type="python", executable_path=str(s2), python_interpreter=sys.executable)
            )

            mgr.enqueue_tasks([t1.id, t2.id], reason="冷卻測試")
            self.assertTrue(
                _wait_until(
                    lambda: mgr.get_status(t1.id) == TaskStatus.SUCCESS and mgr.get_status(t2.id) == TaskStatus.SUCCESS,
                    timeout=8.0,
                )
            )
            lines = ts_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            t1_at = float(lines[0].split(":")[1])
            t2_at = float(lines[1].split(":")[1])
            self.assertGreaterEqual(t2_at - t1_at, 0.9)

    def test_discord_and_telegram_notifier_payloads(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status = 204
        fake_resp.read.return_value = json.dumps({"ok": True}).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp

        with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
            ok_dc, _ = send_discord_webhook("https://discord.com/api/webhooks/test", "Title", "Body")
            self.assertTrue(ok_dc)
            ok_tg, _ = send_telegram_message("123:token", "456", "Hello")
            self.assertTrue(ok_tg)
            self.assertEqual(mock_open.call_count, 2)

        notifier = Notifier(
            AppSettings(
                discord_webhook_url="https://discord.com/api/webhooks/test",
                notify_on_success=False,
                notify_on_failure=True,
            )
        )
        self.assertFalse(notifier.should_notify(TaskStatus.SUCCESS))
        self.assertTrue(notifier.should_notify(TaskStatus.FAILED))
        self.assertTrue(notifier.should_notify(TaskStatus.TIMEOUT))

    def test_notifier_validates_urls_tokens_and_redacts_secrets_in_errors(self) -> None:
        import urllib.error

        with patch("urllib.request.urlopen") as mock_open:
            for bad_url in (
                "http://discord.com/api/webhooks/1/secret",
                "file:///C:/Windows/win.ini",
                "ftp://example.com/hook",
                "https://discord.com/api/webhooks/1/has space",
            ):
                ok, msg = send_discord_webhook(bad_url, "T", "B")
                self.assertFalse(ok, msg=bad_url)
                self.assertNotIn("secret", msg)

            for bad_tok in ("not-a-token", "123:abc/inject", "123:abc?x=1", "123:abc def"):
                ok, msg = send_telegram_message(bad_tok, "456", "Hi")
                self.assertFalse(ok, msg=bad_tok)
                self.assertNotIn("inject", msg)
            mock_open.assert_not_called()

        # 若底層例外夾帶完整 URL / bot token，回傳訊息不得洩漏任何機密
        secret_hook = "https://discord.com/api/webhooks/999/SUPER_SECRET_HOOK"
        with patch(
            "urllib.request.urlopen",
            side_effect=RuntimeError(f"failed calling {secret_hook}"),
        ):
            ok, msg = send_discord_webhook(secret_hook, "T", "B")
            self.assertFalse(ok)
            self.assertNotIn("SUPER_SECRET_HOOK", msg)

        secret_tok = "123456:SUPER_SECRET_BOT_TOKEN"
        with patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError(f"boom https://api.telegram.org/bot{secret_tok}/sendMessage"),
        ):
            ok, msg = send_telegram_message(secret_tok, "456", "Hi")
            self.assertFalse(ok)
            self.assertNotIn("SUPER_SECRET_BOT_TOKEN", msg)

    def test_skip_post_kill_prevents_cleanup_in_gui_settings_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "quick.py"
            script.write_text("print('DONE', flush=True)\n", encoding="utf-8")

            mgr = TaskManager(
                ConfigStorage(tmp_path / "config"),
                AppSettings(serialize_execution=True, cooldown_seconds=0),
                project_root=tmp_path,
            )
            task = mgr.add_task(
                TaskConfig(
                    name="三月七測試",
                    game="崩壞：星穹鐵道",
                    tool_type="python",
                    executable_path=str(script),
                    python_interpreter=sys.executable,
                    post_kill_processes="StarRail.exe, March7th Assistant.exe",
                )
            )

            with patch("src.core.process_runner.cleanup_residual_processes") as mock_clean:
                ok, _ = mgr.start_task(task.id, skip_post_kill=True)
                self.assertTrue(ok)
                self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.SUCCESS))
                mock_clean.assert_not_called()

                ok, _ = mgr.start_task(task.id, skip_post_kill=False)
                self.assertTrue(ok)
                self.assertTrue(_wait_until(lambda: mgr.get_status(task.id) == TaskStatus.SUCCESS and mock_clean.called))
                mock_clean.assert_called_once()
                self.assertIn("StarRail.exe", mock_clean.call_args.args[0])

    def test_notifier_includes_custom_reason_in_payload(self) -> None:
        task = TaskConfig(name="絕區零", game="絕區零", timeout_minutes=40)
        notifier = Notifier(
            AppSettings(
                discord_webhook_url="https://discord.com/api/webhooks/1/abc",
                telegram_bot_token="123:abc",
                telegram_chat_id="456",
                notify_on_failure=True,
            )
        )

        dc_calls: list[tuple] = []
        tg_calls: list[tuple] = []

        def _fake_dc(url, title, description, color=0):
            dc_calls.append((title, description))
            return True, "ok"

        def _fake_tg(token, chat_id, text):
            tg_calls.append((text,))
            return True, "ok"

        with patch("src.core.notifier.send_discord_webhook", side_effect=_fake_dc), patch(
            "src.core.notifier.send_telegram_message", side_effect=_fake_tg
        ):
            notifier.notify_task_result_async(
                task, TaskStatus.FAILED, 1, 12.0, reason="OneDragon 找不到有效的帳號實例"
            )
            notifier.notify_task_result_async(
                task, TaskStatus.TIMEOUT, -1, 600.0, reason="任務連續 10 分鐘無新日誌輸出（疑似卡死）"
            )
            notifier.notify_task_result_async(task, TaskStatus.TIMEOUT, -1, 2400.0)
            self.assertTrue(_wait_until(lambda: len(dc_calls) == 3 and len(tg_calls) == 3, timeout=4.0))

        dc_descs = [desc for _t, desc in dc_calls]
        tg_texts = [t[0] for t in tg_calls]
        self.assertTrue(any("原因：OneDragon 找不到有效的帳號實例" in d for d in dc_descs))
        self.assertTrue(any("原因：任務連續 10 分鐘無新日誌輸出（疑似卡死）" in d for d in dc_descs))
        self.assertTrue(any("觸發 40 分鐘 Watchdog 上限" in d for d in dc_descs))
        self.assertTrue(any("原因：OneDragon 找不到有效的帳號實例" in t for t in tg_texts))
        self.assertTrue(any("原因：任務連續 10 分鐘無新日誌輸出（疑似卡死）" in t for t in tg_texts))

    def test_fatal_or_stall_advances_queue_without_retry_and_notifies_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_file = tmp_path / "runs.txt"
            s1 = tmp_path / "fatal_zzz.py"
            s2 = tmp_path / "ok_next.py"
            s1.write_text(
                f"import time\nopen({str(runs_file)!r}, 'a').write('T1\\n')\n"
                "print('未找到有效的实例', flush=True)\ntime.sleep(30)\n",
                encoding="utf-8",
            )
            s2.write_text(
                f"open({str(runs_file)!r}, 'a').write('T2\\n')\nprint('OK', flush=True)\n",
                encoding="utf-8",
            )

            mgr = TaskManager(
                ConfigStorage(tmp_path / "config"),
                AppSettings(serialize_execution=True, cooldown_seconds=0),
                project_root=tmp_path,
            )
            t1 = mgr.add_task(
                TaskConfig(
                    name="ZZZ 致命",
                    game="絕區零",
                    tool_type="python",
                    executable_path=str(s1),
                    python_interpreter=sys.executable,
                    catalog_id="zzz_onedragon",
                )
            )
            t2 = mgr.add_task(
                TaskConfig(
                    name="下一個任務",
                    game="測試",
                    tool_type="python",
                    executable_path=str(s2),
                    python_interpreter=sys.executable,
                )
            )

            notified: list[tuple[str, TaskStatus, str]] = []

            def _capture_notify(task, status, exit_code, elapsed, reason=""):
                notified.append((task.id, status, reason))

            with patch.object(mgr.notifier, "notify_task_result_async", side_effect=_capture_notify):
                mgr.enqueue_tasks([t1.id, t2.id], reason="不重試佇列驗證")
                self.assertTrue(
                    _wait_until(
                        lambda: mgr.get_status(t1.id) == TaskStatus.FAILED
                        and mgr.get_status(t2.id) == TaskStatus.SUCCESS,
                        timeout=10.0,
                    )
                )

            # t1 只執行一次（方案 B 不自動重試），緊接著執行 t2
            self.assertEqual(runs_file.read_text(encoding="utf-8").splitlines(), ["T1", "T2"])
            t1_notifies = [n for n in notified if n[0] == t1.id]
            self.assertEqual(len(t1_notifies), 1)
            self.assertEqual(t1_notifies[0][1], TaskStatus.FAILED)
            self.assertIn("找不到有效的帳號實例", t1_notifies[0][2])


if __name__ == "__main__":
    unittest.main()
