"""系統設定頁區塊 3：開源工具下載與更新管理（批次工具列、加速前綴與工具條列）。"""

from __future__ import annotations

from pathlib import Path
import threading
from tkinter import filedialog, messagebox
from typing import Callable
import customtkinter as ctk

from src.catalog import CATALOG_TOOLS
from src.core.tool_installer import ToolInstaller
from src.models import AppSettings
from src.storage import ConfigStorage
from src.ui import icons, theme
from src.ui.components.settings_sections import add_divider, create_section_card
from src.ui.views.tool_hub_view import CatalogToolRow
from src.utils.win_admin import open_in_explorer


class ToolsSection:
    """區塊 3：開源工具下載與更新管理。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        section_idx: int,
        host: ctk.CTkBaseClass,
        storage: ConfigStorage,
        settings: AppSettings,
        installer: ToolInstaller,
        on_tasks_mutated: Callable[[], None],
        on_status_feedback: Callable[[str, object], None],
    ) -> None:
        self._host = host
        self._storage = storage
        self._settings = settings
        self._installer = installer
        self._on_tasks_mutated = on_tasks_mutated
        self._on_status_feedback = on_status_feedback
        self.tool_rows: list[CatalogToolRow] = []
        self._custom_import_busy: bool = False

        card = create_section_card(
            parent,
            section_idx,
            f"開源工具（{len(CATALOG_TOOLS)} 項）",
        )
        self.card = card

        # 第 0 列：響應式左右分組批次工具列（避免窄視窗擠壓裁切）
        bar = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 8))
        bar.grid_columnconfigure(0, weight=1)

        left_group = theme.FlatFrame(bar, fg_color=theme.BG_CARD)
        left_group.grid(row=0, column=0, sticky="w")

        theme.FlatButton(
            left_group,
            text="全選 / 取消",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=9,
            pady=4,
            command=self._toggle_select_all,
        ).pack(side="left", padx=(0, 6))

        self.batch_install_btn = theme.FlatButton(
            left_group,
            text=" 批次安裝",
            image=icons.get_icon("download", size=13, color="#FFFCF0"),
            compound="left",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            text_color="#FFFCF0",
            padx=10,
            pady=4,
            command=self._batch_install,
        )
        self.batch_install_btn.pack(side="left", padx=(0, 6))

        self.check_updates_btn = theme.FlatButton(
            left_group,
            text=" 檢查更新",
            image=icons.get_icon("refresh", size=13, color=theme.ACCENT),
            compound="left",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.ACCENT_SOFT,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.ACCENT,
            border_width=1,
            border_color=theme.ACCENT,
            padx=9,
            pady=3,
            command=self._check_all_updates,
        )
        self.check_updates_btn.pack(side="left")

        right_group = theme.FlatFrame(bar, fg_color=theme.BG_CARD)
        right_group.grid(row=0, column=1, sticky="e")

        theme.FlatButton(
            right_group,
            text=" 匯入本機工具",
            image=icons.get_icon("upload", size=13, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=9,
            pady=4,
            command=self._import_custom_folder,
        ).pack(side="left", padx=(0, 6))

        theme.FlatButton(
            right_group,
            text=" 開啟資料夾",
            image=icons.get_icon("folder", size=13, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=9,
            pady=4,
            command=lambda: open_in_explorer(str(self._installer.tools_dir)),
        ).pack(side="left")

        add_divider(card, 1)

        # 第 2 列：GitHub 下載加速前綴
        self.proxy_var = ctk.StringVar(value=settings.github_proxy)
        proxy_line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        proxy_line.grid(row=2, column=0, sticky="ew", padx=14, pady=10)
        proxy_line.grid_columnconfigure(1, weight=1)

        theme.FlatLabel(
            proxy_line,
            text="GitHub 加速前綴：",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")

        ctk.CTkEntry(
            proxy_line,
            textvariable=self.proxy_var,
            placeholder_text="選填（留空直連 GitHub，例如 https://gh-proxy.com/）",
            font=(theme.MONO_FONT_FAMILY, 11),
            bg_color=theme.BG_CARD,
            height=28,
        ).grid(row=0, column=1, padx=(0, 8), sticky="ew")

        theme.FlatButton(
            proxy_line,
            text="套用",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=12,
            pady=4,
            command=self._save_proxy,
        ).grid(row=0, column=2)

        row_cursor = 3
        for tool in CATALOG_TOOLS:
            add_divider(card, row_cursor)
            row_cursor += 1
            tool_row = CatalogToolRow(
                card,
                tool=tool,
                installer=self._installer,
                get_proxy=self.get_proxy,
                on_installed=self._on_tasks_mutated,
                on_select_changed=self._update_batch_install_label,
            )
            tool_row.grid(row=row_cursor, column=0, sticky="ew")
            self.tool_rows.append(tool_row)
            row_cursor += 1

    def get_proxy(self) -> str:
        return self.proxy_var.get().strip()

    def has_active_jobs(self) -> bool:
        return self._custom_import_busy or any(row.is_busy() for row in self.tool_rows)

    def cancel_active_jobs(self) -> None:
        for row in self.tool_rows:
            row.request_cancel()

    def refresh_tools(self) -> None:
        for row in self.tool_rows:
            row.refresh_install_state()

    def set_row_wraplength(self, wrap: int) -> None:
        for row in self.tool_rows:
            row.set_status_wraplength(wrap)

    def apply_theme_colors(self) -> None:
        self.batch_install_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER, text_color="#FFFCF0")
        self.check_updates_btn.configure(
            image=icons.get_icon("refresh", size=13, color=theme.ACCENT),
            fg_color=theme.ACCENT_SOFT,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.ACCENT,
            border_color=theme.ACCENT,
        )
        for row in self.tool_rows:
            row.apply_theme_colors()

    def _update_batch_install_label(self) -> None:
        if not self.batch_install_btn.winfo_exists():
            return
        count = sum(1 for r in self.tool_rows if bool(r.select_var.get()))
        self.batch_install_btn.configure(text=f" 批次安裝 ({count})" if count > 0 else " 批次安裝")

    def _save_proxy(self) -> None:
        self._settings.github_proxy = self.get_proxy()
        self._storage.save_settings(self._settings)
        self._on_status_feedback("✅ GitHub 下載加速設定已儲存。", theme.SUCCESS)

    def _check_all_updates(self) -> None:
        for row in self.tool_rows:
            row.check_update_async()

    def _toggle_select_all(self) -> None:
        any_unchecked = any(not bool(r.select_var.get()) for r in self.tool_rows)
        for row in self.tool_rows:
            row.select_var.set(any_unchecked)

    def _batch_install(self) -> None:
        selected = [r for r in self.tool_rows if bool(r.select_var.get())]
        if not selected:
            messagebox.showinfo(
                "尚未勾選", "請先勾選至少一個開源項目，再點擊「批次安裝」。", parent=self._host.winfo_toplevel()
            )
            return
        names = "\n".join(f"• [{r.tool.game}] {r.tool.name}" for r in selected)
        if not messagebox.askyesno(
            "批次下載與整合",
            f"即將下載並整合以下 {len(selected)} 個項目至 tools\\ 目錄：\n\n{names}\n\n確定開始嗎？",
            parent=self._host.winfo_toplevel(),
        ):
            return
        for row in selected:
            row.start_install_if_idle()

    def _import_custom_folder(self) -> None:
        folder = filedialog.askdirectory(
            parent=self._host.winfo_toplevel(),
            title="選擇任意本機自動化工具資料夾以複製收納至 tools/",
        )
        if not folder:
            return
        src = Path(folder)
        if not messagebox.askyesno(
            "收納自訂工具",
            f"即將把資料夾「{src.name}」複製到 tools\\ 目錄並自動偵測主執行檔建立可攜式任務。\n確定繼續嗎？",
            parent=self._host.winfo_toplevel(),
        ):
            return

        installer = self._installer
        self._custom_import_busy = True

        def _worker() -> None:
            try:
                _, task = installer.import_local_folder(
                    source_dir=src,
                    tool=None,
                    custom_name=src.name,
                    custom_game="其他遊戲",
                )
                if self._host.winfo_exists():
                    self._host.after(
                        0,
                        lambda: (
                            self._on_tasks_mutated(),
                            messagebox.showinfo(
                                "收納成功",
                                f"已收納至 tools/ 並建立可攜式任務「{task.name}」！",
                                parent=self._host.winfo_toplevel(),
                            ),
                        ),
                    )
            except Exception as exc:
                err = str(exc)
                if self._host.winfo_exists():
                    self._host.after(
                        0,
                        lambda: messagebox.showerror("收納失敗", err, parent=self._host.winfo_toplevel()),
                    )
            finally:
                self._custom_import_busy = False

        threading.Thread(target=_worker, name="ImportCustomTool", daemon=True).start()
