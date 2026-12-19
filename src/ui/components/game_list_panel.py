"""任務工作台左欄：遊戲實例垂直列表（支援差異更新、Hover 回饋與批次啟動／停止）。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional
import customtkinter as ctk

from src.models import TaskConfig, TaskStatus
from src.ui import icons, theme


class GameListRow(ctk.CTkFrame):
    """左側 MaaEnd 風格單行遊戲實例項目（支援 Hover 回饋與差異更新）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        task: TaskConfig,
        status: TaskStatus,
        selected: bool,
        on_select: Callable[[str], None],
        project_root: Optional[Path] = None,
    ) -> None:
        row_bg = theme.BG_ROW_SELECTED if selected else theme.BG_CARD
        super().__init__(
            parent,
            fg_color=row_bg,
            corner_radius=8,
            border_width=1 if selected else 0,
            border_color=theme.ACCENT if selected else theme.BORDER_CARD,
        )
        self.task = task
        self.on_select = on_select
        self._project_root = project_root
        self._status = status
        self._selected = selected
        self._hovered = False

        self.grid_columnconfigure(1, weight=1)

        vis = icons.get_game_visual(task.game, task.catalog_id)
        exe_path = task.resolved_executable_path(base_dir=self._project_root)
        self._has_app_icon = icons.has_game_app_icon(task.game, task.catalog_id, executable_path=exe_path)
        icon_size = 30 if self._has_app_icon else 18
        icon_fg = row_bg if self._has_app_icon else vis.soft_bg
        self.game_icon_lbl = ctk.CTkLabel(
            self,
            text="",
            image=icons.get_game_icon(task.game, task.catalog_id, size=icon_size, executable_path=exe_path),
            width=30,
            height=30,
            corner_radius=0 if self._has_app_icon else 7,
            bg_color=row_bg,
            fg_color=icon_fg,
            cursor="hand2",
        )
        self.game_icon_lbl.grid(row=0, column=0, rowspan=2, padx=(6, 7), pady=5)

        self.game_lbl = theme.FlatLabel(
            self,
            text=theme.truncate_display_width(task.game, 16),
            font=(theme.FONT_FAMILY, 14, "bold"),
            fg_color=row_bg,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
            cursor="hand2",
        )
        self.game_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 3), pady=(4, 0))

        short_name = theme.truncate_display_width(task.name, 14)
        self.sub_lbl = theme.FlatLabel(
            self,
            text=f"{short_name} · {status.label}",
            font=(theme.FONT_FAMILY, 12),
            fg_color=row_bg,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            cursor="hand2",
        )
        self.sub_lbl.grid(row=1, column=1, sticky="ew", padx=(0, 3), pady=(0, 4))

        self.dot = theme.FlatLabel(
            self,
            text="●",
            font=(theme.FONT_FAMILY, 11),
            fg_color=row_bg,
            text_color=theme.STATUS_COLORS.get(status, "#6B7280"),
            anchor="center",
            cursor="hand2",
        )
        self.dot.grid(row=0, column=2, rowspan=2, padx=(2, 6), pady=5)

        self.configure(cursor="hand2")
        for widget in (self, self.game_icon_lbl, self.dot, self.game_lbl, self.sub_lbl):
            widget.bind("<Button-1>", self._handle_click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
        for widget in (self, self.game_icon_lbl, self.game_lbl, self.sub_lbl):
            theme.attach_tooltip(
                widget,
                lambda: f"[{self.task.game}] {self.task.name} · {self._status.label}",
                delay_ms=450,
            )

    def _handle_click(self, _event: object) -> None:
        self.on_select(self.task.id)

    def _apply_bg(self) -> None:
        if self._selected:
            row_bg = theme.BG_ROW_SELECTED
        elif self._hovered:
            row_bg = theme.BG_CARD_ALT
        else:
            row_bg = theme.BG_CARD
        self.configure(
            fg_color=row_bg,
            border_width=1 if self._selected else 0,
            border_color=theme.ACCENT if self._selected else theme.BORDER_CARD,
        )
        self.game_icon_lbl.configure(bg_color=row_bg, fg_color=row_bg if self._has_app_icon else icons.get_game_visual(self.task.game, self.task.catalog_id).soft_bg)
        self.dot.configure(fg_color=row_bg)
        self.game_lbl.configure(fg_color=row_bg)
        self.sub_lbl.configure(fg_color=row_bg)

    def _on_enter(self, _event: object) -> None:
        if not self._hovered:
            self._hovered = True
            if not self._selected:
                self._apply_bg()

    def _on_leave(self, _event: object) -> None:
        if self._hovered:
            self._hovered = False
            if not self._selected:
                self._apply_bg()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._apply_bg()

    def update_task(self, task: TaskConfig, status: TaskStatus) -> None:
        self.task = task
        vis = icons.get_game_visual(task.game, task.catalog_id)
        exe_path = task.resolved_executable_path(base_dir=self._project_root)
        self._has_app_icon = icons.has_game_app_icon(task.game, task.catalog_id, executable_path=exe_path)
        icon_size = 30 if self._has_app_icon else 18
        row_bg = theme.BG_ROW_SELECTED if self._selected else (theme.BG_CARD_ALT if self._hovered else theme.BG_CARD)
        self.game_icon_lbl.configure(
            image=icons.get_game_icon(task.game, task.catalog_id, size=icon_size, executable_path=exe_path),
            corner_radius=0 if self._has_app_icon else 7,
            fg_color=row_bg if self._has_app_icon else vis.soft_bg,
        )
        self.game_lbl.configure(text=theme.truncate_display_width(task.game, 16))
        self.update_status(status)

    def update_status(self, status: TaskStatus) -> None:
        self._status = status
        color = theme.STATUS_COLORS.get(status, "#6B7280")
        self.dot.configure(text_color=color)
        short_name = theme.truncate_display_width(self.task.name, 14)
        self.sub_lbl.configure(text=f"{short_name} · {status.label}")


class GameListPanel(ctk.CTkFrame):
    """任務工作台左欄容器：遊戲實例列表、空狀態導引與底部全域動作按鈕。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        on_select: Callable[[str], None],
        on_add: Callable[[], None],
        on_open_hub: Callable[[], None],
        on_detect_games: Callable[[], None],
        on_run_all: Callable[[], None],
        on_stop_all: Callable[[], None],
        on_move: Optional[Callable[[int], None]] = None,
        project_root: Optional[Path] = None,
    ) -> None:
        super().__init__(
            parent,
            width=216,
            fg_color=theme.BG_CARD,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        self.on_select = on_select
        self.on_open_hub = on_open_hub
        self._on_move = on_move
        self._project_root = project_root
        self.rows: dict[str, GameListRow] = {}
        self._ordered_tasks: list[TaskConfig] = []
        self._selected_task_id: Optional[str] = None
        self._empty_widgets: list[ctk.CTkBaseClass] = []
        self._empty_hub_btn: Optional[ctk.CTkButton] = None
        self._no_match_lbl: Optional[theme.FlatLabel] = None

        self.grid_propagate(False)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        head.grid_columnconfigure(0, weight=1)

        self.title_lbl = theme.FlatLabel(
            head,
            text="遊戲清單",
            font=(theme.FONT_FAMILY, 15, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
        )
        self.title_lbl.grid(row=0, column=0, sticky="w")

        head_btns = theme.FlatFrame(head, fg_color=theme.BG_CARD)
        head_btns.grid(row=0, column=1, sticky="e")

        self.move_up_btn = theme.FlatButton(
            head_btns,
            text="",
            image=icons.get_icon("arrow-up", size=13, color=theme.TEXT_PRIMARY),
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=5,
            pady=4,
            state="disabled",
            command=lambda: self._on_move(-1) if self._on_move else None,
        )
        self.move_up_btn.pack(side="left", padx=(0, 3))
        theme.attach_tooltip(self.move_up_btn, "上移選中項目（調整依序啟動順序）")

        self.move_down_btn = theme.FlatButton(
            head_btns,
            text="",
            image=icons.get_icon("arrow-down", size=13, color=theme.TEXT_PRIMARY),
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=5,
            pady=4,
            state="disabled",
            command=lambda: self._on_move(1) if self._on_move else None,
        )
        self.move_down_btn.pack(side="left", padx=(0, 3))
        theme.attach_tooltip(self.move_down_btn, "下移選中項目（調整依序啟動順序）")

        self.add_btn = theme.FlatButton(
            head_btns,
            text="",
            image=icons.get_icon("plus", size=13, color=theme.TEXT_PRIMARY),
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=5,
            pady=4,
            command=on_add,
        )
        self.add_btn.pack(side="left")
        theme.attach_tooltip(self.add_btn, "新增自訂遊戲自動化工具或腳本")

        self.filter_var = ctk.StringVar(value="")
        self.filter_entry = ctk.CTkEntry(
            self,
            textvariable=self.filter_var,
            placeholder_text="篩選遊戲或工具...",
            height=32,
            font=(theme.FONT_FAMILY, 13),
            bg_color=theme.BG_CARD,
        )
        self.filter_entry.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 4))
        self.filter_var.trace_add("write", lambda *_: self._apply_filter())

        self.scroll = ctk.CTkScrollableFrame(self, fg_color=theme.BG_CARD, corner_radius=0)
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=2, pady=(0, 2))
        self.scroll.grid_columnconfigure(0, weight=1)

        # 清單末端的新增入口：把清單下方的空白變成可點擊的新增工具列（無篩選條件時才顯示）
        self.add_row_btn = ctk.CTkButton(
            self.scroll,
            text="＋ 新增工具",
            height=40,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color="transparent",
            hover_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            border_width=1,
            border_color=theme.BORDER_CARD,
            command=on_add,
        )

        self.queue_banner = theme.FlatLabel(
            self,
            text="",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.ACCENT_SOFT,
            text_color=theme.ACCENT,
            anchor="center",
            padx=6,
            pady=4,
            wraplength=192,
        )
        self.queue_banner.grid(row=3, column=0, sticky="ew", padx=6, pady=(0, 4))
        self.queue_banner.grid_remove()

        foot = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        foot.grid(row=4, column=0, sticky="ew", padx=6, pady=(2, 6))
        foot.grid_columnconfigure(0, weight=1)

        self.detect_btn = ctk.CTkButton(
            foot,
            text="自動偵測遊戲",
            image=icons.get_icon("search", size=15, color=theme.TEXT_PRIMARY),
            compound="left",
            height=34,
            font=(theme.FONT_FAMILY, 13),
            bg_color=theme.BG_CARD,
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=on_detect_games,
        )
        self.detect_btn.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.run_all_btn = ctk.CTkButton(
            foot,
            text="全部依序執行",
            image=icons.get_icon("play", size=15, color="#FFFCF0"),
            compound="left",
            height=38,
            font=(theme.FONT_FAMILY, 14, "bold"),
            bg_color=theme.BG_CARD,
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            command=on_run_all,
        )
        self.run_all_btn.grid(row=1, column=0, sticky="ew", pady=(0, 4))

        self.stop_all_btn = ctk.CTkButton(
            foot,
            text="全部停止",
            image=icons.get_icon("stop", size=15, color=theme.DANGER),
            compound="left",
            height=34,
            font=(theme.FONT_FAMILY, 13),
            bg_color=theme.BG_CARD,
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.DANGER,
            border_width=1,
            border_color=theme.BORDER_CARD,
            command=on_stop_all,
        )
        self.stop_all_btn.grid(row=2, column=0, sticky="ew")

    def _clear_empty_state(self) -> None:
        for w in self._empty_widgets:
            if w.winfo_exists():
                w.destroy()
        self._empty_widgets.clear()
        self._empty_hub_btn = None

    def _clear_no_match(self) -> None:
        if self._no_match_lbl is not None:
            if self._no_match_lbl.winfo_exists():
                self._no_match_lbl.destroy()
            self._no_match_lbl = None

    def _update_move_buttons(self) -> None:
        if self._on_move is None or self.filter_var.get().strip():
            self.move_up_btn.configure(state="disabled")
            self.move_down_btn.configure(state="disabled")
            return
        ids = [t.id for t in self._ordered_tasks]
        if not self._selected_task_id or self._selected_task_id not in ids:
            self.move_up_btn.configure(state="disabled")
            self.move_down_btn.configure(state="disabled")
            return
        idx = ids.index(self._selected_task_id)
        self.move_up_btn.configure(state="normal" if idx > 0 else "disabled")
        self.move_down_btn.configure(state="normal" if idx < len(ids) - 1 else "disabled")

    def _apply_filter(self) -> None:
        if not self._ordered_tasks:
            self._clear_no_match()
            self.add_row_btn.grid_remove()
            self._update_move_buttons()
            return
        keyword = self.filter_var.get().strip().lower()
        visible_idx = 0
        for task in self._ordered_tasks:
            row = self.rows.get(task.id)
            if row is None or not row.winfo_exists():
                continue
            matched = not keyword or keyword in task.game.lower() or keyword in task.name.lower()
            if matched:
                row.grid(row=visible_idx, column=0, sticky="ew", padx=2, pady=3)
                visible_idx += 1
            else:
                row.grid_remove()

        if keyword:
            self.add_row_btn.grid_remove()
        else:
            self.add_row_btn.grid(row=visible_idx, column=0, sticky="ew", padx=2, pady=(6, 3))

        if visible_idx == 0:
            if self._no_match_lbl is None or not self._no_match_lbl.winfo_exists():
                self._no_match_lbl = theme.FlatLabel(
                    self.scroll,
                    text="找不到符合篩選條件的項目",
                    font=(theme.FONT_FAMILY, 11),
                    fg_color=theme.BG_CARD,
                    text_color=theme.TEXT_SECONDARY,
                    anchor="center",
                )
            self._no_match_lbl.grid(row=0, column=0, pady=24, sticky="ew")
        else:
            self._clear_no_match()
        self._update_move_buttons()

    def render_tasks(
        self,
        tasks: list[TaskConfig],
        selected_task_id: Optional[str],
        get_status: Callable[[str], TaskStatus],
    ) -> None:
        """依 task.id 差異更新列表，保留既有列元件與捲動位置。"""
        self._ordered_tasks = list(tasks)
        self._selected_task_id = selected_task_id
        self.title_lbl.configure(text=f"遊戲清單 ({len(tasks)})" if tasks else "遊戲清單")

        if not tasks:
            self._clear_no_match()
            for row in self.rows.values():
                if row.winfo_exists():
                    row.destroy()
            self.rows.clear()
            if not self._empty_widgets:
                empty_lbl = ctk.CTkLabel(
                    self.scroll,
                    text="尚未新增任何遊戲工具",
                    font=(theme.FONT_FAMILY, 12),
                    text_color=theme.TEXT_SECONDARY,
                )
                empty_lbl.grid(row=0, column=0, pady=(28, 8))
                self._empty_hub_btn = ctk.CTkButton(
                    self.scroll,
                    text="前往設定下載開源工具",
                    height=32,
                    font=(theme.FONT_FAMILY, 12, "bold"),
                    fg_color=theme.ACCENT,
                    hover_color=theme.ACCENT_HOVER,
                    command=self.on_open_hub,
                )
                self._empty_hub_btn.grid(row=1, column=0, padx=8, pady=4, sticky="ew")
                self._empty_widgets = [empty_lbl, self._empty_hub_btn]
            self._update_move_buttons()
            return

        self._clear_empty_state()

        new_ids = {t.id for t in tasks}
        for stale_id in list(self.rows.keys()):
            if stale_id not in new_ids:
                stale_row = self.rows.pop(stale_id)
                if stale_row.winfo_exists():
                    stale_row.destroy()

        for task in tasks:
            status = get_status(task.id)
            is_selected = task.id == selected_task_id
            existing = self.rows.get(task.id)
            if existing is not None and existing.winfo_exists():
                existing.update_task(task, status)
                existing.set_selected(is_selected)
            else:
                row = GameListRow(
                    self.scroll,
                    task=task,
                    status=status,
                    selected=is_selected,
                    on_select=self.on_select,
                    project_root=self._project_root,
                )
                self.rows[task.id] = row

        self._apply_filter()

    def set_selected(self, task_id: Optional[str]) -> None:
        self._selected_task_id = task_id
        for tid, row in self.rows.items():
            row.set_selected(tid == task_id)
        self._update_move_buttons()

    def update_queue_banner(self, queue_count: int, cooldown_remaining: float) -> None:
        if cooldown_remaining > 0.2:
            sec = max(1, int(round(cooldown_remaining)))
            self.queue_banner.configure(text=f"⏳ 冷卻倒數 {sec}s · 待執行 {queue_count} 項")
            self.queue_banner.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 4))
        elif queue_count > 0:
            self.queue_banner.configure(
                text=f" 佇列排隊中：{queue_count} 項待執行",
                image=icons.get_icon("clock", size=12, color=theme.ACCENT),
                compound="left",
            )
            self.queue_banner.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 4))
        else:
            self.queue_banner.grid_remove()

    def update_row_status(self, task_id: str, status: TaskStatus) -> None:
        row = self.rows.get(task_id)
        if row is not None:
            row.update_status(status)

    def update_global_buttons(self, has_tasks: bool, has_active: bool) -> None:
        self.run_all_btn.configure(state="normal" if has_tasks else "disabled")
        self.stop_all_btn.configure(state="normal" if has_active else "disabled")

    def set_detecting(self, detecting: bool) -> None:
        self.detect_btn.configure(
            state="disabled" if detecting else "normal",
            text="偵測中..." if detecting else "自動偵測遊戲",
        )

    def apply_theme_colors(self, selected_task_id: Optional[str]) -> None:
        self.run_all_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        self.queue_banner.configure(fg_color=theme.ACCENT_SOFT, text_color=theme.ACCENT)
        self.add_row_btn.configure(
            hover_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            border_color=theme.BORDER_CARD,
        )
        if self._empty_hub_btn is not None and self._empty_hub_btn.winfo_exists():
            self._empty_hub_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        self.set_selected(selected_task_id)
