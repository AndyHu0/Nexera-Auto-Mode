"""獨立系統設定頁面（頂部三段子分頁 + 統一自動存檔）：

1. 一般與外觀：AppearanceSection（深色模式、Flexoki 8 色系）+ ProtectionSection（權限、依序執行、冷卻）
2. 開源工具中心：ToolsSection（8 大開源項目批次安裝／更新／收納本機／代理設定）
3. 通知推播：NotificationSection（Discord Webhook、Telegram Bot 推播與觸發條件）
"""

from __future__ import annotations

from tkinter import messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.core.tool_installer import ToolInstaller
from src.models import AppSettings
from src.storage import ConfigStorage
from src.ui import icons, theme
from src.ui.components.settings_sections import (
    AppearanceSection,
    NotificationSection,
    ProtectionSection,
)
from src.ui.components.tools_section import ToolsSection


class SettingsView(ctk.CTkFrame):
    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        storage: ConfigStorage,
        settings: AppSettings,
        installer: Optional[ToolInstaller] = None,
        machine_id: str = "",
        on_select_color_scheme: Optional[Callable[[str], None]] = None,
        on_toggle_dark_mode: Optional[Callable[[bool], None]] = None,
        on_toggle_serialize: Optional[Callable[[bool], None]] = None,
        on_restart_as_admin: Optional[Callable[[], None]] = None,
        on_tasks_mutated: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent, fg_color=theme.BG_MAIN, bg_color=theme.BG_MAIN, corner_radius=0)
        self.storage = storage
        self.settings = settings
        self.installer = installer
        self.machine_id = machine_id
        self.on_select_color_scheme = on_select_color_scheme
        self.on_toggle_dark_mode = on_toggle_dark_mode
        self.on_toggle_serialize = on_toggle_serialize
        self.on_restart_as_admin = on_restart_as_admin
        self.on_tasks_mutated = on_tasks_mutated or (lambda: None)
        self._subtitle_labels: list[theme.FlatLabel] = []
        self._applied_wraps: tuple[int, int, int] = (480, 380, 280)
        self._header_status_after_id: Optional[str] = None
        self._auto_save_after_id: Optional[str] = None
        self._initializing: bool = True
        self.active_section: str = "general"
        self.tools_section: Optional[ToolsSection] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=1)
        self._build_ui()
        self._initializing = False
        self._bind_auto_save()
        self.bind("<Destroy>", self._on_destroy, add=True)

    def _build_ui(self) -> None:
        header = theme.FlatFrame(self, fg_color=theme.BG_MAIN)
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        header.grid_columnconfigure(0, weight=1)

        theme.FlatLabel(
            header,
            text="系統設定",
            font=(theme.FONT_FAMILY, 22, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.header_sub_lbl = theme.FlatLabel(
            header,
            text="變更會自動儲存，也可按右側立即存檔",
            font=(theme.FONT_FAMILY, 13),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=480,
        )
        self.header_sub_lbl.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(2, 0))

        self.header_status_lbl = theme.FlatLabel(
            header,
            text="",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.BG_MAIN,
            text_color=theme.SUCCESS,
            anchor="e",
        )
        self.header_status_lbl.grid(row=0, column=1, rowspan=2, sticky="e", padx=(0, 8))

        self.save_btn = ctk.CTkButton(
            header,
            text="儲存設定",
            image=icons.get_icon("save", size=15, color="#FFFCF0"),
            compound="left",
            width=120,
            height=38,
            font=(theme.FONT_FAMILY, 13, "bold"),
            bg_color=theme.BG_MAIN,
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            command=self._save_settings,
        )
        self.save_btn.grid(row=0, column=2, rowspan=2, sticky="e")

        # 子分頁切換列（一般與外觀 / 開源工具中心 / 通知推播）
        nav_wrap = theme.FlatFrame(self, fg_color=theme.BG_MAIN)
        nav_wrap.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        nav_wrap.grid_columnconfigure(0, weight=1)

        self.section_var = ctk.StringVar(value="一般與外觀")
        section_values = ["一般與外觀", "開源工具中心", "通知推播"] if self.installer is not None else ["一般與外觀", "通知推播"]
        self.section_seg = ctk.CTkSegmentedButton(
            nav_wrap,
            values=section_values,
            variable=self.section_var,
            height=36,
            font=(theme.FONT_FAMILY, 13, "bold"),
            command=self._on_section_seg_changed,
        )
        self.section_seg.grid(row=0, column=0, sticky="w")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color=theme.BG_MAIN, corner_radius=0)
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.scroll.grid_columnconfigure(0, weight=1)
        scroll = self.scroll

        self.appearance_section = AppearanceSection(
            parent=scroll,
            section_idx=0,
            settings=self.settings,
            subtitle_labels=self._subtitle_labels,
            on_toggle_dark=lambda is_dark: self.on_toggle_dark_mode(is_dark) if self.on_toggle_dark_mode else None,
            on_select_scheme=lambda sid: self.on_select_color_scheme(sid) if self.on_select_color_scheme else None,
        )

        self.protection_section = ProtectionSection(
            parent=scroll,
            section_idx=1,
            settings=self.settings,
            machine_id=self.machine_id,
            subtitle_labels=self._subtitle_labels,
            on_toggle_serialize=lambda enabled: self.on_toggle_serialize(enabled) if self.on_toggle_serialize else None,
            on_restart_admin=lambda: self.on_restart_as_admin() if self.on_restart_as_admin else None,
        )

        if self.installer is not None:
            self.tools_section = ToolsSection(
                parent=scroll,
                section_idx=2,
                host=self,
                storage=self.storage,
                settings=self.settings,
                installer=self.installer,
                on_tasks_mutated=self.on_tasks_mutated,
                on_status_feedback=self._show_status_feedback,
            )

        self.notification_section = NotificationSection(
            parent=scroll,
            section_idx=3,
            settings=self.settings,
            host=self,
            on_status_feedback=self._show_status_feedback,
        )

        self.status_label = theme.FlatLabel(
            scroll,
            text="",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_MAIN,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.status_label.grid(row=8, column=0, sticky="ew", padx=10, pady=(2, 10))

        theme.bind_scroll_resize(scroll, self._on_scroll_resize)
        self.show_section("general")

    # ------------------------------------------------------------------
    # 子分頁切換與自動防抖存檔
    # ------------------------------------------------------------------
    def _on_section_seg_changed(self, label: str) -> None:
        self.show_section(label)

    @staticmethod
    def _set_section_visible(section: Optional[object], visible: bool) -> None:
        if section is None:
            return
        card = getattr(section, "card", None)
        if card is None:
            return
        title_lbl = getattr(card, "_section_title_lbl", None)
        if visible:
            if title_lbl is not None:
                title_lbl.grid()
            card.grid()
        else:
            if title_lbl is not None:
                title_lbl.grid_remove()
            card.grid_remove()

    def show_section(self, section_key: str) -> None:
        mapping = {
            "general": ("general", "一般與外觀"),
            "一般與外觀": ("general", "一般與外觀"),
            "tools": ("tools", "開源工具中心"),
            "hub": ("tools", "開源工具中心"),
            "開源工具中心": ("tools", "開源工具中心"),
            "notifications": ("notifications", "通知推播"),
            "通知推播": ("notifications", "通知推播"),
        }
        key, label = mapping.get(section_key, ("general", "一般與外觀"))
        if key == "tools" and self.tools_section is None:
            key, label = "general", "一般與外觀"

        self.active_section = key
        if self.section_var.get() != label:
            self.section_var.set(label)

        self._set_section_visible(self.appearance_section, key == "general")
        self._set_section_visible(self.protection_section, key == "general")
        self._set_section_visible(self.tools_section, key == "tools")
        self._set_section_visible(self.notification_section, key == "notifications")

        canvas = theme.get_scroll_canvas(self.scroll)
        if canvas is not None:
            try:
                canvas.yview_moveto(0.0)
            except Exception:
                pass

    def _bind_auto_save(self) -> None:
        watched_vars: list[object] = [
            self.protection_section.cooldown_var,
            self.notification_section.discord_var,
            self.notification_section.tg_token_var,
            self.notification_section.tg_chat_var,
            self.notification_section.notify_success_var,
            self.notification_section.notify_failure_var,
        ]
        if self.tools_section is not None:
            watched_vars.append(self.tools_section.proxy_var)
        for var in watched_vars:
            var.trace_add("write", self._on_setting_field_edited)  # type: ignore[attr-defined]

    def _on_setting_field_edited(self, *_args: object) -> None:
        if self._initializing or not self.winfo_exists():
            return
        if self._auto_save_after_id is not None:
            try:
                self.after_cancel(self._auto_save_after_id)
            except Exception:
                pass
        self._auto_save_after_id = self.after(600, self._flush_auto_save)

    def _flush_auto_save(self) -> None:
        self._auto_save_after_id = None
        if not self.winfo_exists():
            return
        raw_cd = self.protection_section.cooldown_var.get().strip()
        try:
            cooldown = int(raw_cd)
            if 0 <= cooldown <= 120:
                self.settings.cooldown_seconds = cooldown
        except ValueError:
            pass

        if self.tools_section is not None:
            self.settings.github_proxy = self.tools_section.get_proxy()
        self.settings.discord_webhook_url = self.notification_section.discord_var.get().strip()
        self.settings.telegram_bot_token = self.notification_section.tg_token_var.get().strip()
        self.settings.telegram_chat_id = self.notification_section.tg_chat_var.get().strip()
        self.settings.notify_on_success = bool(self.notification_section.notify_success_var.get())
        self.settings.notify_on_failure = bool(self.notification_section.notify_failure_var.get())
        self.storage.save_settings(self.settings)
        self._show_status_feedback("✅ 已自動儲存", theme.SUCCESS, auto_clear_ms=2500)

    def flush_pending_auto_save(self) -> None:
        """立即寫入尚未執行的防抖自動存檔，避免使用者在 600ms 內關閉視窗遺失變更。"""
        if self._auto_save_after_id is None:
            return
        try:
            self.after_cancel(self._auto_save_after_id)
        except Exception:
            pass
        self._auto_save_after_id = None
        if self.winfo_exists():
            self._flush_auto_save()

    def has_active_tool_jobs(self) -> bool:
        return self.tools_section.has_active_jobs() if self.tools_section is not None else False

    def cancel_active_tool_jobs(self) -> None:
        if self.tools_section is not None:
            self.tools_section.cancel_active_jobs()

    def _on_destroy(self, _event: object = None) -> None:
        try:
            self.flush_pending_auto_save()
        except Exception:
            pass
        for aid in (self._auto_save_after_id, self._header_status_after_id):
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
        self._auto_save_after_id = None
        self._header_status_after_id = None

    # ------------------------------------------------------------------
    # 相容屬性（保留與既有介面與測試的相容性）
    # ------------------------------------------------------------------
    @property
    def dark_var(self) -> ctk.BooleanVar:
        return self.appearance_section.dark_var

    @property
    def dark_switch(self) -> ctk.CTkSwitch:
        return self.appearance_section.dark_switch

    @property
    def cooldown_var(self) -> ctk.StringVar:
        return self.protection_section.cooldown_var

    @property
    def batch_install_btn(self) -> Optional[theme.FlatButton]:
        return self.tools_section.batch_install_btn if self.tools_section is not None else None

    # ------------------------------------------------------------------
    # 響應式換行、深淺與配色同步
    # ------------------------------------------------------------------
    def _on_scroll_resize(self, event: object) -> None:
        raw_w = getattr(event, "width", 0)
        if raw_w <= 100:
            return
        scaling = self._get_widget_scaling() or 1.0
        logical_w = int(raw_w / scaling)
        head_wrap = min(620, max(240, logical_w - 150))
        sub_wrap = min(560, max(220, logical_w - 220))
        row_wrap = min(460, max(160, logical_w - 340))
        new_wraps = (head_wrap, sub_wrap, row_wrap)
        if all(abs(a - b) < 12 for a, b in zip(new_wraps, self._applied_wraps)):
            return
        self._applied_wraps = new_wraps
        self.header_sub_lbl.configure(wraplength=head_wrap)
        for lbl in self._subtitle_labels:
            lbl.configure(wraplength=sub_wrap)
        if self.tools_section is not None:
            self.tools_section.set_row_wraplength(row_wrap)

    def sync_dark_mode_ui(self, is_dark: bool) -> None:
        """同步深色模式開關狀態與文字（支援程式呼叫或點擊切換）。"""
        self.appearance_section.sync_dark_mode(is_dark)

    def apply_theme_colors(self) -> None:
        """免重建即時更新設定頁與所有開源工具列的 Flexoki 強調色系。"""
        self.save_btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        self.section_seg.configure(selected_color=theme.ACCENT, selected_hover_color=theme.ACCENT_HOVER)
        self.appearance_section.apply_theme_colors()
        self.protection_section.apply_theme_colors()
        if self.tools_section is not None:
            self.tools_section.apply_theme_colors()
        self.notification_section.apply_theme_colors()

    def refresh_tools(self) -> None:
        if self.tools_section is not None:
            self.tools_section.refresh_tools()

    def _show_status_feedback(self, text: str, text_color: object, auto_clear_ms: int = 4000) -> None:
        self.status_label.configure(text=text, text_color=text_color)
        self.header_status_lbl.configure(text=text, text_color=text_color)
        if self._header_status_after_id is not None:
            try:
                self.after_cancel(self._header_status_after_id)
            except Exception:
                pass
            self._header_status_after_id = None
        if auto_clear_ms > 0:
            self._header_status_after_id = self.after(
                auto_clear_ms,
                lambda: self.header_status_lbl.configure(text="") if self.header_status_lbl.winfo_exists() else None,
            )

    def _save_settings(self) -> None:
        try:
            cooldown = int(self.protection_section.cooldown_var.get().strip())
            if not (0 <= cooldown <= 120):
                raise ValueError
        except ValueError:
            messagebox.showwarning("格式錯誤", "跨遊戲冷卻秒數請輸入 0～120 的整數。", parent=self.winfo_toplevel())
            return

        self.settings.cooldown_seconds = cooldown
        if self.tools_section is not None:
            self.settings.github_proxy = self.tools_section.get_proxy()
        self.settings.discord_webhook_url = self.notification_section.discord_var.get().strip()
        self.settings.telegram_bot_token = self.notification_section.tg_token_var.get().strip()
        self.settings.telegram_chat_id = self.notification_section.tg_chat_var.get().strip()
        self.settings.notify_on_success = bool(self.notification_section.notify_success_var.get())
        self.settings.notify_on_failure = bool(self.notification_section.notify_failure_var.get())
        self.storage.save_settings(self.settings)

        self._show_status_feedback("✅ 設定已儲存！", theme.SUCCESS)
