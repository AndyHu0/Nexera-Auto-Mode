"""任務工作台右下方：可開關即時日誌面板（5000 行上限裁剪、單次批次插入、層級/關鍵字過濾、複製與匯出）。"""

from __future__ import annotations

from typing import Callable, Optional
import customtkinter as ctk

from src.models import LogEntry, LogLevel
from src.ui import icons, theme

MAX_DISPLAYED_LOG_LINES = 5000


class LogPanel(ctk.CTkFrame):
    """任務工作台右下方即時日誌面板（寬扁版型）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        get_selected_task_id: Callable[[], Optional[str]],
        get_logs: Callable[[str], list[LogEntry]],
        on_clear: Callable[[], None],
        on_export: Callable[[], None],
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            fg_color=theme.BG_CARD,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER_CARD,
            height=1,
        )
        # 高度完全由父層 grid 的 minsize 與權重決定，避免內容自身請求的高度壓過比例分配
        self.grid_propagate(False)
        self._get_selected_task_id = get_selected_task_id
        self._get_logs = get_logs
        self._on_close = on_close

        self.level_filter_var = ctk.StringVar(value="全部")
        self.log_search_var = ctk.StringVar(value="")
        self._log_search_after_id: Optional[str] = None
        self.autoscroll_var = ctk.BooleanVar(value=True)
        self.displayed_log_count: int = 0
        self.loaded_task_id: Optional[str] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        head.grid_columnconfigure(0, weight=1)

        theme.FlatLabel(
            head,
            text="即時日誌",
            font=(theme.FONT_FAMILY, 15, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=0, column=0, sticky="w")

        theme.FlatButton(
            head,
            text=" 複製",
            image=icons.get_icon("copy", size=14, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=6,
            pady=3,
            command=self._copy_logs,
        ).grid(row=0, column=1, padx=(0, 3))

        theme.FlatButton(
            head,
            text=" 清除",
            image=icons.get_icon("trash", size=14, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=6,
            pady=3,
            command=on_clear,
        ).grid(row=0, column=2, padx=(0, 3))

        theme.FlatButton(
            head,
            text=" 匯出",
            image=icons.get_icon("download", size=14, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=6,
            pady=3,
            command=on_export,
        ).grid(row=0, column=3, padx=(0, 3 if on_close is not None else 0))

        if on_close is not None:
            close_btn = theme.FlatButton(
                head,
                text="",
                image=icons.get_icon("x", size=14, color=theme.TEXT_SECONDARY),
                font=(theme.FONT_FAMILY, 12),
                fg_color=theme.BG_CARD,
                hover_color=theme.NEUTRAL_BTN_HOVER,
                text_color=theme.TEXT_SECONDARY,
                padx=5,
                pady=4,
                command=on_close,
            )
            close_btn.grid(row=0, column=4)
            theme.attach_tooltip(close_btn, "隱藏即時日誌 (Ctrl+L)")

        # 篩選列：層級分段按鈕與關鍵字搜尋並排，節省寬扁版型的垂直空間
        tools = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        tools.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 4))
        tools.grid_columnconfigure(1, weight=1)

        self.filter_seg = ctk.CTkSegmentedButton(
            tools,
            values=["全部", "警告與錯誤", "僅錯誤"],
            variable=self.level_filter_var,
            height=30,
            font=(theme.FONT_FAMILY, 12),
            command=lambda _: self.reload(),
        )
        self.filter_seg.grid(row=0, column=0, sticky="w", padx=(0, 6))

        self.search_entry = ctk.CTkEntry(
            tools,
            textvariable=self.log_search_var,
            placeholder_text="搜尋日誌關鍵字 (Ctrl+F)...",
            height=30,
            font=(theme.FONT_FAMILY, 13),
            bg_color=theme.BG_CARD,
        )
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.log_search_var.trace_add("write", self._on_search_changed)

        self.log_box = ctk.CTkTextbox(
            self,
            fg_color=theme.LOG_BG,
            text_color=theme.LOG_LEVEL_COLORS[LogLevel.INFO],
            font=(theme.MONO_FONT_FAMILY, 14),
            wrap="word",
            corner_radius=8,
        )
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 4))
        self.log_box.configure(state="disabled")
        inner_tb = theme.get_inner_textbox(self.log_box)
        if inner_tb is not None:
            for level, color in theme.LOG_LEVEL_COLORS.items():
                inner_tb.tag_config(level.value, foreground=color)

        foot = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        foot.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 6))
        foot.grid_columnconfigure(0, weight=1)

        self.footer_lbl = theme.FlatLabel(
            foot,
            text="",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_MUTED,
            anchor="w",
        )
        self.footer_lbl.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.autoscroll_check = ctk.CTkCheckBox(
            foot,
            text="自動捲動",
            variable=self.autoscroll_var,
            width=84,
            checkbox_width=17,
            checkbox_height=17,
            font=(theme.FONT_FAMILY, 12),
            bg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
        )
        self.autoscroll_check.grid(row=0, column=1, sticky="e")

    def focus_search(self) -> None:
        if self.search_entry.winfo_exists():
            self.search_entry.focus_set()

    def _on_search_changed(self, *_args: object) -> None:
        if self._log_search_after_id is not None:
            try:
                self.after_cancel(self._log_search_after_id)
            except Exception:
                pass
        self._log_search_after_id = self.after(150, self.reload)

    def _matches_filter(self, entry: LogEntry) -> bool:
        mode = self.level_filter_var.get()
        if mode in {"僅錯誤", "僅錯"} and entry.level != LogLevel.ERROR:
            return False
        if mode in {"警告與錯誤", "警+錯"} and entry.level not in {LogLevel.WARNING, LogLevel.ERROR}:
            return False
        keyword = self.log_search_var.get().strip().lower()
        if keyword and keyword not in entry.message.lower():
            return False
        return True

    @staticmethod
    def _build_batched_insert_args(entries: list[LogEntry]) -> list[str]:
        """將相鄰同層級日誌合併為單一區段，讓 tk.Text.insert 以單次呼叫完成批次插入。"""
        args: list[str] = []
        cur_tag: Optional[str] = None
        buf: list[str] = []
        for entry in entries:
            tag = entry.level.value
            line = entry.format_line() + "\n"
            if tag == cur_tag:
                buf.append(line)
            else:
                if cur_tag is not None:
                    args.append("".join(buf))
                    args.append(cur_tag)
                cur_tag = tag
                buf = [line]
        if cur_tag is not None:
            args.append("".join(buf))
            args.append(cur_tag)
        return args

    def _update_footer(self, total_count: int) -> None:
        cap_note = f"（上限 {MAX_DISPLAYED_LOG_LINES}）" if self.displayed_log_count >= MAX_DISPLAYED_LOG_LINES else ""
        self.footer_lbl.configure(text=f"顯示 {self.displayed_log_count} / 共 {total_count} 行{cap_note}")

    def reload(self) -> None:
        self._log_search_after_id = None
        task_id = self._get_selected_task_id()
        self.loaded_task_id = task_id
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.displayed_log_count = 0

        inner = theme.get_inner_textbox(self.log_box)
        if not task_id:
            if inner is not None:
                inner.insert("end", "選擇左側遊戲以檢視即時日誌。\n", LogLevel.SYSTEM.value)
            else:
                self.log_box.insert("end", "選擇左側遊戲以檢視即時日誌。\n")
            self.log_box.configure(state="disabled")
            self.footer_lbl.configure(text="")
            return

        entries = self._get_logs(task_id)
        matched = [e for e in entries if self._matches_filter(e)]
        visible = matched[-MAX_DISPLAYED_LOG_LINES:] if len(matched) > MAX_DISPLAYED_LOG_LINES else matched

        if visible:
            if inner is not None:
                inner.insert("end", *self._build_batched_insert_args(visible))
            else:
                self.log_box.insert("end", "".join(e.format_line() + "\n" for e in visible))
            self.displayed_log_count = len(visible)
        else:
            empty_msg = "找不到符合搜尋條件的日誌。\n" if self.log_search_var.get().strip() else "尚無日誌輸出。\n"
            if inner is not None:
                inner.insert("end", empty_msg, LogLevel.SYSTEM.value)
            else:
                self.log_box.insert("end", empty_msg)

        self.log_box.configure(state="disabled")
        if self.autoscroll_var.get():
            self.log_box.see("end")
        self._update_footer(len(entries))

    def append_entries(self, entries: list[LogEntry]) -> None:
        task_id = self._get_selected_task_id()
        if not task_id:
            return
        task_entries = [e for e in entries if e.task_id == task_id]
        if not task_entries:
            return

        relevant = [e for e in task_entries if self._matches_filter(e)]
        if relevant:
            self.log_box.configure(state="normal")
            inner = theme.get_inner_textbox(self.log_box)
            if self.displayed_log_count == 0:
                self.log_box.delete("1.0", "end")

            if len(relevant) >= MAX_DISPLAYED_LOG_LINES:
                relevant = relevant[-MAX_DISPLAYED_LOG_LINES:]
                self.log_box.delete("1.0", "end")
                self.displayed_log_count = 0

            if inner is not None:
                inner.insert("end", *self._build_batched_insert_args(relevant))
            else:
                self.log_box.insert("end", "".join(e.format_line() + "\n" for e in relevant))
            self.displayed_log_count += len(relevant)

            if self.displayed_log_count > MAX_DISPLAYED_LOG_LINES:
                excess = self.displayed_log_count - MAX_DISPLAYED_LOG_LINES
                if inner is not None:
                    inner.delete("1.0", f"{excess + 1}.0")
                else:
                    self.log_box.delete("1.0", f"{excess + 1}.0")
                self.displayed_log_count = MAX_DISPLAYED_LOG_LINES

            self.log_box.configure(state="disabled")
            if self.autoscroll_var.get():
                self.log_box.see("end")

        self._update_footer(len(self._get_logs(task_id)))

    def _copy_logs(self) -> None:
        task_id = self._get_selected_task_id()
        if not task_id or self.displayed_log_count == 0:
            return
        content = self.log_box.get("1.0", "end-1c")
        if not content.strip():
            return
        top = self.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(content)
        self.footer_lbl.configure(text="已複製目前顯示日誌至剪貼簿")
        self.after(2000, lambda: self._update_footer(len(self._get_logs(task_id))))

    def apply_theme_colors(self) -> None:
        self.filter_seg.configure(selected_color=theme.ACCENT, selected_hover_color=theme.ACCENT_HOVER)
        self.autoscroll_check.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
