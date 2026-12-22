"""系統設定頁共用排版輔助與一般設定區塊（外觀與配色、權限與執行保護、完成通知整合）。"""

from __future__ import annotations

import threading
from tkinter import messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.core.notifier import send_discord_webhook, send_telegram_message
from src.models import AppSettings
from src.ui import theme
from src.utils.win_admin import is_admin


def add_divider(parent: ctk.CTkBaseClass, row: int) -> None:
    theme.FlatFrame(parent, height=1, fg_color=theme.BORDER_CARD).grid(
        row=row, column=0, sticky="ew", padx=0, pady=0
    )


def create_section_card(parent: ctk.CTkBaseClass, section_idx: int, title: str) -> ctk.CTkFrame:
    base_row = section_idx * 2
    title_lbl = theme.FlatLabel(
        parent,
        text=title,
        font=(theme.FONT_FAMILY, 14, "bold"),
        fg_color=theme.BG_MAIN,
        text_color=theme.TEXT_SECONDARY,
        anchor="w",
    )
    title_lbl.grid(row=base_row, column=0, sticky="w", padx=6, pady=(6 if section_idx else 4, 3))

    card = ctk.CTkFrame(
        parent,
        bg_color=theme.BG_MAIN,
        fg_color=theme.BG_CARD,
        corner_radius=10,
        border_width=1,
        border_color=theme.BORDER_CARD,
    )
    card.grid(row=base_row + 1, column=0, sticky="ew", padx=4, pady=(0, 4))
    card.grid_columnconfigure(0, weight=1)
    card._section_title_lbl = title_lbl  # type: ignore[attr-defined]
    return card


def add_list_row(
    card: ctk.CTkFrame,
    row: int,
    title: str,
    subtitle: str,
    control_builder: Callable[[theme.FlatFrame], ctk.CTkBaseClass | theme.FlatLabel],
    subtitle_labels: list[theme.FlatLabel],
    title_color: Optional[object] = None,
) -> theme.FlatFrame:
    line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
    line.grid(row=row, column=0, sticky="ew", padx=12, pady=8)
    line.grid_columnconfigure(0, weight=1)

    theme.FlatLabel(
        line,
        text=title,
        font=(theme.FONT_FAMILY, 14, "bold"),
        fg_color=theme.BG_CARD,
        text_color=title_color or theme.TEXT_PRIMARY,
        anchor="w",
    ).grid(row=0, column=0, sticky="w", padx=(0, 12))

    if subtitle:
        sub_lbl = theme.FlatLabel(
            line,
            text=subtitle,
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=380,
        )
        sub_lbl.grid(row=1, column=0, sticky="ew", padx=(0, 12), pady=(2, 0))
        subtitle_labels.append(sub_lbl)

    ctrl = control_builder(line)
    ctrl.grid(row=0, column=1, rowspan=2, sticky="e")
    return line


class AppearanceSection:
    """區塊 1：外觀與配色（深色模式開關 + Flexoki 8 色系即時切換）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        section_idx: int,
        settings: AppSettings,
        subtitle_labels: list[theme.FlatLabel],
        on_toggle_dark: Callable[[bool], None],
        on_select_scheme: Callable[[str], None],
    ) -> None:
        self._on_toggle_dark = on_toggle_dark
        self._on_select_scheme = on_select_scheme
        self._swatch_buttons: dict[str, theme.FlatButton] = {}

        card = create_section_card(parent, section_idx, "外觀與配色")
        self.card = card
        self.dark_var = ctk.BooleanVar(value=settings.appearance_mode.lower() != "light")

        def _build_dark_switch(box: theme.FlatFrame) -> ctk.CTkSwitch:
            self.dark_switch = ctk.CTkSwitch(
                box,
                text="深色" if self.dark_var.get() else "淺色",
                variable=self.dark_var,
                font=(theme.FONT_FAMILY, 12),
                bg_color=theme.BG_CARD,
                text_color=theme.TEXT_PRIMARY,
                command=self._handle_toggle_dark,
            )
            return self.dark_switch

        add_list_row(
            card,
            row=0,
            title="深色模式",
            subtitle="切換深色與淺色介面；日誌區固定深底方便閱讀",
            control_builder=_build_dark_switch,
            subtitle_labels=subtitle_labels,
        )
        add_divider(card, 1)

        theme.FlatLabel(
            card,
            text="主題強調色",
            font=(theme.FONT_FAMILY, 14, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=2, column=0, sticky="w", padx=12, pady=(8, 0))

        palette_sub = theme.FlatLabel(
            card,
            text="點擊立即套用，不需重啟程式",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=460,
        )
        palette_sub.grid(row=3, column=0, sticky="ew", padx=12, pady=(2, 6))
        subtitle_labels.append(palette_sub)

        swatch_grid = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        swatch_grid.grid(row=4, column=0, sticky="ew", padx=8, pady=(0, 8))
        for col in range(4):
            swatch_grid.grid_columnconfigure(col, weight=1, uniform="swatch")

        for idx, scheme in enumerate(theme.COLOR_SCHEMES):
            is_active = scheme.id == settings.color_scheme
            btn = theme.FlatButton(
                swatch_grid,
                text=f"● {scheme.short_label}" + (" ✓" if is_active else ""),
                font=(theme.FONT_FAMILY, 12, "bold" if is_active else "normal"),
                fg_color=scheme.accent if is_active else theme.BG_CARD_ALT,
                hover_color=scheme.accent_hover if is_active else theme.NEUTRAL_BTN_HOVER,
                text_color="#FFFCF0" if is_active else scheme.accent,
                border_width=2 if is_active else 1,
                border_color=scheme.swatch_hex if is_active else theme.BORDER_CARD,
                padx=8,
                pady=6,
                command=lambda sid=scheme.id: self._on_select_scheme(sid),
            )
            btn.grid(row=idx // 4, column=idx % 4, sticky="ew", padx=4, pady=4)
            self._swatch_buttons[scheme.id] = btn

    def _handle_toggle_dark(self) -> None:
        is_dark = bool(self.dark_var.get())
        self.dark_switch.configure(text="深色" if is_dark else "淺色")
        self._on_toggle_dark(is_dark)

    def sync_dark_mode(self, is_dark: bool) -> None:
        self.dark_var.set(bool(is_dark))
        self.dark_switch.configure(text="深色" if is_dark else "淺色")

    def apply_theme_colors(self) -> None:
        self.dark_switch.configure(progress_color=theme.ACCENT)
        active_id = theme.CURRENT_SCHEME_ID
        for scheme in theme.COLOR_SCHEMES:
            btn = self._swatch_buttons.get(scheme.id)
            if btn is None:
                continue
            is_active = scheme.id == active_id
            btn.configure(
                text=f"● {scheme.short_label}" + (" ✓" if is_active else ""),
                font=(theme.FONT_FAMILY, 12, "bold" if is_active else "normal"),
                fg_color=scheme.accent if is_active else theme.BG_CARD_ALT,
                hover_color=scheme.accent_hover if is_active else theme.NEUTRAL_BTN_HOVER,
                text_color="#FFFCF0" if is_active else scheme.accent,
                border_width=2 if is_active else 1,
                border_color=scheme.swatch_hex if is_active else theme.BORDER_CARD,
            )


class ProtectionSection:
    """區塊 2：權限與執行保護（管理員權限、防衝突依序執行、跨遊戲冷卻、本機識別）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        section_idx: int,
        settings: AppSettings,
        machine_id: str,
        subtitle_labels: list[theme.FlatLabel],
        on_toggle_serialize: Callable[[bool], None],
        on_restart_admin: Callable[[], None],
    ) -> None:
        card = create_section_card(parent, section_idx, "權限與執行保護")
        self.card = card

        if is_admin():
            add_list_row(
                card,
                row=0,
                title="系統管理員模式",
                subtitle="可正常擷取管理員權限工具的日誌與強制中止進程",
                title_color=theme.SUCCESS,
                subtitle_labels=subtitle_labels,
                control_builder=lambda box: theme.FlatLabel(
                    box,
                    text="已啟用",
                    font=(theme.FONT_FAMILY, 11, "bold"),
                    fg_color=theme.BG_CARD_ALT,
                    text_color=theme.SUCCESS,
                    anchor="center",
                    padx=10,
                    pady=4,
                ),
            )
        else:
            add_list_row(
                card,
                row=0,
                title="一般權限模式",
                subtitle="部分遊戲工具需要系統管理員權限，請重啟以完整擷取日誌",
                title_color=theme.WARNING,
                subtitle_labels=subtitle_labels,
                control_builder=lambda box: theme.FlatButton(
                    box,
                    text="以管理員身分重啟",
                    font=(theme.FONT_FAMILY, 12, "bold"),
                    fg_color=theme.WARNING,
                    hover_color=theme.WARNING_HOVER,
                    text_color="#FFFCF0",
                    padx=12,
                    pady=5,
                    command=on_restart_admin,
                ),
            )
        add_divider(card, 1)

        self.serialize_var = ctk.BooleanVar(value=settings.serialize_execution)

        def _build_serialize_switch(box: theme.FlatFrame) -> ctk.CTkSwitch:
            self.serialize_switch = ctk.CTkSwitch(
                box,
                text="",
                width=46,
                bg_color=theme.BG_CARD,
                variable=self.serialize_var,
                command=lambda: on_toggle_serialize(bool(self.serialize_var.get())),
            )
            return self.serialize_switch

        add_list_row(
            card,
            row=2,
            title="防衝突依序執行",
            subtitle="啟用後同時僅運行一款遊戲自動化，避免鍵鼠、視窗焦點與反作弊衝突",
            control_builder=_build_serialize_switch,
            subtitle_labels=subtitle_labels,
        )
        add_divider(card, 3)

        self.cooldown_var = ctk.StringVar(value=str(settings.cooldown_seconds))
        add_list_row(
            card,
            row=4,
            title="跨遊戲切換冷卻（秒）",
            subtitle="依序連跑時，前一款遊戲結束後等待指定秒數再啟動下一款（0～120）",
            subtitle_labels=subtitle_labels,
            control_builder=lambda box: ctk.CTkEntry(
                box,
                textvariable=self.cooldown_var,
                width=88,
                height=30,
                justify="center",
                bg_color=theme.BG_CARD,
                font=(theme.MONO_FONT_FAMILY, 12),
            ),
        )
        add_divider(card, 5)

        add_list_row(
            card,
            row=6,
            title="本機裝置名稱",
            subtitle="依電腦名稱分開記錄遊戲路徑，換電腦使用不會互蓋",
            subtitle_labels=subtitle_labels,
            control_builder=lambda box: theme.FlatLabel(
                box,
                text=machine_id or "LOCAL",
                font=(theme.MONO_FONT_FAMILY, 11, "bold"),
                fg_color=theme.BG_CARD_ALT,
                text_color=theme.TEXT_PRIMARY,
                anchor="center",
                padx=10,
                pady=4,
            ),
        )

    def apply_theme_colors(self) -> None:
        self.serialize_switch.configure(progress_color=theme.ACCENT)


class NotificationSection:
    """區塊 4：完成通知整合（Discord Webhook、Telegram Bot 推播與觸發條件）。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        section_idx: int,
        settings: AppSettings,
        host: ctk.CTkBaseClass,
        on_status_feedback: Callable[[str, object], None],
    ) -> None:
        self._host = host
        self._on_status_feedback = on_status_feedback
        self._dc_url_visible = False
        self._tg_token_visible = False

        card = create_section_card(parent, section_idx, "完成通知整合")
        self.card = card

        self.discord_var = ctk.StringVar(value=settings.discord_webhook_url)
        dc_line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        dc_line.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        dc_line.grid_columnconfigure(0, minsize=148)
        dc_line.grid_columnconfigure(1, weight=1)
        theme.FlatLabel(
            dc_line,
            text="Discord Webhook",
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.discord_entry = ctk.CTkEntry(
            dc_line,
            textvariable=self.discord_var,
            placeholder_text="https://discord.com/api/webhooks/...",
            show="*",
            font=(theme.MONO_FONT_FAMILY, 11),
            bg_color=theme.BG_CARD,
            height=30,
        )
        self.discord_entry.grid(row=0, column=1, sticky="ew", padx=(0, 6))
        self.dc_url_toggle_btn = theme.FlatButton(
            dc_line,
            text="顯示",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=10,
            pady=5,
            command=self._toggle_dc_url_visibility,
        )
        self.dc_url_toggle_btn.grid(row=0, column=2, padx=(0, 6))
        self.dc_test_btn = theme.FlatButton(
            dc_line,
            text="📨 發送測試",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=10,
            pady=5,
            command=self._test_discord,
        )
        self.dc_test_btn.grid(row=0, column=3)

        add_divider(card, 1)

        self.tg_token_var = ctk.StringVar(value=settings.telegram_bot_token)
        tg_tok_line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        tg_tok_line.grid(row=2, column=0, sticky="ew", padx=16, pady=12)
        tg_tok_line.grid_columnconfigure(0, minsize=148)
        tg_tok_line.grid_columnconfigure(1, weight=1)
        theme.FlatLabel(
            tg_tok_line,
            text="Telegram Bot Token",
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.tg_token_entry = ctk.CTkEntry(
            tg_tok_line,
            textvariable=self.tg_token_var,
            placeholder_text="選填，例如 123456789:AAF...",
            show="*",
            font=(theme.MONO_FONT_FAMILY, 11),
            bg_color=theme.BG_CARD,
            height=30,
        )
        self.tg_token_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self.tg_token_toggle_btn = theme.FlatButton(
            tg_tok_line,
            text="顯示",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=10,
            pady=5,
            command=self._toggle_tg_token_visibility,
        )
        self.tg_token_toggle_btn.grid(row=0, column=2)

        add_divider(card, 3)

        self.tg_chat_var = ctk.StringVar(value=settings.telegram_chat_id)
        tg_chat_line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        tg_chat_line.grid(row=4, column=0, sticky="ew", padx=16, pady=12)
        tg_chat_line.grid_columnconfigure(0, minsize=148)
        tg_chat_line.grid_columnconfigure(1, weight=1)
        theme.FlatLabel(
            tg_chat_line,
            text="Telegram Chat ID",
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        ctk.CTkEntry(
            tg_chat_line,
            textvariable=self.tg_chat_var,
            placeholder_text="接收通知的使用者或群組 Chat ID",
            font=(theme.MONO_FONT_FAMILY, 11),
            bg_color=theme.BG_CARD,
            height=30,
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self.tg_test_btn = theme.FlatButton(
            tg_chat_line,
            text="📨 發送測試",
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=10,
            pady=5,
            command=self._test_telegram,
        )
        self.tg_test_btn.grid(row=0, column=2)

        add_divider(card, 5)

        trig_line = theme.FlatFrame(card, fg_color=theme.BG_CARD)
        trig_line.grid(row=6, column=0, sticky="ew", padx=16, pady=12)
        self.notify_success_var = ctk.BooleanVar(value=settings.notify_on_success)
        self.notify_success_check = ctk.CTkCheckBox(
            trig_line,
            text="任務正常完成時發送總結通知",
            variable=self.notify_success_var,
            font=(theme.FONT_FAMILY, 12),
            bg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
        )
        self.notify_success_check.pack(anchor="w", pady=(0, 6))

        self.notify_failure_var = ctk.BooleanVar(value=settings.notify_on_failure)
        self.notify_failure_check = ctk.CTkCheckBox(
            trig_line,
            text="任務執行失敗或觸發 Watchdog 超時中止時發送警示通知",
            variable=self.notify_failure_var,
            font=(theme.FONT_FAMILY, 12),
            bg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
        )
        self.notify_failure_check.pack(anchor="w")

    def _toggle_dc_url_visibility(self) -> None:
        self._dc_url_visible = not self._dc_url_visible
        self.discord_entry.configure(show="" if self._dc_url_visible else "*")
        self.dc_url_toggle_btn.configure(text="隱藏" if self._dc_url_visible else "顯示")

    def _toggle_tg_token_visibility(self) -> None:
        self._tg_token_visible = not self._tg_token_visible
        self.tg_token_entry.configure(show="" if self._tg_token_visible else "*")
        self.tg_token_toggle_btn.configure(text="隱藏" if self._tg_token_visible else "顯示")

    def apply_theme_colors(self) -> None:
        self.notify_success_check.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)
        self.notify_failure_check.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER)

    def _test_discord(self) -> None:
        url = self.discord_var.get().strip()
        if not url:
            messagebox.showwarning("尚未填寫", "請先輸入 Discord Webhook URL。", parent=self._host.winfo_toplevel())
            return
        self.dc_test_btn.configure(state="disabled", text="發送中...")
        self._on_status_feedback("正在發送 Discord 測試通知...", theme.TEXT_SECONDARY)

        def _worker() -> None:
            ok, msg = send_discord_webhook(
                url,
                title="✅ Nexora 通知測試成功",
                description="這是一則來自 Nexora 的測試通知。\n未來任務完成、失敗或 Watchdog 超時時將會自動推播至此頻道。",
                color=0x3B82F6,
            )
            if self._host.winfo_exists():
                self._host.after(
                    0,
                    lambda: (
                        self.dc_test_btn.configure(state="normal", text="📨 發送測試"),
                        self._on_status_feedback(
                            ("✅ " if ok else "❌ ") + msg,
                            theme.SUCCESS if ok else theme.DANGER,
                        ),
                    ),
                )

        threading.Thread(target=_worker, name="TestDiscord", daemon=True).start()

    def _test_telegram(self) -> None:
        token = self.tg_token_var.get().strip()
        chat_id = self.tg_chat_var.get().strip()
        if not token or not chat_id:
            messagebox.showwarning(
                "尚未填寫", "請先完整輸入 Telegram Bot Token 與 Chat ID。", parent=self._host.winfo_toplevel()
            )
            return
        self.tg_test_btn.configure(state="disabled", text="發送中...")
        self._on_status_feedback("正在發送 Telegram 測試通知...", theme.TEXT_SECONDARY)

        def _worker() -> None:
            ok, msg = send_telegram_message(
                token,
                chat_id,
                "✅ Nexora 通知測試成功！\n未來任務完成、失敗或 Watchdog 超時時將會自動推播至此對話。",
            )
            if self._host.winfo_exists():
                self._host.after(
                    0,
                    lambda: (
                        self.tg_test_btn.configure(state="normal", text="📨 發送測試"),
                        self._on_status_feedback(
                            ("✅ " if ok else "❌ ") + msg,
                            theme.SUCCESS if ok else theme.DANGER,
                        ),
                    ),
                )

        threading.Thread(target=_worker, name="TestTelegram", daemon=True).start()
