"""測試各工具獨立監控轉接器（工廠匹配、靜默防卡死、完成寬限與致命錯誤攔截）。"""

from __future__ import annotations

import unittest

from src.core.monitors import (
    BaseToolMonitor,
    BetterGIMonitor,
    MaaEndMonitor,
    MaaMonitor,
    March7thMonitor,
    MonitorAction,
    OkEndfieldMonitor,
    OkNteMonitor,
    OkwwMonitor,
    ZzzOneDragonMonitor,
    create_tool_monitor,
)
from src.models import TaskConfig


class TestToolMonitors(unittest.TestCase):
    def test_factory_matches_by_catalog_id_and_executable_name_fallback(self) -> None:
        catalog_cases = [
            ("bettergi", BetterGIMonitor),
            ("ok_ww", OkwwMonitor),
            ("maa_end", MaaEndMonitor),
            ("zzz_onedragon", ZzzOneDragonMonitor),
            ("march7th", March7thMonitor),
            ("ok_nte", OkNteMonitor),
            ("ok_endfield", OkEndfieldMonitor),
            ("maa", MaaMonitor),
        ]
        for cid, expected_cls in catalog_cases:
            mon = create_tool_monitor(TaskConfig(name=cid, catalog_id=cid))
            self.assertIsInstance(mon, expected_cls, msg=cid)

        exe_cases = [
            ("tools/BetterGI.exe", BetterGIMonitor),
            ("tools/ok-ww.exe", OkwwMonitor),
            ("tools/MaaEnd.exe", MaaEndMonitor),
            ("tools/MFAAvalonia.exe", MaaEndMonitor),
            ("tools/OneDragon-RuntimeLauncher.exe", ZzzOneDragonMonitor),
            ("tools/March7th Assistant.exe", March7thMonitor),
            ("tools/ok-nte.exe", OkNteMonitor),
            ("tools/ok-ef.exe", OkEndfieldMonitor),
            ("tools/MAA.exe", MaaMonitor),
            ("tools/custom_script.py", BaseToolMonitor),
        ]
        for exe, expected_cls in exe_cases:
            mon = create_tool_monitor(TaskConfig(name=exe, executable_path=exe))
            self.assertIs(type(mon), expected_cls, msg=exe)

    def test_base_monitor_general_stall_and_disabled_when_zero(self) -> None:
        mon = BaseToolMonitor()
        task_disabled = TaskConfig(name="T0", stall_timeout_minutes=0)
        d0 = mon.on_tick(now=1000.0, started_at=0.0, last_activity_at=0.0, task=task_disabled)
        self.assertEqual(d0.action, MonitorAction.CONTINUE)

        task_enabled = TaskConfig(name="T1", stall_timeout_minutes=1)
        d_ok = mon.on_tick(now=50.0, started_at=0.0, last_activity_at=10.0, task=task_enabled)
        self.assertEqual(d_ok.action, MonitorAction.CONTINUE)

        d_stall = mon.on_tick(now=75.0, started_at=0.0, last_activity_at=10.0, task=task_enabled)
        self.assertEqual(d_stall.action, MonitorAction.STALL_TIMEOUT)
        self.assertIn("靜默", d_stall.reason)

        # 完成後不再觸發靜默超時
        mon_done = BaseToolMonitor()
        mon_done._mark_completed("已完成", now=10.0)
        d_after_done = mon_done.on_tick(now=999.0, started_at=0.0, last_activity_at=10.0, task=task_enabled)
        self.assertEqual(d_after_done.action, MonitorAction.CONTINUE)

    def test_bettergi_completion_and_err_accelerated_stall_and_recovery(self) -> None:
        task = TaskConfig(name="BGI", catalog_id="bettergi", stall_timeout_minutes=10)

        # 1. 完成判定與 resolve_final_outcome
        mon_done = BetterGIMonitor(err_stall_seconds=5.0)
        d_done = mon_done.on_log_line("[12:00:00] 一条龙和配置组任务结束", "file", now=20.0)
        self.assertEqual(d_done.action, MonitorAction.COMPLETE)
        self.assertEqual(d_done.grace_seconds, 15.0)
        code, timed_out, reason = mon_done.resolve_final_outcome(
            exit_code=1, stopped_by_user=False, timed_out=False, task=task
        )
        self.assertEqual((code, timed_out, reason), (0, False, ""))

        # 2. [ERR] 後加速卡死判定
        mon_err = BetterGIMonitor(err_stall_seconds=5.0)
        self.assertEqual(mon_err.on_log_line("[12:00:00] [ERR] 識別超時", "file", now=10.0).action, MonitorAction.CONTINUE)
        self.assertEqual(
            mon_err.on_tick(now=13.0, started_at=0.0, last_activity_at=10.0, task=task).action,
            MonitorAction.CONTINUE,
        )
        d_err_stall = mon_err.on_tick(now=16.0, started_at=0.0, last_activity_at=10.0, task=task)
        self.assertEqual(d_err_stall.action, MonitorAction.STALL_TIMEOUT)
        self.assertIn("[ERR]", d_err_stall.reason)

        # 3. stall_timeout_minutes == 0 時連帶停用 [ERR] 加速靜默
        task_disabled = TaskConfig(name="BGI", catalog_id="bettergi", stall_timeout_minutes=0)
        mon_disabled = BetterGIMonitor(err_stall_seconds=5.0)
        mon_disabled.on_log_line("[12:00:00] [ERR] 識別超時", "file", now=10.0)
        self.assertEqual(
            mon_disabled.on_tick(now=100.0, started_at=0.0, last_activity_at=10.0, task=task_disabled).action,
            MonitorAction.CONTINUE,
        )

        # 4. [ERR] 後持續正常輸出超過 err_stall_seconds → 自動解除錯誤鎖存，回到一般門檻
        mon_recover = BetterGIMonitor(err_stall_seconds=5.0)
        mon_recover.on_log_line("[12:00:00] [ERR] 偶發錯誤", "file", now=10.0)
        mon_recover.on_log_line("[12:00:06] [INF] 已恢復並繼續打怪", "file", now=16.0)
        # 距離 16.0 過了 6 秒（> 5s 加速門檻，但遠小於 600s 一般門檻），不應誤觸
        d_recovered = mon_recover.on_tick(now=22.0, started_at=0.0, last_activity_at=16.0, task=task)
        self.assertEqual(d_recovered.action, MonitorAction.CONTINUE)

    def test_bettergi_pre_start_check_kills_existing_or_fails_if_unkillable(self) -> None:
        task = TaskConfig(name="BGI", catalog_id="bettergi")
        logs: list[str] = []

        # 1. 無既有實例
        mon_clean = BetterGIMonitor(
            find_existing_fn=lambda: [],
            cleanup_existing_fn=lambda _on_log: [],
        )
        self.assertIsNone(mon_clean.pre_start_check(task, ".", lambda m, _s, _l: logs.append(m)))

        # 2. 找到舊實例且成功清理消失
        calls = {"n": 0}

        def _find_then_gone() -> list[tuple[int, str]]:
            calls["n"] += 1
            return [(1234, "BetterGI.exe")] if calls["n"] == 1 else []

        mon_ok = BetterGIMonitor(
            find_existing_fn=_find_then_gone,
            cleanup_existing_fn=lambda _on_log: ["BetterGI.exe (PID:1234)"],
        )
        self.assertIsNone(mon_ok.pre_start_check(task, ".", lambda m, _s, _l: logs.append(m)))
        self.assertTrue(any("BetterGI.exe" in m for m in logs))

        # 3. 清理後仍存活 → 回傳可操作錯誤原因
        mon_stuck = BetterGIMonitor(
            find_existing_fn=lambda: [(9999, "BetterGI.exe")],
            cleanup_existing_fn=lambda _on_log: [],
        )
        err = mon_stuck.pre_start_check(task, ".", lambda m, _s, _l: logs.append(m))
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("BetterGI.exe", err)
        self.assertIn("管理員", err)

    def test_okww_completion_shields_subsequent_disconnect_and_catches_fatals(self) -> None:
        for line, expected_fragment in (
            ("2026-12-27 INFO connected:0", "未連線"),
            ("2026-12-27 INFO connected:False", "未連線"),
            ("2026-12-27 ERROR info_set 错误", "info_set"),
            ("2026-12-27 INFO 游戏更新成功, 游戏即将重启", "更新"),
        ):
            mon = OkwwMonitor()
            d = mon.on_log_line(line, "file", now=10.0)
            self.assertEqual(d.action, MonitorAction.FATAL, msg=line)
            self.assertIn(expected_fragment, d.reason, msg=line)

        # 完成訊號後才印出的 connected:0 / connected:False 必須忽略
        mon_done = OkwwMonitor()
        d_done = mon_done.on_log_line("2026-12-27 INFO Daily Task Completed", "file", now=20.0)
        self.assertEqual(d_done.action, MonitorAction.COMPLETE)
        self.assertEqual(d_done.grace_seconds, 30.0)
        self.assertEqual(mon_done.on_log_line("2026-12-27 INFO connected:0", "file", now=25.0).action, MonitorAction.CONTINUE)
        self.assertEqual(mon_done.on_log_line("2026-12-27 INFO connected:False", "file", now=26.0).action, MonitorAction.CONTINUE)

    def test_maaend_completion_and_fatal_translations(self) -> None:
        mon_done = MaaEndMonitor()
        d_done = mon_done.on_log_line("收到 state-changed，已刷新运行时状态, kind: tasks-completed", "file", now=10.0)
        self.assertEqual(d_done.action, MonitorAction.COMPLETE)
        self.assertEqual(d_done.grace_seconds, 15.0)

        for line, expected_fragment in (
            ("ERROR 资源加载失败", "資源載入失敗"),
            ("INFO 没有可执行的任务", "沒有可執行的任務"),
            ("ERROR Resolution Check Failed: 1280x800", "16:9"),
            ("ERROR 任务启动失败", "啟動失敗"),
        ):
            mon = MaaEndMonitor()
            d = mon.on_log_line(line, "stdout", now=10.0)
            self.assertEqual(d.action, MonitorAction.FATAL, msg=line)
            self.assertIn(expected_fragment, d.reason, msg=line)

    def test_zzzod_completion_and_four_fatal_markers(self) -> None:
        mon_done = ZzzOneDragonMonitor()
        d_done = mon_done.on_log_line("[12:00:00.000] [app.py 10] [INFO]: 指令[ 一条龙 ] 执行成功", "file", now=10.0)
        self.assertEqual(d_done.action, MonitorAction.COMPLETE)
        self.assertEqual(d_done.grace_seconds, 20.0)

        for line, expected_fragment in (
            ("未找到有效的实例", "實例"),
            ("请先结束其他运行中的功能 再启动", "殘留"),
            ("运行应用 one_dragon 失败", "異常"),
            ("指令[ 一条龙 ] 执行失败", "執行失敗"),
        ):
            mon = ZzzOneDragonMonitor()
            d = mon.on_log_line(line, "file", now=10.0)
            self.assertEqual(d.action, MonitorAction.FATAL, msg=line)
            self.assertIn(expected_fragment, d.reason, msg=line)


if __name__ == "__main__":
    unittest.main()
