"""新增／編輯定時排程規則對話框（支援每日／每週與多任務順序排列）。"""

from __future__ import annotations

from tkinter import messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.models import WEEKDAY_LABELS, ScheduleRule, TaskConfig
from src.ui import icons, theme


class ScheduleDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        tasks: list[TaskConfig],
        on_save: Callable[[ScheduleRule], None],
        existing_rule: Optional[ScheduleRule] = None,
    ) -> None:
        super().__init__(parent)
        self.tasks = tasks
        self.task_map = {t.id: t for t in tasks}
        self.on_save = on_save
        self.existing_rule = existing_rule
        self.selected_task_ids: list[str] = (
            [tid for tid in existing_rule.task_ids if tid in self.task_map] if existing_rule else []
        )

        self.title("編輯定時排程" if existing_rule else "新增定時排程")
        theme.setup_dialog_window(self, parent, default_w=620, default_h=650, min_w=560, min_h=500)
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=theme.BG_MAIN)

        self._build_ui()
        if existing_rule:
            self._populate(existing_rule)
        self._toggle_weekday_row()
        self._render_selected_tasks()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(30, self._center_on_parent)

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        parent = self.master
        if parent is not None:
            x = max(20, parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2)
            y = max(20, parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 2)
            self.geometry(f"+{x}+{y}")

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # 上半部：基本規則設定
        top_card = ctk.CTkFrame(self, fg_color=theme.BG_CARD, corner_radius=10, border_width=1, border_color=theme.BORDER_CARD)
        top_card.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        top_card.grid_columnconfigure(1, weight=1)

        # 排程名稱
        ctk.CTkLabel(top_card, text="排程名稱 *", font=(theme.FONT_FAMILY, 12, "bold"), text_color=theme.TEXT_PRIMARY).grid(
            row=0, column=0, padx=(14, 8), pady=10, sticky="w"
        )
        self.name_entry = ctk.CTkEntry(top_card, placeholder_text="例如：凌晨四點每日一條龍", font=(theme.FONT_FAMILY, 13))
        self.name_entry.grid(row=0, column=1, padx=(0, 14), pady=10, sticky="ew")

        # 頻率
        ctk.CTkLabel(top_card, text="重複頻率", font=(theme.FONT_FAMILY, 12, "bold"), text_color=theme.TEXT_PRIMARY).grid(
            row=1, column=0, padx=(14, 8), pady=8, sticky="w"
        )
        self.freq_var = ctk.StringVar(value="每日")
        self.freq_seg = ctk.CTkSegmentedButton(
            top_card,
            values=["每日", "每週指定星期"],
            variable=self.freq_var,
            command=lambda _: self._toggle_weekday_row(),
            font=(theme.FONT_FAMILY, 12),
        )
        self.freq_seg.grid(row=1, column=1, padx=(0, 14), pady=8, sticky="w")

        # 星期勾選列
        self.weekday_frame = ctk.CTkFrame(top_card, fg_color="transparent")
        self.weekday_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 8))
        ctk.CTkLabel(self.weekday_frame, text="執行星期：", font=(theme.FONT_FAMILY, 12), text_color=theme.TEXT_SECONDARY).pack(
            side="left", padx=(0, 8)
        )
        self.weekday_vars: list[ctk.BooleanVar] = []
        for idx, label in enumerate(WEEKDAY_LABELS):
            var = ctk.BooleanVar(value=True)
            self.weekday_vars.append(var)
            ctk.CTkCheckBox(
                self.weekday_frame,
                text=label,
                variable=var,
                width=50,
                font=(theme.FONT_FAMILY, 12),
                text_color=theme.TEXT_PRIMARY,
            ).pack(side="left", padx=2)

        # 時間選擇
        ctk.CTkLabel(top_card, text="觸發時間", font=(theme.FONT_FAMILY, 12, "bold"), text_color=theme.TEXT_PRIMARY).grid(
            row=3, column=0, padx=(14, 8), pady=10, sticky="w"
        )
        time_box = ctk.CTkFrame(top_card, fg_color="transparent")
        time_box.grid(row=3, column=1, padx=(0, 14), pady=10, sticky="w")

        self.hour_var = ctk.StringVar(value="04")
        self.minute_var = ctk.StringVar(value="05")
        ctk.CTkOptionMenu(
            time_box,
            values=[f"{h:02d}" for h in range(24)],
            variable=self.hour_var,
            width=72,
            font=(theme.MONO_FONT_FAMILY, 13),
        ).pack(side="left")
        ctk.CTkLabel(time_box, text=" : ", font=(theme.MONO_FONT_FAMILY, 14, "bold"), text_color=theme.TEXT_PRIMARY).pack(
            side="left"
        )
        ctk.CTkOptionMenu(
            time_box,
            values=[f"{m:02d}" for m in range(60)],
            variable=self.minute_var,
            width=72,
            font=(theme.MONO_FONT_FAMILY, 13),
        ).pack(side="left")

        self.enabled_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(
            time_box,
            text="啟用此排程",
            variable=self.enabled_var,
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left", padx=(24, 0))

        # 下半部：順序任務佇列選擇器
        queue_card = ctk.CTkFrame(self, fg_color=theme.BG_CARD, corner_radius=10, border_width=1, border_color=theme.BORDER_CARD)
        queue_card.grid(row=1, column=0, sticky="nsew", padx=18, pady=8)
        queue_card.grid_columnconfigure(0, weight=1)
        queue_card.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            queue_card,
            text="執行任務順序（支援單一任務或多任務依序連跑）",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))

        add_bar = ctk.CTkFrame(queue_card, fg_color="transparent")
        add_bar.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))
        add_bar.grid_columnconfigure(0, weight=1)

        task_choices = [f"[{t.game}] {t.name}" for t in self.tasks] or ["（尚未建立任何任務）"]
        self._choice_to_id = {f"[{t.game}] {t.name}": t.id for t in self.tasks}
        self.add_task_var = ctk.StringVar(value=task_choices[0])
        self.add_task_menu = ctk.CTkOptionMenu(
            add_bar,
            values=task_choices,
            variable=self.add_task_var,
            font=(theme.FONT_FAMILY, 12),
            dropdown_font=(theme.FONT_FAMILY, 12),
        )
        self.add_task_menu.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        ctk.CTkButton(
            add_bar,
            text="加入順序清單",
            image=icons.get_icon("plus", size=13, color="#FFFCF0"),
            compound="left",
            width=122,
            command=self._add_selected_task,
            state="normal" if self.tasks else "disabled",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=0, column=1, padx=(0, 6))

        ctk.CTkButton(
            add_bar,
            text="加入全部",
            width=76,
            command=self._add_all_tasks,
            state="normal" if self.tasks else "disabled",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=0, column=2)

        self.selected_list_frame = ctk.CTkScrollableFrame(queue_card, fg_color=theme.BG_CARD_ALT, corner_radius=8)
        self.selected_list_frame.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self.selected_list_frame.grid_columnconfigure(0, weight=1)

        # 底部按鈕
        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.grid(row=2, column=0, sticky="ew", padx=18, pady=(6, 16))
        btn_bar.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(
            btn_bar,
            text="取消",
            width=100,
            command=self.destroy,
            font=(theme.FONT_FAMILY, 13),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=0, column=1, padx=(0, 10))

        ctk.CTkButton(
            btn_bar,
            text="儲存排程",
            width=120,
            command=self._submit,
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=0, column=2)

    def _populate(self, rule: ScheduleRule) -> None:
        self.name_entry.insert(0, rule.name)
        self.freq_var.set("每週指定星期" if rule.frequency == "weekly" else "每日")
        days = set(rule.normalized_weekdays())
        for idx, var in enumerate(self.weekday_vars):
            var.set(idx in days)
        parts = rule.time_hhmm.split(":")
        if len(parts) == 2:
            self.hour_var.set(parts[0].zfill(2))
            self.minute_var.set(parts[1].zfill(2))
        self.enabled_var.set(rule.enabled)

    def _toggle_weekday_row(self) -> None:
        if self.freq_var.get() == "每週指定星期":
            self.weekday_frame.grid()
        else:
            self.weekday_frame.grid_remove()

    def _add_selected_task(self) -> None:
        tid = self._choice_to_id.get(self.add_task_var.get())
        if not tid:
            return
        if tid in self.selected_task_ids:
            messagebox.showinfo("提示", "此任務已在執行順序清單中。", parent=self)
            return
        self.selected_task_ids.append(tid)
        self._render_selected_tasks()

    def _add_all_tasks(self) -> None:
        added = False
        for task in self.tasks:
            if task.id not in self.selected_task_ids:
                self.selected_task_ids.append(task.id)
                added = True
        if added:
            self._render_selected_tasks()

    def _move_task(self, idx: int, delta: int) -> None:
        target = idx + delta
        if 0 <= target < len(self.selected_task_ids):
            self.selected_task_ids[idx], self.selected_task_ids[target] = (
                self.selected_task_ids[target],
                self.selected_task_ids[idx],
            )
            self._render_selected_tasks()

    def _remove_task(self, idx: int) -> None:
        if 0 <= idx < len(self.selected_task_ids):
            self.selected_task_ids.pop(idx)
            self._render_selected_tasks()

    def _render_selected_tasks(self) -> None:
        for child in self.selected_list_frame.winfo_children():
            child.destroy()

        if not self.selected_task_ids:
            ctk.CTkLabel(
                self.selected_list_frame,
                text="請從上方選擇至少一個任務加入排程清單",
                font=(theme.FONT_FAMILY, 12),
                text_color=theme.TEXT_SECONDARY,
            ).grid(row=0, column=0, pady=24)
            return

        for idx, tid in enumerate(self.selected_task_ids):
            task = self.task_map.get(tid)
            if task is None:
                continue
            row_frame = ctk.CTkFrame(self.selected_list_frame, fg_color=theme.BG_CARD, corner_radius=8)
            row_frame.grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
            row_frame.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(
                row_frame,
                text=f"#{idx + 1}",
                width=32,
                font=(theme.MONO_FONT_FAMILY, 12, "bold"),
                text_color=theme.ACCENT,
            ).grid(row=0, column=0, padx=(10, 4), pady=8)

            ctk.CTkLabel(
                row_frame,
                text=f"[{task.game}] {task.name}",
                font=(theme.FONT_FAMILY, 12),
                text_color=theme.TEXT_PRIMARY,
                anchor="w",
            ).grid(row=0, column=1, sticky="ew", padx=4, pady=8)

            ctk.CTkButton(
                row_frame,
                text="",
                image=icons.get_icon("arrow-up", size=13, color=theme.TEXT_PRIMARY),
                width=30,
                height=26,
                command=lambda i=idx: self._move_task(i, -1),
                state="normal" if idx > 0 else "disabled",
                fg_color=theme.NEUTRAL_BTN,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.TEXT_PRIMARY,
            ).grid(row=0, column=2, padx=2)

            ctk.CTkButton(
                row_frame,
                text="",
                image=icons.get_icon("arrow-down", size=13, color=theme.TEXT_PRIMARY),
                width=30,
                height=26,
                command=lambda i=idx: self._move_task(i, 1),
                state="normal" if idx < len(self.selected_task_ids) - 1 else "disabled",
                fg_color=theme.NEUTRAL_BTN,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.TEXT_PRIMARY,
            ).grid(row=0, column=3, padx=2)

            ctk.CTkButton(
                row_frame,
                text="",
                image=icons.get_icon("x", size=13, color="#FFFCF0"),
                width=30,
                height=26,
                command=lambda i=idx: self._remove_task(i),
                fg_color=theme.DANGER,
                hover_color=theme.DANGER_HOVER,
            ).grid(row=0, column=4, padx=(2, 8))

    def _submit(self) -> None:
        name = self.name_entry.get().strip()
        if not name:
            messagebox.showwarning("欄位未完成", "請輸入排程名稱。", parent=self)
            return
        if not self.selected_task_ids:
            messagebox.showwarning("欄位未完成", "請至少加入一個要執行的任務。", parent=self)
            return

        frequency = "weekly" if self.freq_var.get() == "每週指定星期" else "daily"
        weekdays = [i for i, var in enumerate(self.weekday_vars) if var.get()]
        if frequency == "weekly" and not weekdays:
            messagebox.showwarning("欄位未完成", "請至少勾選一個執行星期。", parent=self)
            return

        rule = ScheduleRule(
            id=self.existing_rule.id if self.existing_rule else ScheduleRule().id,
            name=name,
            enabled=bool(self.enabled_var.get()),
            task_ids=list(self.selected_task_ids),
            frequency=frequency,
            weekdays=weekdays if frequency == "weekly" else [0, 1, 2, 3, 4, 5, 6],
            time_hhmm=f"{self.hour_var.get()}:{self.minute_var.get()}",
        )
        self.on_save(rule)
        self.destroy()
