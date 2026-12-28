"""MaaEnd (MXU) 風格雙欄一體化任務工作台（Nexora V1.2.4）：

- 左欄（GameListPanel）：遊戲實例垂直列表（差異更新、即時篩選、上下排序、Hover 回饋、佇列提示與末端新增入口）
- 右欄上方（TaskDetailPanel）：選中遊戲控制面板（快捷啟動模式切換、啟動每日、即時耗時、日誌開關與原工具介面）
- 右欄下方（LogPanel）：可開關即時日誌流（5000 行上限、批次插入、層級/關鍵字搜尋、複製與匯出）
"""

from __future__ import annotations

from pathlib import Path
import threading
from tkinter import messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.core.machine_profiles import MachineProfileManager
from src.core.scheduler import SchedulerEngine
from src.core.task_manager import TaskManager
from src.models import LogEntry, TaskConfig, TaskStatus
from src.ui import theme
from src.ui.components.game_list_panel import GameListPanel, GameListRow
from src.ui.components.log_panel import LogPanel, MAX_DISPLAYED_LOG_LINES
from src.ui.components.task_detail_panel import TaskDetailPanel
from src.ui.ui_dispatch import post_to_ui, run_if_alive
from src.ui.dialogs.task_dialog import TaskDialog
from src.utils.win_admin import open_in_explorer

__all__ = ["GameListRow", "MAX_DISPLAYED_LOG_LINES", "WorkbenchView"]

# 右欄垂直分配：先保留各自最小高度，剩餘空間詳情與日誌約 2：1
_DETAIL_ROW_WEIGHT = 2
_LOG_ROW_WEIGHT = 1
_DETAIL_MIN_HEIGHT = 280
_LOG_MIN_HEIGHT = 150
_LOG_RELOAD_DELAY_MS = 10  # 切換遊戲後延後重載日誌，讓詳情面板先完成繪製


class WorkbenchView(ctk.CTkFrame):
    """MaaEnd 風格雙欄任務工作台主頁面（組合左列表、右上詳情、右下日誌三個獨立元件）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        task_manager: TaskManager,
        scheduler: SchedulerEngine,
        logs_dir: Path,
        machine_profiles: Optional[MachineProfileManager],
        on_open_hub: Callable[[], None],
        on_tasks_mutated: Callable[[], None],
        initial_log_visible: bool = True,
        on_log_visibility_changed: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(parent, fg_color=theme.BG_MAIN, bg_color=theme.BG_MAIN, corner_radius=0)
        self.task_manager = task_manager
        self.scheduler = scheduler
        self.logs_dir = logs_dir
        self.machine_profiles = machine_profiles
        self.on_open_hub = on_open_hub
        self.on_tasks_mutated = on_tasks_mutated
        self._on_log_visibility_changed = on_log_visibility_changed
        self._log_visible: bool = bool(initial_log_visible)

        self.selected_task_id: Optional[str] = None
        self._log_reload_after_id: Optional[str] = None

        # 兩欄：左側遊戲清單；右側上方詳情面板、下方即時日誌（可隱藏）
        self.grid_columnconfigure(0, weight=0, minsize=220)
        self.grid_columnconfigure(1, weight=1, minsize=380)
        self.grid_rowconfigure(0, weight=1)

        self.right_col = ctk.CTkFrame(self, fg_color=theme.BG_MAIN, corner_radius=0)
        self.right_col.grid(row=0, column=1, sticky="nsew", padx=(3, 6), pady=6)
        self.right_col.grid_columnconfigure(0, weight=1)
        self.right_col.grid_rowconfigure(0, weight=_DETAIL_ROW_WEIGHT, minsize=_DETAIL_MIN_HEIGHT)
        self.right_col.grid_rowconfigure(1, weight=_LOG_ROW_WEIGHT, minsize=_LOG_MIN_HEIGHT)

        self.list_panel = GameListPanel(
            self,
            on_select=self.select_task,
            on_add=self._open_add_dialog,
            on_open_hub=self.on_open_hub,
            on_detect_games=self._auto_detect_local_games,
            on_run_all=self._run_all_tasks,
            on_stop_all=self._stop_all,
            on_move=self._move_selected_task,
            project_root=self.task_manager.project_root,
        )
        self.list_panel.grid(row=0, column=0, sticky="nsew", padx=(6, 3), pady=6)

        self.detail_panel = TaskDetailPanel(
            self.right_col,
            project_root=self.task_manager.project_root,
            on_toggle_daily=self._toggle_daily_selected,
            on_open_settings_gui=self._open_page_settings_selected,
            on_open_folder=self._open_selected_folder,
            on_edit=self._edit_selected,
            on_delete=self._delete_selected,
            on_select_mode=self._on_select_mode,
            on_toggle_log=self.toggle_log_panel,
        )
        self.detail_panel.grid(row=0, column=0, sticky="nsew")

        self.log_panel = LogPanel(
            self.right_col,
            get_selected_task_id=lambda: self.selected_task_id,
            get_logs=self.task_manager.get_logs,
            on_clear=self._clear_logs,
            on_export=self._export_logs,
            on_close=lambda: self.set_log_visible(False),
        )
        self.log_panel.grid(row=1, column=0, sticky="nsew", pady=(6, 0))

        self.set_log_visible(self._log_visible, notify=False)
        self.refresh()

    # ------------------------------------------------------------------
    # 相容屬性（保留與既有介面與測試的相容性）
    # ------------------------------------------------------------------
    @property
    def _rows(self) -> dict[str, GameListRow]:
        return self.list_panel.rows

    @property
    def daily_btn(self) -> ctk.CTkButton:
        return self.detail_panel.daily_btn

    @property
    def log_search_var(self) -> ctk.StringVar:
        return self.log_panel.log_search_var

    @property
    def _displayed_log_count(self) -> int:
        return self.log_panel.displayed_log_count

    def _reload_logs(self) -> None:
        self.log_panel.reload()

    def focus_log_search(self) -> None:
        if not self._log_visible:
            self.set_log_visible(True)
        self.log_panel.focus_search()

    def toggle_log_panel(self) -> None:
        self.set_log_visible(not self._log_visible)

    def set_log_visible(self, visible: bool, notify: bool = True) -> None:
        self._log_visible = bool(visible)
        if self._log_visible:
            self.right_col.grid_rowconfigure(0, weight=_DETAIL_ROW_WEIGHT, minsize=_DETAIL_MIN_HEIGHT)
            self.right_col.grid_rowconfigure(1, weight=_LOG_ROW_WEIGHT, minsize=_LOG_MIN_HEIGHT)
            self.log_panel.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        else:
            self.log_panel.grid_remove()
            self.right_col.grid_rowconfigure(0, weight=1, minsize=_DETAIL_MIN_HEIGHT)
            self.right_col.grid_rowconfigure(1, weight=0, minsize=0)
        self.detail_panel.set_log_visible_state(self._log_visible)
        if notify and self._on_log_visibility_changed is not None:
            self._on_log_visibility_changed(self._log_visible)

    def apply_theme_colors(self) -> None:
        """免重建即時更新本頁面 Flexoki 強調色系。"""
        task = self.task_manager.get_task(self.selected_task_id) if self.selected_task_id else None
        status = self.task_manager.get_status(task.id) if task is not None else None
        self.list_panel.apply_theme_colors(self.selected_task_id)
        self.detail_panel.apply_theme_colors(task, status)
        self.log_panel.apply_theme_colors()

    # ------------------------------------------------------------------
    # 資料刷新與選取切換
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        tasks = self.task_manager.list_tasks()
        if not tasks:
            self.selected_task_id = None
        elif self.selected_task_id not in {t.id for t in tasks}:
            self.selected_task_id = tasks[0].id

        self.list_panel.render_tasks(tasks, self.selected_task_id, self.task_manager.get_status)
        self.detail_panel.set_reserve_mode_row(any(len(t.get_modes()) > 1 for t in tasks))
        self._render_selected_detail()
        if self.log_panel.loaded_task_id != self.selected_task_id or (
            self.selected_task_id is None and self.log_panel.displayed_log_count == 0
        ):
            self.log_panel.reload()
        self._update_global_buttons()
        self.tick_runtime_ui()

    def select_task(self, task_id: str) -> None:
        if self.selected_task_id == task_id and self.list_panel.rows:
            return
        self.selected_task_id = task_id
        self.list_panel.set_selected(task_id)
        self._render_selected_detail()
        self.tick_runtime_ui()
        self._schedule_log_reload()

    def _schedule_log_reload(self) -> None:
        """延後重載日誌：先讓詳情面板完成繪製，再填入日誌；連續快速切換只會重載最後一次。"""
        if self._log_reload_after_id is not None:
            try:
                self.after_cancel(self._log_reload_after_id)
            except Exception:
                pass
        self._log_reload_after_id = self.after(_LOG_RELOAD_DELAY_MS, self._run_scheduled_log_reload)

    def _run_scheduled_log_reload(self) -> None:
        self._log_reload_after_id = None
        if self.winfo_exists():
            self.log_panel.reload()

    def _move_selected_task(self, delta: int) -> None:
        if not self.selected_task_id:
            return
        if self.task_manager.move_task(self.selected_task_id, delta):
            self.refresh()
            self.on_tasks_mutated()

    def _on_select_mode(self, mode_label: str) -> None:
        if not self.selected_task_id:
            return
        self.task_manager.set_task_mode(self.selected_task_id, mode_label)
        self._render_selected_detail()

    def tick_runtime_ui(self) -> None:
        snap = self.task_manager.get_runtime_snapshot()
        running_elapsed = snap["running_elapsed"]
        queue_ids = snap["queue_ids"]
        cooldown_rem = float(snap["cooldown_remaining"])
        self.list_panel.update_queue_banner(len(queue_ids), cooldown_rem)
        if self.selected_task_id:
            task = self.task_manager.get_task(self.selected_task_id)
            status = self.task_manager.get_status(self.selected_task_id)
            self.detail_panel.update_runtime(task, status, running_elapsed.get(self.selected_task_id))

    def _render_selected_detail(self) -> None:
        task = self.task_manager.get_task(self.selected_task_id) if self.selected_task_id else None
        status = self.task_manager.get_status(task.id) if task is not None else None
        self.detail_panel.render_task(task, status)

    def _update_global_buttons(self) -> None:
        self.list_panel.update_global_buttons(
            has_tasks=bool(self.task_manager.list_tasks()),
            has_active=self.task_manager.has_active_tasks(),
        )

    # ------------------------------------------------------------------
    # 執行控制（啟動每日 / 開啟頁面設定 / 本機偵測 / 全體控制）
    # ------------------------------------------------------------------
    def _toggle_daily_selected(self) -> None:
        if not self.selected_task_id:
            return
        task = self.task_manager.get_task(self.selected_task_id)
        if task is None:
            return
        status = self.task_manager.get_status(self.selected_task_id)
        if status in {TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.STOPPING}:
            self.task_manager.stop_task(self.selected_task_id)
        else:
            modes = task.get_modes()
            target_mode = task.active_mode() if modes else None
            has_cli = any(m.arguments.strip() for m in modes)
            is_gui_only = bool(target_mode is not None and not target_mode.arguments.strip() and has_cli)
            ok, msg = self.task_manager.start_task(
                task.id,
                mode_override=target_mode,
                skip_post_kill=is_gui_only,
            )
            if not ok:
                messagebox.showinfo("提示", msg, parent=self.winfo_toplevel())
        self._update_global_buttons()

    def _open_page_settings_selected(self) -> None:
        if not self.selected_task_id:
            return
        task = self.task_manager.get_task(self.selected_task_id)
        if task is None:
            return
        gui_mode = task.resolve_settings_gui_mode()
        ok, msg = self.task_manager.start_task(task.id, mode_override=gui_mode, skip_post_kill=True)
        if not ok:
            messagebox.showinfo("提示", msg, parent=self.winfo_toplevel())
        self._update_global_buttons()

    def _auto_detect_local_games(self) -> None:
        if self.machine_profiles is None:
            return
        self.list_panel.set_detecting(True)

        def _worker() -> None:
            try:
                # 只補空白或已失效的路徑；仍有效的手動設定一律保留。
                found = self.machine_profiles.auto_detect_and_apply(overwrite_existing=False)
                # 背景執行緒不得直接操作 Tk：結果交回主執行緒佇列處理
                post_to_ui(lambda: run_if_alive(self, lambda: self._on_detect_done(found)))
            except Exception as exc:
                err = str(exc)

                def _on_error() -> None:
                    self.list_panel.set_detecting(False)
                    messagebox.showerror("偵測失敗", err, parent=self.winfo_toplevel())

                post_to_ui(lambda: run_if_alive(self, _on_error))

        threading.Thread(target=_worker, name="DetectGames", daemon=True).start()

    def _on_detect_done(self, found: dict[str, str]) -> None:
        self.list_panel.set_detecting(False)
        self._render_selected_detail()
        machine = self.machine_profiles.machine_id if self.machine_profiles else "本機"
        if not found:
            messagebox.showinfo(
                "偵測結果",
                f"在電腦「{machine}」的常見遊戲目錄與登錄檔中未找到遊戲主程式。\n您可點選「開啟頁面設定」於原工具介面內指定遊戲路徑。",
                parent=self.winfo_toplevel(),
            )
            return
        summary = "\n".join(f"• {tid}: {path}" for tid, path in found.items())
        messagebox.showinfo(
            "本機遊戲路徑偵測完成",
            f"已為電腦「{machine}」自動偵測並寫入以下 {len(found)} 款遊戲路徑：\n\n{summary}",
            parent=self.winfo_toplevel(),
        )

    def _run_all_tasks(self) -> None:
        tasks = self.task_manager.list_tasks()
        if not tasks:
            return
        if self.task_manager.settings.serialize_execution:
            mode_text = "依序排入執行（前一個結束並冷卻後自動啟動下一個）"
        else:
            mode_text = "同時啟動（已關閉防衝突排隊，與手動啟動相同）"
        if not messagebox.askyesno(
            "全部依序啟動每日",
            f"即將{mode_text}全部 {len(tasks)} 個遊戲工具的每日任務。\n確定開始嗎？",
            parent=self.winfo_toplevel(),
        ):
            return
        for task in tasks:
            daily_mode = task.resolve_daily_mode()
            if daily_mode is not None:
                self.task_manager.set_task_mode(task.id, daily_mode.label)
        self.task_manager.enqueue_tasks([t.id for t in tasks], reason="手動全部依序啟動每日")
        self._update_global_buttons()

    def _stop_all(self) -> None:
        if not self.task_manager.has_active_tasks():
            return
        if messagebox.askyesno("全部停止", "確定要強制停止所有執行中與排隊中的自動化任務嗎？", parent=self.winfo_toplevel()):
            self.task_manager.stop_all()
            self._update_global_buttons()

    def _open_selected_folder(self) -> None:
        task = self.task_manager.get_task(self.selected_task_id) if self.selected_task_id else None
        if task is None:
            return
        target = task.resolved_executable_path(base_dir=self.task_manager.project_root) or task.resolved_working_dir(
            base_dir=self.task_manager.project_root
        )
        if not open_in_explorer(target):
            messagebox.showwarning("無法開啟", f"找不到路徑：{target}", parent=self.winfo_toplevel())

    def _open_add_dialog(self) -> None:
        def _save(task: TaskConfig) -> None:
            self.task_manager.add_task(task)
            self.selected_task_id = task.id
            self.refresh()
            self.on_tasks_mutated()

        TaskDialog(self.winfo_toplevel(), on_save=_save, existing_games=self.task_manager.get_games())

    def _edit_selected(self) -> None:
        task = self.task_manager.get_task(self.selected_task_id) if self.selected_task_id else None
        if task is None:
            return

        def _save(updated: TaskConfig) -> None:
            self.task_manager.update_task(updated)
            self.refresh()
            self.on_tasks_mutated()

        TaskDialog(
            self.winfo_toplevel(),
            on_save=_save,
            existing_task=task,
            existing_games=self.task_manager.get_games(),
        )

    def _delete_selected(self) -> None:
        task = self.task_manager.get_task(self.selected_task_id) if self.selected_task_id else None
        if task is None:
            return
        if self.task_manager.get_status(task.id) in {TaskStatus.RUNNING, TaskStatus.STOPPING}:
            messagebox.showwarning("無法刪除", "任務正在執行中，請先停止後再刪除。", parent=self.winfo_toplevel())
            return
        if not messagebox.askyesno(
            "確認刪除",
            f"確定要從清單移除「{task.name}」嗎？\n（僅移除啟動器項目，不會刪除 tools/ 內的實體檔案）",
            parent=self.winfo_toplevel(),
        ):
            return
        if self.task_manager.delete_task(task.id):
            self.scheduler.prune_deleted_task(task.id)
            self.refresh()
            self.on_tasks_mutated()

    # ------------------------------------------------------------------
    # 事件回呼與日誌操作
    # ------------------------------------------------------------------
    def handle_status_event(
        self,
        task_id: str,
        status: TaskStatus,
        last_run_at: Optional[str],
        last_exit_code: Optional[int],
    ) -> None:
        self.list_panel.update_row_status(task_id, status)
        if task_id == self.selected_task_id:
            task = self.task_manager.get_task(task_id)
            if task is not None:
                self.detail_panel.update_status(task, status, last_exit_code=last_exit_code)
        self._update_global_buttons()
        self.tick_runtime_ui()

    def append_log_entries(self, entries: list[LogEntry]) -> None:
        self.log_panel.append_entries(entries)

    def _clear_logs(self) -> None:
        if not self.selected_task_id:
            return
        self.task_manager.clear_logs(self.selected_task_id)
        self.log_panel.reload()

    def _export_logs(self) -> None:
        if not self.selected_task_id:
            return
        if not self.task_manager.get_logs(self.selected_task_id):
            messagebox.showinfo("提示", "目前沒有可匯出的日誌紀錄。", parent=self.winfo_toplevel())
            return
        out = self.task_manager.export_logs(self.selected_task_id, self.logs_dir)
        if messagebox.askyesno("匯出成功", f"日誌已儲存至：\n{out}\n\n是否開啟檔案位置？", parent=self.winfo_toplevel()):
            open_in_explorer(str(out))
