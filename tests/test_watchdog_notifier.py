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


if __name__ == "__main__":
    unittest.main()
