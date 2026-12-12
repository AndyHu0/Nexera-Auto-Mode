"""GUI 煙霧測試：驗證主視窗、三大分頁與兩個設定對話框於 CustomTkinter 環境正常建立與切換。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import customtkinter as ctk

import main as app_main
from src.models import ScheduleRule, TaskConfig
from src.ui import theme
from src.ui.app import App
from src.ui.dialogs.schedule_dialog import ScheduleDialog
from src.ui.dialogs.task_dialog import TaskDialog


class TestUISmoke(unittest.TestCase):
    def test_app_views_and_dialogs_build_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            app = App(project_root=root_dir)
            try:
                app.withdraw()
                app.update_idletasks()

                # 加入示範任務（含多啟動模式）與排程以測試卡片與列表渲染
                t = app.task_manager.add_task(
                    TaskConfig(
                        name="BetterGI 測試卡片",
                        game="原神",
                        tool_type="exe",
                        executable_path=r"tools\bettergi\BetterGI.exe",
                        arguments="--startOneDragon",
                        run_as_admin=True,
                        log_watch_pattern="log/*.log",
                        launch_modes=[
                            {"label": "直接跑一條龍", "arguments": "--startOneDragon", "executable_override": ""},
                            {"label": "開啟設定介面", "arguments": "", "executable_override": ""},
                        ],
                        selected_mode="直接跑一條龍",
                    )
                )
                app.scheduler.add_rule(
                    ScheduleRule(
                        name="每日凌晨排程",
                        enabled=True,
                        task_ids=[t.id],
                        frequency="daily",
                        time_hhmm="04:05",
                    )
                )

                # 驗證延遲建立分頁（啟動時僅建立並掛載 dashboard）
                self.assertIsNotNone(app.dashboard_view)
                self.assertIsNone(app.scheduler_view)
                self.assertIsNone(app.settings_view)
                self.assertEqual(
                    [k for k, v in app._views.items() if v.winfo_manager() == "grid"],
                    ["dashboard"],
                )

                app.dashboard_view.refresh()
                app._on_tasks_mutated()

                # 驗證單一掛載（grid/grid_remove 互斥）與舊 hub 別名導向
                expected_tabs = [
                    ("scheduler", "scheduler"),
                    ("settings", "settings"),
                    ("dashboard", "dashboard"),
                    ("hub", "settings"),
                ]
                for req_tab, exp_tab in expected_tabs:
                    app.show_tab(req_tab)
                    app.update_idletasks()
                    self.assertEqual(app._active_tab, exp_tab)
                    mounted = [k for k, v in app._views.items() if v.winfo_manager() == "grid"]
                    self.assertEqual(mounted, [exp_tab])
                self.assertIsNotNone(app.scheduler_view)
                self.assertIsNotNone(app.settings_view)

                # 驗證可收合窄圖示側欄切換、子容器顯隱與設定持久化
                self.assertFalse(app._sidebar_collapsed)
                self.assertEqual(app.brand_box.winfo_manager(), "grid")
                self.assertEqual(app.status_card.winfo_manager(), "grid")
                app.toggle_sidebar()
                app.update_idletasks()
                self.assertTrue(app._sidebar_collapsed)
                self.assertTrue(app.settings.sidebar_collapsed)
                self.assertEqual(app.brand_box.winfo_manager(), "")
                self.assertEqual(app.status_card.winfo_manager(), "")
                self.assertEqual(app.settings_btn.cget("text"), "⚙")
                app.toggle_sidebar()
                app.update_idletasks()
                self.assertFalse(app._sidebar_collapsed)
                self.assertFalse(app.settings.sidebar_collapsed)
                self.assertEqual(app.brand_box.winfo_manager(), "grid")
                self.assertEqual(app.status_card.winfo_manager(), "grid")
                self.assertIn("設定", app.settings_btn.cget("text"))

                # 驗證原地切換 Flexoki 色系（不銷毀重建分頁、保留未儲存欄位）與深淺開關文字同步
                orig_dashboard = app.dashboard_view
                orig_settings = app.settings_view
                app.settings_view.cooldown_var.set("77")
                app.change_color_scheme("blue")
                app.update_idletasks()
                self.assertEqual(app.settings.color_scheme, "blue")
                self.assertIs(app.dashboard_view, orig_dashboard)
                self.assertIs(app.settings_view, orig_settings)
                self.assertEqual(app.settings_view.cooldown_var.get(), "77")

                app.change_color_scheme("cyan")
                app.update_idletasks()
                self.assertEqual(app.settings.color_scheme, "cyan")

                # 驗證全介面按鈕色調統一（不使用刻意綠色，主要按鈕跟隨強調色原地同步）
                self.assertEqual(tuple(app.dashboard_view.daily_btn.cget("fg_color")), theme.ACCENT)
                self.assertEqual(tuple(app.settings_view.batch_install_btn.cget("fg_color")), theme.ACCENT)
                forbidden_green = {
                    theme.SUCCESS,
                    theme.SUCCESS_HOVER,
                    *theme.SUCCESS,
                    *theme.SUCCESS_HOVER,
                }
                stack = [app]
                while stack:
                    w = stack.pop()
                    if isinstance(w, (ctk.CTkButton, theme.FlatButton)):
                        fg = w._fg_color if isinstance(w, theme.FlatButton) else w.cget("fg_color")
                        norm_fg = tuple(fg) if isinstance(fg, list) else fg
                        self.assertNotIn(norm_fg, forbidden_green)
                    stack.extend(w.winfo_children())

                app.set_dark_mode(False)
                app.update_idletasks()
                self.assertEqual(app.settings.appearance_mode, "Light")
                self.assertFalse(app.settings_view.dark_var.get())
                self.assertEqual(app.settings_view.dark_switch.cget("text"), "淺色")

                app.set_dark_mode(True)
                app.update_idletasks()
                self.assertEqual(app.settings.appearance_mode, "Dark")
                self.assertTrue(app.settings_view.dark_var.get())
                self.assertEqual(app.settings_view.dark_switch.cget("text"), "深色")

                # 驗證任務工作台「啟動每日」與「開啟頁面設定」模式解析
                daily_mode = t.resolve_daily_mode()
                gui_mode = t.resolve_settings_gui_mode()
                self.assertIsNotNone(daily_mode)
                self.assertEqual(daily_mode.arguments, "--startOneDragon")
                self.assertEqual(gui_mode.arguments, "")

                # 驗證遊戲列表差異更新（refresh 後既有 GameListRow 實例不重建）
                orig_row = app.dashboard_view._rows[t.id]
                app.dashboard_view.refresh()
                self.assertIs(app.dashboard_view._rows[t.id], orig_row)

                # 驗證日誌批次插入與關鍵字搜尋過濾
                from src.models import LogEntry, LogLevel

                app.dashboard_view.append_log_entries(
                    [
                        LogEntry(task_id=t.id, timestamp="12:00:00", level=LogLevel.INFO, message="hello world"),
                        LogEntry(task_id=t.id, timestamp="12:00:01", level=LogLevel.ERROR, message="fatal error boom"),
                    ]
                )
                self.assertEqual(app.dashboard_view._displayed_log_count, 2)
                app.dashboard_view.log_search_var.set("boom")
                app.dashboard_view._reload_logs()
                self.assertEqual(app.dashboard_view._displayed_log_count, 0)  # task_manager buffer empty in direct append test

                # 驗證排程開關原地切換不重建卡片元件
                app.show_tab("scheduler")
                rule_id = app.scheduler.list_rules()[0].id
                orig_sw = app.scheduler_view._rule_widgets[rule_id]["switch"]
                app.scheduler_view._toggle_rule(rule_id, False)
                self.assertIs(app.scheduler_view._rule_widgets[rule_id]["switch"], orig_sw)
                self.assertEqual(orig_sw.cget("text"), "已停用")

                # 驗證兩個對話框可正常建立並套用範本
                td = TaskDialog(app, on_save=lambda _: None, existing_games=["原神"])
                td.withdraw()
                td._apply_preset("原神 — BetterGI (Better Genshin Impact)")
                td.update_idletasks()
                self.assertEqual(td.game_combo.get(), "原神")
                td.destroy()

                sd = ScheduleDialog(app, tasks=[t], on_save=lambda _: None)
                sd.withdraw()
                sd.update_idletasks()
                sd.destroy()
            finally:
                app.scheduler.stop()
                app.destroy()

    def test_enforce_admin_blocks_non_admin_when_elevation_declined(self) -> None:
        with (
            patch("src.utils.win_admin.is_admin", return_value=False),
            patch("src.utils.win_admin.relaunch_as_admin", return_value=False),
            patch("ctypes.windll.user32.MessageBoxW", return_value=1) as mock_box,
        ):
            allowed = app_main._enforce_admin_privileges(Path("."))
            self.assertFalse(allowed)
            self.assertTrue(mock_box.called)

        with patch("src.utils.win_admin.is_admin", return_value=True):
            self.assertTrue(app_main._enforce_admin_privileges(Path(".")))


if __name__ == "__main__":
    unittest.main()
