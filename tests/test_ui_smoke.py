"""GUI 煙霧測試：驗證主視窗、三大分頁與兩個設定對話框於 CustomTkinter 環境正常建立與切換。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import customtkinter as ctk

import main as app_main
from src.models import AppSettings, ScheduleRule, TaskConfig, UIEvent, migrate_window_geometry
from src.ui import icons, theme
from src.ui.app import App
from src.ui.dialogs.schedule_dialog import ScheduleDialog
from src.ui.dialogs.task_dialog import TaskDialog


class TestUISmoke(unittest.TestCase):
    def setUp(self) -> None:
        icons.clear_cache()  # 圖示快取綁定前一個 Tk 根視窗，每個測試重新建立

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
                        catalog_id="bettergi",
                        launch_modes=[
                            {"label": "直接跑一條龍", "arguments": "--startOneDragon", "executable_override": ""},
                            {"label": "僅採集測試 (CLI)", "arguments": "--collect", "executable_override": ""},
                            {"label": "開啟設定介面", "arguments": "", "executable_override": ""},
                        ],
                        selected_mode="直接跑一條龍",
                        last_run_at="2026-12-13 04:05:00",
                    )
                )
                t2 = app.task_manager.add_task(
                    TaskConfig(
                        name="OneDragon 測試卡片",
                        game="絕區零",
                        tool_type="exe",
                        executable_path=r"tools\zzz_onedragon\OneDragon-RuntimeLauncher.exe",
                        arguments="-o -c",
                        run_as_admin=True,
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

                # 驗證單一掛載（grid/grid_remove 互斥）與舊 hub 別名自動定位至開源工具子分頁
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
                self.assertEqual(app.settings_view.active_section, "tools")

                # 驗證設定頁三段子分頁切換與自動存檔
                app.settings_view.show_section("notifications")
                self.assertEqual(app.settings_view.active_section, "notifications")
                app.settings_view.show_section("general")
                self.assertEqual(app.settings_view.active_section, "general")
                app.settings_view.cooldown_var.set("12")
                app.settings_view._flush_auto_save()
                self.assertEqual(app.settings.cooldown_seconds, 12)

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
                self.assertEqual(app.settings_btn.cget("text"), "")
                self.assertIsNotNone(app.settings_btn.cget("image"))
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

                # 驗證任務工作台「啟動模式切換」與「開啟頁面設定」模式解析
                app.show_tab("dashboard")
                app.dashboard_view.select_task(t.id)
                app.dashboard_view._on_select_mode("僅採集測試 (CLI)")
                updated_t = app.task_manager.get_task(t.id)
                assert updated_t is not None
                self.assertEqual(updated_t.selected_mode, "僅採集測試 (CLI)")
                self.assertIn("--collect", app.dashboard_view.detail_panel.daily_cmd_lbl.cget("text"))
                daily_mode = updated_t.resolve_daily_mode()
                gui_mode = updated_t.resolve_settings_gui_mode()
                self.assertIsNotNone(daily_mode)
                self.assertEqual(daily_mode.arguments, "--collect")
                self.assertEqual(gui_mode.arguments, "")

                # 驗證遊戲列表差異更新、關鍵字過濾與上下調整順序
                orig_row = app.dashboard_view._rows[t.id]
                app.dashboard_view.list_panel.filter_var.set("絕區零")
                app.update_idletasks()
                self.assertEqual(orig_row.winfo_manager(), "")
                self.assertEqual(app.dashboard_view._rows[t2.id].winfo_manager(), "grid")
                app.dashboard_view.list_panel.filter_var.set("")
                app.dashboard_view.refresh()
                self.assertIs(app.dashboard_view._rows[t.id], orig_row)
                self.assertEqual(orig_row.winfo_manager(), "grid")

                self.assertTrue(app.task_manager.move_task(t.id, 1))
                self.assertEqual([x.id for x in app.task_manager.list_tasks()], [t2.id, t.id])
                self.assertTrue(app.task_manager.move_task(t.id, -1))
                self.assertEqual([x.id for x in app.task_manager.list_tasks()], [t.id, t2.id])

                # 驗證執行期快照介面可正常呼叫
                snap = app.task_manager.get_runtime_snapshot()
                self.assertEqual(snap["running_elapsed"], {})
                self.assertEqual(snap["queue_ids"], [])
                app.dashboard_view.tick_runtime_ui()

                # 驗證日誌可開關收合、持久化狀態與字體放大
                self.assertEqual(app.dashboard_view.log_panel.winfo_manager(), "grid")
                self.assertEqual(app.dashboard_view.log_panel.log_box.cget("font")[1], 14)
                app.dashboard_view.toggle_log_panel()
                app.update_idletasks()
                self.assertEqual(app.dashboard_view.log_panel.winfo_manager(), "")
                self.assertFalse(app.settings.show_log_panel)
                app.dashboard_view.focus_log_search()
                app.update_idletasks()
                self.assertEqual(app.dashboard_view.log_panel.winfo_manager(), "grid")
                self.assertTrue(app.settings.show_log_panel)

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

                # 驗證排程開關原地切換不重建卡片元件與頂部摘要更新
                app.show_tab("scheduler")
                self.assertIn("已啟用 1 / 1", app.scheduler_view.summary_count_lbl.cget("text"))
                rule_id = app.scheduler.list_rules()[0].id
                orig_sw = app.scheduler_view._rule_widgets[rule_id]["switch"]
                app.scheduler_view._toggle_rule(rule_id, False)
                self.assertIs(app.scheduler_view._rule_widgets[rule_id]["switch"], orig_sw)
                self.assertEqual(orig_sw.cget("text"), "已停用")
                self.assertIn("已啟用 0 / 1", app.scheduler_view.summary_count_lbl.cget("text"))

                # 驗證 TaskDialog 編輯既有開源工具時保留 catalog_id/launch_modes/last_run_at 並同步修改參數
                saved_tasks: list[TaskConfig] = []
                td_edit = TaskDialog(
                    app,
                    on_save=lambda saved: saved_tasks.append(saved),
                    existing_task=updated_t,
                    existing_games=["原神"],
                )
                td_edit.withdraw()
                td_edit.args_entry.delete(0, "end")
                td_edit.args_entry.insert(0, "--collect --fast")
                td_edit._submit()
                self.assertEqual(len(saved_tasks), 1)
                self.assertEqual(saved_tasks[0].catalog_id, "bettergi")
                self.assertEqual(saved_tasks[0].last_run_at, "2026-12-13 04:05:00")
                self.assertEqual(len(saved_tasks[0].launch_modes), 3)
                self.assertEqual(saved_tasks[0].resolved_arguments(), "--collect --fast")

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


class TestFeedbackLayout(unittest.TestCase):
    def setUp(self) -> None:
        # 圖示快取內的 PhotoImage 綁定在前一個 Tk 根視窗上，每個測試需重新建立
        icons.clear_cache()

    def tearDown(self) -> None:
        icons.clear_cache()

    def test_tk_callback_exception_is_logged_and_app_keeps_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = App(project_root=Path(tmp))
            try:
                app.withdraw()

                def _boom() -> None:
                    raise ValueError("回呼內的錯誤")

                with self.assertLogs("nexora.crash", level="ERROR") as captured, patch(
                    "tkinter.Tk.report_callback_exception"
                ) as tk_default:
                    app.after(0, _boom)
                    deadline = time.monotonic() + 2.0
                    while not tk_default.called and time.monotonic() < deadline:
                        app.update()
                        time.sleep(0.01)
                    self.assertTrue(tk_default.called, "Tk 預設處理仍應被呼叫（保留 stderr 輸出）")
                self.assertIn("回呼內的錯誤", "\n".join(r.getMessage() + (r.exc_text or "") for r in captured.records) + str(captured.records[0].exc_info))
                self.assertTrue(app.winfo_exists())
            finally:
                app.scheduler.stop()
                app.destroy()

    def test_missed_schedule_event_shows_dismissible_notice_without_running_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = App(project_root=Path(tmp))
            try:
                app.withdraw()
                app.task_manager.event_queue.put(
                    UIEvent(kind="schedule_missed", payload={"items": [("每日一條龍", "12-20 04:05")]})
                )
                app._poll_events()
                self.assertIsNotNone(app._missed_notice)
                self.assertTrue(app._missed_notice.winfo_exists())
                self.assertEqual(app.task_manager.get_queue_snapshot(), [])  # 不自動補跑
                # 第二次錯過疊加在同一張提示上，不重複建立
                app.task_manager.event_queue.put(
                    UIEvent(kind="schedule_missed", payload={"items": [("每週", "12-21 04:05")]})
                )
                app._poll_events()
                self.assertEqual(len(app._missed_notice_items), 2)
                app._dismiss_missed_notice()
                self.assertIsNone(app._missed_notice)
                self.assertEqual(app._missed_notice_items, [])
            finally:
                app.scheduler.stop()
                app.destroy()

    def test_migrate_window_geometry_only_shrinks_and_keeps_position(self) -> None:
        self.assertEqual(migrate_window_geometry("1040x650"), "940x600")
        self.assertEqual(migrate_window_geometry("1280x760+30+40"), "940x600+30+40")
        self.assertEqual(migrate_window_geometry("800x500+-8+0"), "800x500+-8+0")
        self.assertEqual(migrate_window_geometry("1200x500"), "940x500")
        self.assertEqual(migrate_window_geometry("garbage"), "940x600")
        self.assertEqual(AppSettings().window_geometry, "940x600")

    def test_legacy_geometry_is_reset_once_then_user_size_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            (root_dir / "config").mkdir()
            (root_dir / "config" / "settings.json").write_text(
                '{"window_geometry": "1280x760+10+20"}', encoding="utf-8"
            )
            app = App(project_root=root_dir)
            try:
                app.withdraw()
                self.assertEqual(app.settings.layout_version, 2)
                self.assertTrue(app.settings.window_geometry.startswith("940x600"))
                # 已寫回磁碟：下次啟動不再遷移，使用者自行調大的視窗會被保留
                persisted = app.storage.load_settings()
                self.assertEqual(persisted.layout_version, 2)
            finally:
                app.scheduler.stop()
                app.destroy()

            persisted.window_geometry = "1200x700+0+0"
            type(app.storage)(root_dir / "config").save_settings(persisted)
            icons.clear_cache()
            app2 = App(project_root=root_dir)
            try:
                app2.withdraw()
                self.assertEqual(app2.settings.window_geometry, "1200x700+0+0")
            finally:
                app2.scheduler.stop()
                app2.destroy()

    def test_workbench_layout_add_row_and_stable_detail_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = App(project_root=Path(tmp))
            try:
                app.withdraw()
                view = app.dashboard_view
                multi = app.task_manager.add_task(
                    TaskConfig(
                        name="多模式工具",
                        game="原神",
                        tool_type="exe",
                        executable_path=r"tools\a\A.exe",
                        launch_modes=[
                            {"label": "模式一", "arguments": "--a", "executable_override": ""},
                            {"label": "模式二", "arguments": "--b", "executable_override": ""},
                        ],
                        selected_mode="模式一",
                    )
                )
                single = app.task_manager.add_task(
                    TaskConfig(name="單模式工具", game="絕區零", tool_type="exe", executable_path=r"tools\b\B.exe")
                )
                view.refresh()
                app.update_idletasks()

                # 日誌位於詳情面板下方（同一右欄、上下排列）
                self.assertIs(view.detail_panel.master, view.right_col)
                self.assertIs(view.log_panel.master, view.right_col)
                self.assertEqual(int(view.detail_panel.grid_info()["row"]), 0)
                self.assertEqual(int(view.log_panel.grid_info()["row"]), 1)
                self.assertEqual(int(view.log_panel.grid_info()["column"]), 0)

                # 清單末端新增入口：無篩選時顯示、篩選時隱藏
                self.assertEqual(view.list_panel.add_row_btn.winfo_manager(), "grid")
                view.list_panel.filter_var.set("不存在的關鍵字")
                app.update_idletasks()
                self.assertEqual(view.list_panel.add_row_btn.winfo_manager(), "")
                view.list_panel.filter_var.set("")
                app.update_idletasks()
                self.assertEqual(view.list_panel.add_row_btn.winfo_manager(), "grid")

                # 清單有多模式工具時，單模式工具也保留（停用的）模式列，切換不跳版
                view.select_task(multi.id)
                self.assertEqual(view.detail_panel.mode_row.winfo_manager(), "grid")
                view.select_task(single.id)
                self.assertEqual(view.detail_panel.mode_row.winfo_manager(), "grid")
                self.assertEqual(view.detail_panel.mode_menu.cget("state"), "disabled")

                # 差異更新：相同任務重複渲染時，不應再對元件呼叫 configure
                detail = view.detail_panel
                detail.render_task(app.task_manager.get_task(single.id), app.task_manager.get_status(single.id))
                with patch.object(detail.title_lbl, "configure", wraps=detail.title_lbl.configure) as mock_cfg:
                    detail.render_task(app.task_manager.get_task(single.id), app.task_manager.get_status(single.id))
                    self.assertEqual(mock_cfg.call_count, 0)

                # 日誌重載延後執行並合併連續切換
                view.select_task(multi.id)
                view.select_task(single.id)
                self.assertIsNotNone(view._log_reload_after_id)
                deadline = time.time() + 2.0
                while view._log_reload_after_id is not None and time.time() < deadline:
                    app.update()
                    time.sleep(0.01)
                self.assertEqual(view.log_panel.loaded_task_id, single.id)
            finally:
                app.scheduler.stop()
                app.destroy()

    def test_discord_mask_toggle_busy_check_btn_and_close_flushes_settings_and_releases_lock(self) -> None:
        from unittest.mock import MagicMock

        from src.core.tool_installer import ReleaseInfo

        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            fake_instance = MagicMock()
            app = App(project_root=root_dir, single_instance=fake_instance)
            try:
                app.withdraw()
                app.show_tab("settings", settings_section="notifications")
                app.update_idletasks()
                assert app.settings_view is not None

                # M-1: Discord Webhook 輸入框預設遮罩且可切換顯示／隱藏
                notif = app.settings_view.notification_section
                self.assertEqual(notif.discord_entry.cget("show"), "*")
                notif._toggle_dc_url_visibility()
                self.assertEqual(notif.discord_entry.cget("show"), "")
                notif._toggle_dc_url_visibility()
                self.assertEqual(notif.discord_entry.cget("show"), "*")

                # M-4: 工具列在 _busy=True 時收到版本檢查結果，不可重新啟用 check_btn
                assert app.settings_view.tools_section is not None
                row = app.settings_view.tools_section.tool_rows[0]
                row._busy = True
                row.check_btn.configure(state="disabled")
                row._apply_release_info(
                    ReleaseInfo(row.tool.repo, "v9.9.9", "v9.9.9", "2026-12-22", row.tool.homepage, False, ()),
                    [],
                )
                self.assertEqual(row.check_btn.cget("state"), "disabled")
                row._busy = False

                # M-6: 修改設定觸發 600ms 防抖後立即關閉視窗，必須 flush 寫入 settings.json 且釋放單一實例鎖
                app.settings_view.cooldown_var.set("33")
                self.assertIsNotNone(app.settings_view._auto_save_after_id)
                with patch("src.ui.app.shutdown_logging") as mock_shutdown_log:
                    app._on_close()
                    mock_shutdown_log.assert_called_once()
                fake_instance.release.assert_called_once()
                persisted = app.storage.load_settings()
                self.assertEqual(persisted.cooldown_seconds, 33)
            except Exception:
                app.scheduler.stop()
                if app.winfo_exists():
                    app.destroy()
                raise


class TestTaskMetaFormatting(unittest.TestCase):
    def test_format_meta_text_shows_stall_timeout_only_when_enabled(self) -> None:
        from src.ui.components.task_detail_panel import TaskDetailPanel

        t_on = TaskConfig(name="BGI", game="原神", timeout_minutes=40, stall_timeout_minutes=10)
        text_on = TaskDetailPanel.format_meta_text(t_on)
        self.assertIn("超時上限 40 分鐘", text_on)
        self.assertIn("靜默防卡死 10 分鐘", text_on)

        t_off = TaskConfig(name="Custom", game="其他", timeout_minutes=40, stall_timeout_minutes=0)
        text_off = TaskDetailPanel.format_meta_text(t_off)
        self.assertIn("超時上限 40 分鐘", text_off)
        self.assertNotIn("靜默防卡死", text_off)


if __name__ == "__main__":
    unittest.main()
