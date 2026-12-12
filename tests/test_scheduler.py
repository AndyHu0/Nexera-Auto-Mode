"""測試定時排程規則比對、下次執行時間計算、防重複觸發與多任務順序派發。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import tempfile
import time
import unittest

from src.core.scheduler import SchedulerEngine, compute_next_run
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


class TestSchedulerEngine(unittest.TestCase):
    def test_compute_next_run_daily_and_weekly(self) -> None:
        # 2026-11-29 為星期日 (weekday == 6)
        ref = datetime(2026, 11, 29, 10, 0, 0)

        daily_later = ScheduleRule(name="晚間", enabled=True, frequency="daily", time_hhmm="20:30")
        self.assertEqual(compute_next_run(daily_later, ref), datetime(2026, 11, 29, 20, 30, 0))

        daily_passed = ScheduleRule(name="凌晨", enabled=True, frequency="daily", time_hhmm="04:05")
        self.assertEqual(compute_next_run(daily_passed, ref), datetime(2026, 11, 30, 4, 5, 0))

        # 僅星期二 (weekday == 1) 執行 -> 2026-12-01
        weekly = ScheduleRule(name="每週二", enabled=True, frequency="weekly", weekdays=[1], time_hhmm="08:00")
        self.assertEqual(compute_next_run(weekly, ref), datetime(2026, 12, 1, 8, 0, 0))

        disabled = ScheduleRule(name="停用", enabled=False, frequency="daily", time_hhmm="04:05")
        self.assertIsNone(compute_next_run(disabled, ref))

    def test_evaluate_triggers_once_and_runs_tasks_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace = tmp_path / "trace.txt"
            s1 = tmp_path / "s1.py"
            s2 = tmp_path / "s2.py"
            s1.write_text(f"open({str(trace)!r}, 'a', encoding='utf-8').write('A\\n')\n", encoding="utf-8")
            s2.write_text(f"open({str(trace)!r}, 'a', encoding='utf-8').write('B\\n')\n", encoding="utf-8")

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True))
            t1 = mgr.add_task(
                TaskConfig(name="星鐵", game="星鐵", tool_type="python", executable_path=str(s1), python_interpreter=sys.executable)
            )
            t2 = mgr.add_task(
                TaskConfig(name="原神", game="原神", tool_type="python", executable_path=str(s2), python_interpreter=sys.executable)
            )

            sched = SchedulerEngine(storage, mgr)
            rule = sched.add_rule(
                ScheduleRule(
                    name="週日日常連跑",
                    enabled=True,
                    task_ids=[t1.id, t2.id],
                    frequency="weekly",
                    weekdays=[6],  # Sunday
                    time_hhmm="04:05",
                )
            )

            # 週一 04:05 不應觸發
            monday = datetime(2026, 11, 30, 4, 5, 10)
            self.assertEqual(sched.evaluate_at(monday), [])

            # 週日 04:05 應該觸發一次
            sunday_1 = datetime(2026, 11, 29, 4, 5, 10)
            fired = sched.evaluate_at(sunday_1)
            self.assertEqual(len(fired), 1)
            self.assertEqual(fired[0].id, rule.id)

            # 同分鐘內再次檢查不應重複觸發
            sunday_2 = datetime(2026, 11, 29, 4, 5, 45)
            self.assertEqual(sched.evaluate_at(sunday_2), [])

            # 等待兩個任務依序完成
            self.assertTrue(
                _wait_until(
                    lambda: mgr.get_status(t1.id) == TaskStatus.SUCCESS and mgr.get_status(t2.id) == TaskStatus.SUCCESS,
                    timeout=8.0,
                )
            )
            self.assertEqual(trace.read_text(encoding="utf-8").splitlines(), ["A", "B"])


if __name__ == "__main__":
    unittest.main()
