"""測試定時排程規則比對、下次執行時間計算、防重複觸發與多任務順序派發。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import tempfile
import time
import unittest

from src.core.scheduler import (
    SchedulerEngine,
    compute_next_run,
    find_missed_occurrences,
    latest_due_occurrence,
)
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


class TestQueueOrderDuringCooldown(unittest.TestCase):
    """跨遊戲冷卻期間或佇列非空時，新任務（排程或手動）必須排在佇列尾端，不可插隊。"""

    def test_scheduled_and_manual_tasks_queue_behind_during_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace = tmp_path / "trace.txt"

            def _script(name: str, hold: float = 0.0) -> Path:
                path = tmp_path / f"{name}.py"
                path.write_text(
                    "import time\n"
                    f"open({str(trace)!r}, 'a', encoding='utf-8').write({name!r} + '\\n')\n"
                    f"time.sleep({hold})\n",
                    encoding="utf-8",
                )
                return path

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True, cooldown_seconds=3), project_root=tmp_path)
            tasks = {}
            for name, hold in (("A", 0.5), ("B", 0.0), ("C", 0.0), ("D", 0.0)):
                tasks[name] = mgr.add_task(
                    TaskConfig(
                        name=name,
                        game="G",
                        tool_type="python",
                        executable_path=str(_script(name, hold)),
                        python_interpreter=sys.executable,
                    )
                )
            eng = SchedulerEngine(storage, mgr)

            mgr.start_task(tasks["A"].id)                      # A 執行中
            mgr.start_task(tasks["B"].id)                      # B 排隊
            self.assertTrue(_wait_until(lambda: mgr.get_status(tasks["A"].id) == TaskStatus.SUCCESS))
            # A 結束後進入冷卻，B 仍在佇列中
            self.assertTrue(_wait_until(lambda: tasks["B"].id in mgr.get_queue_snapshot(), timeout=2.0))

            rule = eng.add_rule(ScheduleRule(name="排程C", task_ids=[tasks["C"].id], frequency="daily", time_hhmm="04:05"))
            self.assertEqual(eng.trigger_now(rule.id), 1)      # 排程觸發 C：必須排在 B 後面
            mgr.start_task(tasks["D"].id)                      # 冷卻中手動啟動 D：同樣排隊
            self.assertEqual(mgr.get_queue_snapshot(), [tasks["B"].id, tasks["C"].id, tasks["D"].id])

            # 已在佇列中的任務再次觸發應略過
            self.assertEqual(mgr.enqueue_tasks([tasks["C"].id], reason="重複"), 0)

            self.assertTrue(
                _wait_until(lambda: all(mgr.get_status(tasks[n].id) == TaskStatus.SUCCESS for n in "BCD"), timeout=20.0)
            )
            self.assertEqual(trace.read_text(encoding="utf-8").splitlines(), ["A", "B", "C", "D"])
            mgr.stop_all(wait_timeout=5)

    def test_cancelling_last_queued_task_clears_cooldown_and_allows_immediate_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            s_fast = tmp_path / "fast.py"
            s_fast.write_text("print('ok', flush=True)\n", encoding="utf-8")

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True, cooldown_seconds=20), project_root=tmp_path)
            tA = mgr.add_task(TaskConfig(name="A", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))
            tB = mgr.add_task(TaskConfig(name="B", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))
            tC = mgr.add_task(TaskConfig(name="C", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))

            mgr.enqueue_tasks([tA.id, tB.id], reason="測試")
            self.assertTrue(_wait_until(lambda: mgr.get_status(tA.id) == TaskStatus.SUCCESS, timeout=6.0))
            # A 完成後應進入冷卻且 B 在佇列中
            self.assertTrue(_wait_until(lambda: mgr.get_runtime_snapshot()["cooldown_remaining"] > 0.5, timeout=2.0))

            # 取消最後一個排隊中的 B → 冷卻必須立即清除
            self.assertTrue(mgr.stop_task(tB.id))
            snap = mgr.get_runtime_snapshot()
            self.assertEqual(snap["queue_ids"], [])
            self.assertEqual(snap["cooldown_remaining"], 0.0)

            # 立即手動啟動 C 不應卡在已取消的舊冷卻
            ok, _ = mgr.start_task(tC.id)
            self.assertTrue(ok)
            self.assertTrue(_wait_until(lambda: mgr.get_status(tC.id) == TaskStatus.SUCCESS, timeout=5.0))
            mgr.stop_all(wait_timeout=5)

    def test_stop_all_invalidates_previous_cooldown_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            s_fast = tmp_path / "fast.py"
            s_fast.write_text("print('ok', flush=True)\n", encoding="utf-8")

            storage = ConfigStorage(tmp_path / "config")
            mgr = TaskManager(storage, AppSettings(serialize_execution=True, cooldown_seconds=1), project_root=tmp_path)
            tA = mgr.add_task(TaskConfig(name="A", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))
            tB = mgr.add_task(TaskConfig(name="B", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))
            tC = mgr.add_task(TaskConfig(name="C", game="G", tool_type="python", executable_path=str(s_fast), python_interpreter=sys.executable))

            mgr.enqueue_tasks([tA.id, tB.id], reason="第一輪")
            self.assertTrue(_wait_until(lambda: mgr.get_runtime_snapshot()["cooldown_remaining"] > 0.1, timeout=5.0))
            gen_before = mgr._cooldown_gen
            mgr.stop_all(wait_timeout=5)
            self.assertGreater(mgr._cooldown_gen, gen_before)
            self.assertEqual(mgr.get_runtime_snapshot()["cooldown_remaining"], 0.0)

            # 等待原本 1 秒冷卻時間過後，B 絕不可被舊冷卻執行緒喚醒
            time.sleep(1.2)
            self.assertEqual(mgr.get_status(tB.id), TaskStatus.STOPPED)
            self.assertEqual(mgr.get_status(tC.id), TaskStatus.IDLE)


class TestMissedSchedules(unittest.TestCase):
    """錯過排程：提示、不補跑；避免新規則、未觸發規則與同一次錯過的誤報。"""

    def _rule(self, **kw) -> ScheduleRule:
        base = dict(name="每日", enabled=True, task_ids=["t1"], frequency="daily", time_hhmm="04:05")
        base.update(kw)
        return ScheduleRule(**base)

    def test_missed_when_due_time_passed_without_trigger(self) -> None:
        rule = self._rule(enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00")
        missed = find_missed_occurrences([rule], datetime(2026, 12, 20, 6, 0, 0))
        self.assertEqual([(r.name, d) for r, d in missed], [("每日", datetime(2026, 12, 20, 4, 5))])

    def test_not_missed_when_triggered_after_due(self) -> None:
        rule = self._rule(enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-20 04:05:02")
        self.assertEqual(find_missed_occurrences([rule], datetime(2026, 12, 20, 6, 0, 0)), [])

    def test_not_missed_within_grace_window(self) -> None:
        # 04:05:30 時，今天的 04:05 還在寬限期內，不算錯過；昨天那次已觸發
        rule = self._rule(enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00")
        self.assertEqual(find_missed_occurrences([rule], datetime(2026, 12, 20, 4, 5, 30)), [])

    def test_new_rule_created_after_due_time_is_not_reported(self) -> None:
        rule = self._rule(enabled_at="2026-12-20 10:00:00")  # 今天 04:05 在建立前就過了
        self.assertEqual(find_missed_occurrences([rule], datetime(2026, 12, 20, 11, 0, 0)), [])

    def test_rule_without_any_history_is_not_reported(self) -> None:
        rule = self._rule()  # 無 enabled_at、無 last_triggered_at（舊版規則或從未啟用）
        self.assertEqual(find_missed_occurrences([rule], datetime(2026, 12, 20, 6, 0, 0)), [])

    def test_disabled_or_taskless_rules_are_ignored(self) -> None:
        disabled = self._rule(enabled=False, enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00")
        empty = self._rule(task_ids=[], enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00")
        self.assertEqual(find_missed_occurrences([disabled, empty], datetime(2026, 12, 20, 6, 0, 0)), [])

    def test_same_missed_occurrence_is_reported_once(self) -> None:
        rule = self._rule(enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00", last_missed_notified="2026-12-20 04:05")
        self.assertEqual(find_missed_occurrences([rule], datetime(2026, 12, 20, 6, 0, 0)), [])
        # 隔天又錯過，是新的一次，應再提示
        self.assertEqual(len(find_missed_occurrences([rule], datetime(2026, 12, 21, 6, 0, 0))), 1)

    def test_weekly_rule_missed_on_its_own_weekday(self) -> None:
        rule = self._rule(frequency="weekly", weekdays=[6], enabled_at="2026-11-01 10:00:00", last_triggered_at="2026-11-22 04:05:00")
        # 2026-11-29 為星期日
        missed = find_missed_occurrences([rule], datetime(2026, 11, 30, 9, 0, 0))
        self.assertEqual([d for _, d in missed], [datetime(2026, 11, 29, 4, 5)])
        # 週二（12-01）往回找最近的週日應為 11-29，中間的非指定星期不計入
        self.assertEqual(latest_due_occurrence(rule, datetime(2026, 12, 1, 9, 0, 0)), datetime(2026, 11, 29, 4, 5))

    def test_engine_notifies_and_records_once_without_running_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(Path(tmp) / "config")
            mgr = TaskManager(storage, AppSettings(), project_root=Path(tmp))
            storage.save_schedules([self._rule(enabled_at="2026-12-01 10:00:00", last_triggered_at="2026-12-19 04:05:00")])
            notified: list = []
            eng = SchedulerEngine(storage, mgr, on_missed=lambda items: notified.append(items))

            first = eng.check_missed(datetime(2026, 12, 20, 6, 0, 0))
            self.assertEqual(len(first), 1)
            self.assertEqual(len(notified), 1)
            self.assertEqual(storage.load_schedules()[0].last_missed_notified, "2026-12-20 04:05")
            self.assertEqual(mgr.get_queue_snapshot(), [])  # 不自動補跑
            self.assertEqual(eng.check_missed(datetime(2026, 12, 20, 6, 30, 0)), [])
            self.assertEqual(len(notified), 1)

            # 重新載入（模擬重啟）後仍不重複提示
            eng2 = SchedulerEngine(storage, mgr, on_missed=lambda items: notified.append(items))
            self.assertEqual(eng2.check_missed(datetime(2026, 12, 20, 7, 0, 0)), [])
            self.assertEqual(len(notified), 1)

    def test_engine_stamps_enabled_at_on_add_toggle_and_schedule_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(Path(tmp) / "config")
            mgr = TaskManager(storage, AppSettings(), project_root=Path(tmp))
            eng = SchedulerEngine(storage, mgr)
            rule = eng.add_rule(self._rule(enabled_at=None))
            self.assertIsNotNone(rule.enabled_at)

            eng.toggle_rule(rule.id, False)
            eng.toggle_rule(rule.id, True)
            self.assertIsNotNone(eng.get_rule(rule.id).enabled_at)

            # 改時間會重設啟用時間
            eng.get_rule(rule.id).enabled_at = "2000-01-01 00:00:00"
            eng.update_rule(self._rule(id=rule.id, time_hhmm="20:00", enabled_at=None))
            self.assertNotEqual(eng.get_rule(rule.id).enabled_at, "2000-01-01 00:00:00")

            # 只改名稱不應重設啟用時間
            eng.get_rule(rule.id).enabled_at = "2000-01-01 00:00:00"
            eng.update_rule(self._rule(id=rule.id, time_hhmm="20:00", name="改名", enabled_at=None))
            self.assertEqual(eng.get_rule(rule.id).enabled_at, "2000-01-01 00:00:00")


if __name__ == "__main__":
    unittest.main()
