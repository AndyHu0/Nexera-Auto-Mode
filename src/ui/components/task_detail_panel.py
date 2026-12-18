"""任務工作台中欄：選中遊戲控制面板（啟動每日／開啟頁面設定／項目資訊／輔助工具列）。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional
import customtkinter as ctk

from src.models import TaskConfig, TaskStatus
from src.ui import icons, theme


class TaskDetailPanel(ctk.CTkFrame):
    """任務工作台中欄控制面板。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        project_root: Path,
        on_toggle_daily: Callable[[], None],
        on_open_settings_gui: Callable[[], None],
        on_open_folder: Callable[[], None],
        on_edit: Callable[[], None],
        on_delete: Callable[[], None],
        on_select_mode: Optional[Callable[[str], None]] = None,
        on_toggle_log: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            fg_color=theme.BG_CARD,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        self.project_root = project_root
        self._on_select_mode = on_select_mode
        self._on_toggle_log = on_toggle_log
        self._log_visible: bool = True
        self._updating_mode_ui: bool = False
        self._last_center_wrap_w: int = 0

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # 頂部：遊戲徽章 + 狀態燈號 + 完整任務名稱
        header = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        header.grid_columnconfigure(0, weight=1)

        self.game_badge = ctk.CTkLabel(
            header,
            text="",
            compound="left",
            font=(theme.FONT_FAMILY, 11, "bold"),
            bg_color=theme.BG_CARD,
            fg_color=theme.ACCENT_SOFT,
            text_color=theme.ACCENT,
            corner_radius=6,
            height=24,
            padx=8,
        )
        self.game_badge.grid(row=0, column=0, sticky="w")

        status_wrap = theme.FlatFrame(header, fg_color=theme.BG_CARD)
        status_wrap.grid(row=0, column=1, sticky="e")

        self.dot = theme.FlatLabel(
            status_wrap, text="●", font=(theme.FONT_FAMILY, 13), fg_color=theme.BG_CARD, text_color="#6B7280"
        )
        self.dot.pack(side="left", padx=(0, 4))
        self.status_lbl = theme.FlatLabel(
            status_wrap,
            text="待機中",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
        )
        self.status_lbl.pack(side="left")

        self.log_toggle_btn: Optional[theme.FlatButton] = None
        if self._on_toggle_log is not None:
            self.log_toggle_btn = theme.FlatButton(
                header,
                text="隱藏日誌",
                font=(theme.FONT_FAMILY, 11, "bold"),
                fg_color=theme.ACCENT_SOFT,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.ACCENT,
                border_width=1,
                border_color=theme.ACCENT,
                padx=8,
                pady=3,
                command=self._on_toggle_log,
            )
            self.log_toggle_btn.grid(row=0, column=2, sticky="e", padx=(10, 0))
            theme.attach_tooltip(self.log_toggle_btn, "顯示／隱藏右側即時日誌面板 (Ctrl+L)")

        self.title_lbl = theme.FlatLabel(
            header,
            text="請選擇左側遊戲",
            font=(theme.FONT_FAMILY, 16, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=240,
        )
        self.title_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))

        # 主內容區（操作卡片 + 項目資訊）
        self.body = ctk.CTkScrollableFrame(self, fg_color=theme.BG_CARD, corner_radius=0)
        self.body.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 6))
        self.body.grid_columnconfigure(0, weight=1)
        body = self.body

        theme.FlatLabel(
            body,
            text="快速操作",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=4, pady=(2, 8))

        # 操作卡片 1：啟動每日
        daily_card = ctk.CTkFrame(
            body,
            fg_color=theme.BG_MAIN,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        daily_card.grid(row=1, column=0, sticky="ew", padx=2, pady=(0, 10))
        daily_card.grid_columnconfigure(0, weight=1)

        theme.FlatLabel(
            daily_card,
            text="啟動每日",
            font=(theme.FONT_FAMILY, 15, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(12, 6), pady=(12, 2))

        self.daily_cmd_lbl = theme.FlatLabel(
            daily_card,
            text="請選擇左側遊戲項目",
            font=(theme.MONO_FONT_FAMILY, 11),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=130,
        )
        self.daily_cmd_lbl.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 12))

        self.daily_btn = ctk.CTkButton(
            daily_card,
            text="啟動每日",
            image=icons.get_icon("play", size=14, color="#FFFCF0"),
            compound="left",
            width=112,
            height=36,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            text_color="#FFFCF0",
            command=on_toggle_daily,
        )
        self.daily_btn.grid(row=0, column=1, rowspan=2, padx=(6, 12), pady=12)

        # 快捷啟動模式選擇列（僅於任務具備 2 種以上啟動模式時顯示）
        self.mode_row = theme.FlatFrame(daily_card, fg_color=theme.BG_MAIN)
        self.mode_row.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        self.mode_row.grid_columnconfigure(1, weight=1)

        theme.FlatLabel(
            self.mode_row,
            text="啟動模式：",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 6))

        self.mode_var = ctk.StringVar(value="")
        self.mode_menu = ctk.CTkOptionMenu(
            self.mode_row,
            values=[""],
            variable=self.mode_var,
            height=28,
            font=(theme.FONT_FAMILY, 11),
            dropdown_font=(theme.FONT_FAMILY, 11),
            bg_color=theme.BG_MAIN,
            command=self._handle_mode_change,
        )
        self.mode_menu.grid(row=0, column=1, sticky="ew")
        self.mode_row.grid_remove()

        # 操作卡片 2：原工具介面
        gui_card = ctk.CTkFrame(
            body,
            fg_color=theme.BG_MAIN,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        gui_card.grid(row=2, column=0, sticky="ew", padx=2, pady=(0, 14))
        gui_card.grid_columnconfigure(0, weight=1)

        theme.FlatLabel(
            gui_card,
            text="原工具介面",
            font=(theme.FONT_FAMILY, 15, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(12, 6), pady=(12, 2))

        self.gui_cmd_lbl = theme.FlatLabel(
            gui_card,
            text="啟動原工具視窗調整細項參數",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=130,
        )
        self.gui_cmd_lbl.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 12))

        self.gui_btn = ctk.CTkButton(
            gui_card,
            text="開啟設定介面",
            image=icons.get_icon("settings", size=14, color=theme.ACCENT),
            compound="left",
            width=120,
            height=36,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.ACCENT_SOFT,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.ACCENT,
            border_width=1,
            border_color=theme.ACCENT,
            command=on_open_settings_gui,
        )
        self.gui_btn.grid(row=0, column=1, rowspan=2, padx=(6, 12), pady=12)

        # 工具資訊摘要卡片
        theme.FlatLabel(
            body,
            text="工具資訊",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=3, column=0, sticky="w", padx=4, pady=(2, 8))

        info_card = ctk.CTkFrame(
            body,
            fg_color=theme.BG_CARD_ALT,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        info_card.grid(row=4, column=0, sticky="ew", padx=2, pady=(0, 8))
        info_card.grid_columnconfigure(0, minsize=78)
        info_card.grid_columnconfigure(1, weight=1)

        theme.FlatLabel(
            info_card,
            text="工具路徑",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="nw", padx=(10, 6), pady=(10, 6))
        self.info_path_lbl = theme.FlatLabel(
            info_card,
            text="-",
            font=(theme.MONO_FONT_FAMILY, 11),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=150,
        )
        self.info_path_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(10, 6))

        theme.FlatLabel(
            info_card,
            text="保護與紀錄",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=1, column=0, sticky="nw", padx=(10, 6), pady=6)
        self.info_meta_lbl = theme.FlatLabel(
            info_card,
            text="-",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=150,
        )
        self.info_meta_lbl.grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=6)

        theme.FlatLabel(
            info_card,
            text="使用備註",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=2, column=0, sticky="nw", padx=(10, 6), pady=(6, 10))
        self.info_notes_lbl = theme.FlatLabel(
            info_card,
            text="-",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=150,
        )
        self.info_notes_lbl.grid(row=2, column=1, sticky="ew", padx=(0, 10), pady=(6, 10))

        # 底部輔助工具列（目錄 / 編輯 / 刪除）
        foot = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        foot.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 12))
        foot.grid_columnconfigure(0, weight=1)

        self.foot_hint_lbl = theme.FlatLabel(
            foot,
            text="",
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=110,
        )
        self.foot_hint_lbl.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        foot_btns = theme.FlatFrame(foot, fg_color=theme.BG_CARD)
        foot_btns.grid(row=0, column=1, sticky="e")

        self.folder_btn = theme.FlatButton(
            foot_btns,
            text=" 目錄",
            image=icons.get_icon("folder", size=13, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=9,
            pady=4,
            command=on_open_folder,
        )
        self.folder_btn.pack(side="left", padx=2)

        self.edit_btn = theme.FlatButton(
            foot_btns,
            text=" 編輯",
            image=icons.get_icon("edit", size=13, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=9,
            pady=4,
            command=on_edit,
        )
        self.edit_btn.pack(side="left", padx=2)

        self.delete_btn = theme.FlatButton(
            foot_btns,
            text=" 刪除",
            image=icons.get_icon("trash", size=13, color=theme.DANGER),
            compound="left",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.DANGER,
            border_width=1,
            border_color=theme.BORDER_CARD,
            padx=9,
            pady=3,
            command=on_delete,
        )
        self.delete_btn.pack(side="left", padx=(2, 0))

        self.bind("<Configure>", self._on_resize, add=True)

    def _on_resize(self, event: object) -> None:
        raw_w = getattr(event, "width", 0)
        if raw_w <= 60:
            return
        scaling = self._get_widget_scaling() or 1.0
        logical_w = int(raw_w / scaling)
        if abs(logical_w - self._last_center_wrap_w) < 8:
            return
        self._last_center_wrap_w = logical_w
        canvas_w = max(210, logical_w - 42)
        title_wrap = max(190, logical_w - 30)
        cmd_wrap = max(110, canvas_w - 154)
        info_wrap = max(120, canvas_w - 104)
        foot_wrap = max(80, logical_w - 190)

        self.title_lbl.configure(wraplength=title_wrap)
        self.daily_cmd_lbl.configure(wraplength=cmd_wrap)
        self.gui_cmd_lbl.configure(wraplength=cmd_wrap)
        self.info_path_lbl.configure(wraplength=info_wrap)
        self.info_meta_lbl.configure(wraplength=info_wrap)
        self.info_notes_lbl.configure(wraplength=info_wrap)
        self.foot_hint_lbl.configure(wraplength=foot_wrap)

    @staticmethod
    def format_meta_text(task: TaskConfig, last_exit_code: Optional[int] = None) -> str:
        parts: list[str] = []
        if task.run_as_admin:
            parts.append("管理員權限")
        wd = f"超時上限 {task.timeout_minutes} 分鐘" if task.timeout_minutes > 0 else "不限時"
        parts.append(wd)
        if task.last_run_at:
            code = last_exit_code if last_exit_code is not None else task.last_exit_code
            code_note = f"（退出碼 {code}）" if code is not None else ""
            parts.append(f"上次執行：{task.last_run_at}{code_note}")
        else:
            parts.append("尚未執行過")
        return "  ·  ".join(parts)

    def _handle_mode_change(self, mode_label: str) -> None:
        if self._updating_mode_ui:
            return
        if self._on_select_mode is not None:
            self._on_select_mode(mode_label)

    def render_task(self, task: Optional[TaskConfig], status: Optional[TaskStatus] = None) -> None:
        if task is None:
            self.game_badge.configure(
                text=" Nexora ",
                image=None,
                fg_color=theme.ACCENT_SOFT,
                text_color=theme.ACCENT,
            )
            self.title_lbl.configure(text="尚未選擇遊戲工具")
            self.status_lbl.configure(text="待機中", text_color=theme.TEXT_SECONDARY)
            self.dot.configure(text_color="#6B7280")
            self.daily_cmd_lbl.configure(text="請從左側新增工具，或點擊左下角「設定」下載開源工具。")
            self.gui_cmd_lbl.configure(text="啟動原工具圖形介面以調整細項參數")
            self.info_path_lbl.configure(text="-")
            self.info_meta_lbl.configure(text="-")
            self.info_notes_lbl.configure(text="-")
            self.mode_row.grid_remove()
            for btn in (self.daily_btn, self.gui_btn, self.folder_btn, self.edit_btn, self.delete_btn):
                btn.configure(state="disabled")
            return

        vis = icons.get_game_visual(task.game, task.catalog_id)
        exe_path = task.resolved_executable_path(base_dir=self.project_root)
        self.game_badge.configure(
            text=f"  {task.game}",
            image=icons.get_game_icon(task.game, task.catalog_id, size=16, executable_path=exe_path),
            fg_color=vis.soft_bg,
            text_color=vis.accent,
        )
        self.title_lbl.configure(text=task.name)
        for btn in (self.folder_btn, self.edit_btn, self.delete_btn):
            btn.configure(state="normal")

        modes = task.get_modes()
        active_mode = task.active_mode()
        if len(modes) > 1:
            labels = [m.label for m in modes]
            chosen = active_mode.label if active_mode else labels[0]
            self._updating_mode_ui = True
            try:
                self.mode_menu.configure(values=labels)
                self.mode_var.set(chosen)
            finally:
                self._updating_mode_ui = False
            self.mode_row.grid()
        else:
            self.mode_row.grid_remove()

        daily_exe = task.resolved_executable_path(
            base_dir=self.project_root,
            mode_label=active_mode.label if active_mode else None,
        )
        daily_args = active_mode.arguments if active_mode else task.arguments
        daily_exe_name = Path(daily_exe).name if daily_exe else "-"
        self.daily_cmd_lbl.configure(text=f"{daily_exe_name} {daily_args}".strip())

        gui_mode = task.resolve_settings_gui_mode()
        gui_exe = task.resolved_executable_path(
            base_dir=self.project_root,
            mode_label=gui_mode.label if any(m.label == gui_mode.label for m in task.get_modes()) else None,
        )
        gui_exe_name = Path(gui_exe).name if gui_exe else daily_exe_name
        self.gui_cmd_lbl.configure(text=f"啟動 {gui_exe_name} 原工具設定介面")

        self.info_path_lbl.configure(text=task.executable_path or "-")
        self.info_meta_lbl.configure(text=self.format_meta_text(task))
        self.info_notes_lbl.configure(text=task.notes.strip() if task.notes.strip() else "無備註")
        is_portable = bool(task.executable_path) and not Path(task.executable_path).is_absolute()
        self.foot_hint_lbl.configure(text="可攜式路徑" if is_portable else "")

        self.update_status(task, status or TaskStatus.IDLE)

    def update_status(
        self,
        task: TaskConfig,
        status: TaskStatus,
        last_exit_code: Optional[int] = None,
    ) -> None:
        color = theme.STATUS_COLORS.get(status, "#6B7280")
        self.dot.configure(text_color=color)
        self.status_lbl.configure(text=status.label, text_color=color)
        self.info_meta_lbl.configure(text=self.format_meta_text(task, last_exit_code=last_exit_code))

        if status == TaskStatus.RUNNING:
            self.daily_btn.configure(
                text="強制停止",
                image=icons.get_icon("stop", size=14, color="#FFFCF0"),
                fg_color=theme.DANGER,
                hover_color=theme.DANGER_HOVER,
                state="normal",
            )
            self.gui_btn.configure(state="disabled")
            self.mode_menu.configure(state="disabled")
        elif status == TaskStatus.QUEUED:
            self.daily_btn.configure(
                text="取消排隊",
                image=icons.get_icon("x", size=14, color="#FFFCF0"),
                fg_color=theme.WARNING,
                hover_color=theme.WARNING_HOVER,
                state="normal",
            )
            self.gui_btn.configure(state="disabled")
            self.mode_menu.configure(state="disabled")
        elif status == TaskStatus.STOPPING:
            self.daily_btn.configure(
                text="中止中...",
                image=icons.get_icon("clock", size=14, color="#FFFCF0"),
                fg_color=theme.WARNING,
                hover_color=theme.WARNING_HOVER,
                state="disabled",
            )
            self.gui_btn.configure(state="disabled")
            self.mode_menu.configure(state="disabled")
        else:
            self.daily_btn.configure(
                text="啟動每日",
                image=icons.get_icon("play", size=14, color="#FFFCF0"),
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                text_color="#FFFCF0",
                state="normal",
            )
            self.gui_btn.configure(state="normal")
            self.mode_menu.configure(state="normal")

    def update_runtime(
        self,
        task: Optional[TaskConfig],
        status: Optional[TaskStatus],
        elapsed_seconds: Optional[float],
    ) -> None:
        if task is None or status != TaskStatus.RUNNING or elapsed_seconds is None:
            return
        total_sec = max(0, int(elapsed_seconds))
        hours, rem = divmod(total_sec, 3600)
        mins, secs = divmod(rem, 60)
        elapsed_str = f"{hours:02d}:{mins:02d}:{secs:02d}" if hours > 0 else f"{mins:02d}:{secs:02d}"
        limit_str = f" / {task.timeout_minutes:02d}:00" if task.timeout_minutes > 0 else ""
        self.status_lbl.configure(text=f"{status.label} · {elapsed_str}{limit_str}")

    def set_log_visible_state(self, visible: bool) -> None:
        self._log_visible = bool(visible)
        if self.log_toggle_btn is None:
            return
        if self._log_visible:
            self.log_toggle_btn.configure(
                text="隱藏日誌",
                fg_color=theme.ACCENT_SOFT,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.ACCENT,
                border_color=theme.ACCENT,
            )
        else:
            self.log_toggle_btn.configure(
                text="顯示日誌",
                fg_color=theme.NEUTRAL_BTN,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.TEXT_PRIMARY,
                border_color=theme.BORDER_CARD,
            )

    def apply_theme_colors(self, task: Optional[TaskConfig], status: Optional[TaskStatus]) -> None:
        self.set_log_visible_state(self._log_visible)
        if task is not None:
            vis = icons.get_game_visual(task.game, task.catalog_id)
            exe_path = task.resolved_executable_path(base_dir=self.project_root)
            self.game_badge.configure(
                image=icons.get_game_icon(task.game, task.catalog_id, size=16, executable_path=exe_path),
                fg_color=vis.soft_bg,
                text_color=vis.accent,
            )
        else:
            self.game_badge.configure(fg_color=theme.ACCENT_SOFT, text_color=theme.ACCENT)
        self.gui_btn.configure(
            image=icons.get_icon("settings", size=14, color=theme.ACCENT),
            fg_color=theme.ACCENT_SOFT,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.ACCENT,
            border_color=theme.ACCENT,
        )
        if task is not None and status is not None:
            self.update_status(task, status)
        else:
            self.daily_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER, text_color="#FFFCF0")
