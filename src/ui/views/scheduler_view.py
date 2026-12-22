"""定時排程管理頁面：每日／每週規則管理、下次執行時間預覽與一鍵測試。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.core.scheduler import SchedulerEngine, compute_next_run
from src.core.task_manager import TaskManager
from src.models import ScheduleRule
from src.ui import icons, theme
from src.ui.dialogs.schedule_dialog import ScheduleDialog


class SchedulerView(ctk.CTkFrame):
    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        task_manager: TaskManager,
        scheduler: SchedulerEngine,
        on_switch_to_dashboard: Callable[[], None],
    ) -> None:
        super().__init__(parent, fg_color=theme.BG_MAIN, bg_color=theme.BG_MAIN, corner_radius=0)
        self.task_manager = task_manager
        self.scheduler = scheduler
        self.on_switch_to_dashboard = on_switch_to_dashboard

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=1)
        self._pipeline_labels: list[theme.FlatLabel] = []
        self._rule_badges: list[ctk.CTkLabel] = []
        self._rule_switches: list[ctk.CTkSwitch] = []
        self._run_now_buttons: list[ctk.CTkButton] = []
        self._rule_widgets: dict[str, dict[str, object]] = {}
        self._empty_add_btn: ctk.CTkButton | None = None
        self._last_scroll_wrap_w: int = 0
        self._last_summary_minute: str = ""
        self._clock_after_id: Optional[str] = None
        self._build_ui()
        self.refresh()
        self._tick_clock()
        self.bind("<Destroy>", self._on_destroy, add=True)

    def _build_ui(self) -> None:
        header = theme.FlatFrame(self, fg_color=theme.BG_MAIN)
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        header.grid_columnconfigure(0, weight=1)

        left = theme.FlatFrame(header, fg_color=theme.BG_MAIN)
        left.grid(row=0, column=0, sticky="w")
        theme.FlatLabel(
            left,
            text="定時排程管理",
            font=(theme.FONT_FAMILY, 22, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        self.clock_label = theme.FlatLabel(
            left,
            text="",
            font=(theme.MONO_FONT_FAMILY, 13),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
        )
        self.clock_label.pack(side="left", padx=(12, 0), pady=(5, 0))

        self.add_btn = ctk.CTkButton(
            header,
            text="新增排程",
            image=icons.get_icon("plus", size=15, color="#FFFCF0"),
            compound="left",
            width=120,
            height=38,
            font=(theme.FONT_FAMILY, 13, "bold"),
            bg_color=theme.BG_MAIN,
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            command=self._open_add_dialog,
        )
        self.add_btn.grid(row=0, column=1, sticky="e")

        # 排程總覽摘要卡（已啟用組數 + 最近下次觸發時間倒數）
        self.summary_card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        self.summary_card.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        self.summary_card.grid_columnconfigure(1, weight=1)

        self.summary_count_lbl = theme.FlatLabel(
            self.summary_card,
            text="已啟用 0 / 0 組定時排程",
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        self.summary_count_lbl.grid(row=0, column=0, sticky="w", padx=(12, 8), pady=8)

        self.summary_next_lbl = theme.FlatLabel(
            self.summary_card,
            text="目前無啟用中的定時排程",
            font=(theme.FONT_FAMILY, 13),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="e",
        )
        self.summary_next_lbl.grid(row=0, column=1, sticky="e", padx=(8, 12), pady=8)

        self.list_scroll = ctk.CTkScrollableFrame(self, fg_color=theme.BG_MAIN, corner_radius=0)
        self.list_scroll.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.list_scroll.grid_columnconfigure(0, weight=1)
        theme.bind_scroll_resize(self.list_scroll, self._on_scroll_resize)

    def _on_scroll_resize(self, event: object) -> None:
        raw_w = getattr(event, "width", 0)
        if raw_w <= 100:
            return
        scaling = self._get_widget_scaling() or 1.0
        logical_w = int(raw_w / scaling)
        if abs(logical_w - self._last_scroll_wrap_w) < 12:
            return
        self._last_scroll_wrap_w = logical_w
        wrap = max(240, logical_w - 64)
        for lbl in self._pipeline_labels:
            if lbl.winfo_exists():
                lbl.configure(wraplength=wrap)

    def _update_summary_bar(self, now: Optional[datetime] = None) -> None:
        ref = now or datetime.now()
        rules = self.scheduler.list_rules()
        enabled_rules = [r for r in rules if r.enabled]
        self.summary_count_lbl.configure(text=f"已啟用 {len(enabled_rules)} / {len(rules)} 組定時排程")

        nearest: Optional[tuple[datetime, ScheduleRule]] = None
        for rule in enabled_rules:
            nxt = compute_next_run(rule, ref)
            if nxt is not None and (nearest is None or nxt < nearest[0]):
                nearest = (nxt, rule)

        if nearest is None:
            self.summary_next_lbl.configure(text="目前無啟用中的定時排程", text_color=theme.TEXT_SECONDARY)
            return

        nxt_dt, nxt_rule = nearest
        delta_min = max(1, int((nxt_dt - ref).total_seconds() // 60))
        hours, mins = divmod(delta_min, 60)
        rel = f"約 {hours} 小時 {mins} 分後" if hours > 0 else f"約 {mins} 分鐘後"
        self.summary_next_lbl.configure(
            text=f"最近觸發：{nxt_rule.name} · {nxt_dt.strftime('%m-%d %H:%M')}（{rel}）",
            text_color=theme.ACCENT,
        )

    def _tick_clock(self) -> None:
        self._clock_after_id = None
        if not self.winfo_exists():
            return
        if self.winfo_ismapped():
            now = datetime.now()
            self.clock_label.configure(text=f"目前時間：{now.strftime('%Y-%m-%d %H:%M:%S')}")
            minute_key = now.strftime("%Y-%m-%d %H:%M")
            if minute_key != self._last_summary_minute:
                self._last_summary_minute = minute_key
                self._update_summary_bar(now)
        self._clock_after_id = self.after(1000, self._tick_clock)

    def cancel_timers(self) -> None:
        if self._clock_after_id is not None:
            try:
                self.after_cancel(self._clock_after_id)
            except Exception:
                pass
            self._clock_after_id = None

    def _on_destroy(self, _event: object = None) -> None:
        self.cancel_timers()

    def apply_theme_colors(self) -> None:
        """免重建即時更新排程頁 Flexoki 強調色系。"""
        self.add_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        self._update_summary_bar()
        if self._empty_add_btn is not None and self._empty_add_btn.winfo_exists():
            self._empty_add_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        for badge in self._rule_badges:
            if badge.winfo_exists():
                badge.configure(fg_color=theme.ACCENT_SOFT, text_color=theme.ACCENT)
        for sw in self._rule_switches:
            if sw.winfo_exists():
                sw.configure(progress_color=theme.ACCENT)
        for btn in self._run_now_buttons:
            if btn.winfo_exists():
                btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER, text_color="#FFFCF0")

    def refresh(self) -> None:
        for child in self.list_scroll.winfo_children():
            child.destroy()
        self._pipeline_labels.clear()
        self._rule_badges.clear()
        self._rule_switches.clear()
        self._run_now_buttons.clear()
        self._rule_widgets.clear()
        self._empty_add_btn = None

        rules = self.scheduler.list_rules()
        task_map = {t.id: t for t in self.task_manager.list_tasks()}
        self._update_summary_bar()

        if not rules:
            empty = ctk.CTkFrame(
                self.list_scroll,
                fg_color=theme.BG_CARD,
                corner_radius=14,
                border_width=1,
                border_color=theme.BORDER_CARD,
            )
            empty.grid(row=0, column=0, sticky="ew", padx=8, pady=24)
            theme.FlatLabel(
                empty,
                text="尚未設定任何定時排程",
                font=(theme.FONT_FAMILY, 17, "bold"),
                fg_color=theme.BG_CARD,
                text_color=theme.TEXT_PRIMARY,
                anchor="center",
            ).pack(pady=(30, 8))
            theme.FlatLabel(
                empty,
                text="你可以設定每日或每週固定時間（例如凌晨 04:05），\n自動依序執行多個遊戲的日常任務，前一個完成才會自動接續下一個。",
                font=(theme.FONT_FAMILY, 13),
                fg_color=theme.BG_CARD,
                text_color=theme.TEXT_SECONDARY,
                anchor="center",
                justify="center",
            ).pack(pady=(0, 18))
            self._empty_add_btn = ctk.CTkButton(
                empty,
                text="建立第一個定時排程",
                image=icons.get_icon("plus", size=14, color="#FFFCF0"),
                compound="left",
                height=36,
                width=196,
                font=(theme.FONT_FAMILY, 13, "bold"),
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                command=self._open_add_dialog,
            )
            self._empty_add_btn.pack(pady=(0, 30))
            return

        now = datetime.now()
        current_wrap = max(240, self._last_scroll_wrap_w - 64) if self._last_scroll_wrap_w > 100 else 460
        for idx, rule in enumerate(rules):
            card = ctk.CTkFrame(
                self.list_scroll,
                fg_color=theme.BG_CARD,
                corner_radius=12,
                border_width=1,
                border_color=theme.BORDER_CARD,
            )
            card.grid(row=idx, column=0, sticky="ew", padx=8, pady=7)
            card.grid_columnconfigure(0, weight=1)

            # 頂部列：名稱 + 頻率時間 + 開關
            top_row = theme.FlatFrame(card, fg_color=theme.BG_CARD)
            top_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
            top_row.grid_columnconfigure(0, weight=1)

            title_wrap = theme.FlatFrame(top_row, fg_color=theme.BG_CARD)
            title_wrap.grid(row=0, column=0, sticky="w")
            title_lbl = theme.FlatLabel(
                title_wrap,
                text=rule.name,
                font=(theme.FONT_FAMILY, 16, "bold"),
                fg_color=theme.BG_CARD,
                text_color=theme.TEXT_PRIMARY if rule.enabled else theme.TEXT_MUTED,
            )
            title_lbl.pack(side="left", padx=(0, 10))
            badge = ctk.CTkLabel(
                title_wrap,
                text=f" {rule.summary_text()} ",
                font=(theme.MONO_FONT_FAMILY, 11, "bold"),
                bg_color=theme.BG_CARD,
                fg_color=theme.ACCENT_SOFT if rule.enabled else theme.BG_CARD_ALT,
                text_color=theme.ACCENT if rule.enabled else theme.TEXT_MUTED,
                corner_radius=6,
                height=24,
            )
            badge.pack(side="left")
            self._rule_badges.append(badge)

            switch_var = ctk.BooleanVar(value=rule.enabled)
            sw = ctk.CTkSwitch(
                top_row,
                text="已啟用" if rule.enabled else "已停用",
                variable=switch_var,
                font=(theme.FONT_FAMILY, 12),
                bg_color=theme.BG_CARD,
                text_color=theme.TEXT_PRIMARY if rule.enabled else theme.TEXT_SECONDARY,
                command=lambda rid=rule.id, var=switch_var: self._toggle_rule(rid, bool(var.get())),
            )
            sw.grid(row=0, column=1, sticky="e")
            self._rule_switches.append(sw)

            # 任務順序管線預覽
            resolved_names = [
                f"{i + 1}. [{task_map[tid].game}] {task_map[tid].name}"
                for i, tid in enumerate(rule.task_ids)
                if tid in task_map
            ]
            pipeline_text = "  →  ".join(resolved_names) if resolved_names else "（未綁定有效任務）"
            pipe_lbl = theme.FlatLabel(
                card,
                text=f"執行順序：{pipeline_text}",
                font=(theme.FONT_FAMILY, 13),
                fg_color=theme.BG_CARD,
                text_color=theme.TEXT_PRIMARY,
                anchor="w",
                wraplength=current_wrap,
                justify="left",
            )
            pipe_lbl.grid(row=1, column=0, sticky="ew", padx=14, pady=(2, 4))
            self._pipeline_labels.append(pipe_lbl)

            # 路徑健檢警示（綁定任務已移除或目標執行檔尚未安裝）
            missing_tasks = [tid for tid in rule.task_ids if tid not in task_map]
            missing_exes: list[str] = []
            for tid in rule.task_ids:
                if tid in task_map:
                    resolved_exe = task_map[tid].resolved_executable_path(base_dir=self.task_manager.project_root)
                    if not resolved_exe or not Path(resolved_exe).exists():
                        missing_exes.append(task_map[tid].name)

            warn_text = ""
            if not rule.task_ids:
                warn_text = " 此排程尚未綁定任何任務"
            elif missing_tasks or missing_exes:
                warn_text = " 部分工具找不到執行檔，請至設定頁下載或重新指定路徑"

            next_row = 2
            if warn_text:
                theme.FlatLabel(
                    card,
                    text=warn_text,
                    image=icons.get_icon("warning", size=14, color=theme.WARNING),
                    compound="left",
                    font=(theme.FONT_FAMILY, 11),
                    fg_color=theme.BG_CARD,
                    text_color=theme.WARNING,
                    anchor="w",
                ).grid(row=next_row, column=0, sticky="ew", padx=16, pady=(0, 4))
                next_row += 1

            # 下次執行與按鈕列
            bottom_row = theme.FlatFrame(card, fg_color=theme.BG_CARD)
            bottom_row.grid(row=next_row, column=0, sticky="ew", padx=16, pady=(4, 14))
            bottom_row.grid_columnconfigure(0, weight=1)

            next_dt = compute_next_run(rule, now)
            next_str = next_dt.strftime("%Y-%m-%d %H:%M") if next_dt else "已停用"
            last_str = rule.last_triggered_at or "尚未觸發"
            meta_lbl = theme.FlatLabel(
                bottom_row,
                text=f"下次預計執行：{next_str}   ·   上次觸發：{last_str}",
                font=(theme.FONT_FAMILY, 12),
                fg_color=theme.BG_CARD,
                text_color=theme.TEXT_SECONDARY,
                anchor="w",
            )
            meta_lbl.grid(row=0, column=0, sticky="w")
            self._rule_widgets[rule.id] = {
                "title": title_lbl,
                "badge": badge,
                "switch": sw,
                "meta": meta_lbl,
                "pipe": pipe_lbl,
            }

            actions = theme.FlatFrame(bottom_row, fg_color=theme.BG_CARD)
            actions.grid(row=0, column=1, sticky="e")

            run_btn = ctk.CTkButton(
                actions,
                text="立即執行",
                image=icons.get_icon("play", size=13, color="#FFFCF0"),
                compound="left",
                width=96,
                height=30,
                font=(theme.FONT_FAMILY, 12, "bold"),
                bg_color=theme.BG_CARD,
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                text_color="#FFFCF0",
                command=lambda rid=rule.id: self._trigger_now(rid),
            )
            run_btn.pack(side="left", padx=(0, 6))
            self._run_now_buttons.append(run_btn)

            ctk.CTkButton(
                actions,
                text="編輯",
                image=icons.get_icon("edit", size=13, color=theme.TEXT_PRIMARY),
                compound="left",
                width=68,
                height=30,
                font=(theme.FONT_FAMILY, 12),
                bg_color=theme.BG_CARD,
                fg_color=theme.NEUTRAL_BTN,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.TEXT_PRIMARY,
                command=lambda r=rule: self._open_edit_dialog(r),
            ).pack(side="left", padx=(0, 6))

            ctk.CTkButton(
                actions,
                text="刪除",
                image=icons.get_icon("trash", size=13, color=theme.DANGER),
                compound="left",
                width=68,
                height=30,
                font=(theme.FONT_FAMILY, 12),
                bg_color=theme.BG_CARD,
                fg_color=theme.NEUTRAL_BTN,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.DANGER,
                border_width=1,
                border_color=theme.BORDER_CARD,
                command=lambda r=rule: self._delete_rule(r),
            ).pack(side="left")

    def _toggle_rule(self, rule_id: str, enabled: bool) -> None:
        self.scheduler.toggle_rule(rule_id, enabled)
        widgets = self._rule_widgets.get(rule_id)
        rule = next((r for r in self.scheduler.list_rules() if r.id == rule_id), None)
        if widgets is None or rule is None:
            self.refresh()
            return
        # 原地更新該排程卡片狀態，避免整頁重建閃爍與捲動位置遺失
        widgets["title"].configure(text_color=theme.TEXT_PRIMARY if enabled else theme.TEXT_MUTED)  # type: ignore[union-attr]
        widgets["badge"].configure(  # type: ignore[union-attr]
            fg_color=theme.ACCENT_SOFT if enabled else theme.BG_CARD_ALT,
            text_color=theme.ACCENT if enabled else theme.TEXT_MUTED,
        )
        widgets["switch"].configure(  # type: ignore[union-attr]
            text="已啟用" if enabled else "已停用",
            text_color=theme.TEXT_PRIMARY if enabled else theme.TEXT_SECONDARY,
        )
        next_dt = compute_next_run(rule, datetime.now())
        next_str = next_dt.strftime("%Y-%m-%d %H:%M") if next_dt else "已停用"
        last_str = rule.last_triggered_at or "尚未觸發"
        widgets["meta"].configure(text=f"下次預計執行：{next_str}   ·   上次觸發：{last_str}")  # type: ignore[union-attr]
        self._update_summary_bar()

    def _trigger_now(self, rule_id: str) -> None:
        count = self.scheduler.trigger_now(rule_id)
        if count <= 0:
            messagebox.showwarning("無法執行", "此排程未包含可立即排入的任務（可能任務已在執行中或已被刪除）。", parent=self.winfo_toplevel())
            return
        self.on_switch_to_dashboard()

    def _open_add_dialog(self) -> None:
        tasks = self.task_manager.list_tasks()
        if not tasks:
            messagebox.showinfo("尚未建立任務", "請先在「任務工作台」新增至少一個自動化工具，再建立排程。", parent=self.winfo_toplevel())
            return

        def _save(rule: ScheduleRule) -> None:
            self.scheduler.add_rule(rule)
            self.refresh()

        ScheduleDialog(self.winfo_toplevel(), tasks=tasks, on_save=_save)

    def _open_edit_dialog(self, rule: ScheduleRule) -> None:
        tasks = self.task_manager.list_tasks()

        def _save(updated: ScheduleRule) -> None:
            self.scheduler.update_rule(updated)
            self.refresh()

        ScheduleDialog(self.winfo_toplevel(), tasks=tasks, on_save=_save, existing_rule=rule)

    def _delete_rule(self, rule: ScheduleRule) -> None:
        if messagebox.askyesno("刪除排程", f"確定要刪除排程「{rule.name}」嗎？", parent=self.winfo_toplevel()):
            self.scheduler.delete_rule(rule.id)
            self.refresh()
