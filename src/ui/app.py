"""Nexora V1.2.4 主視窗框架：更緊湊的預設視窗、日誌置於詳情面板下方、原子化安全升級、診斷日誌與單一實例、官方遊戲應用程式圖示與可開關日誌面板。"""

from __future__ import annotations

import logging
from pathlib import Path
import sys
import time
from tkinter import messagebox
from typing import Optional
import customtkinter as ctk

from src.core.machine_profiles import MachineProfileManager
from src.core.scheduler import SchedulerEngine
from src.core.task_manager import TaskManager
from src.core.tool_installer import ToolInstaller
from src.utils.logging_setup import log_unhandled, shutdown_logging
from src.utils.single_instance import SingleInstance
from src.models import LAYOUT_VERSION, AppSettings, LogEntry, UIEvent, migrate_window_geometry
from src.storage import ConfigStorage
from src.ui import icons, theme
from src.ui.ui_dispatch import drain_ui_queue
from src.ui.views.scheduler_view import SchedulerView
from src.ui.views.settings_view import SettingsView
from src.ui.views.workbench_view import WorkbenchView
from src.utils.win_admin import relaunch_as_admin
from src.utils.win_dialogs import ask_retry_config_locked

logger = logging.getLogger(__name__)

# 關閉程式／重啟前，等待任務進程樹結束的上限秒數。
_CLOSE_WAIT_TIMEOUT_SEC = 6.0

APP_NAME = "Nexora"
APP_VERSION = "V1.2.4"

SIDEBAR_EXPANDED_WIDTH = 176
SIDEBAR_COLLAPSED_WIDTH = 56
POLL_INTERVAL_ACTIVE_MS = 50
POLL_INTERVAL_IDLE_MS = 220


class App(ctk.CTk):
    def __init__(self, project_root: Path, single_instance: Optional[SingleInstance] = None) -> None:
        self.project_root = project_root
        self._single_instance = single_instance
        self.storage = ConfigStorage(project_root / "config", on_locked=ask_retry_config_locked)
        self.settings: AppSettings = self.storage.load_settings()

        ctk.set_appearance_mode(self.settings.appearance_mode)
        flexoki_json = self._resolve_asset_path("flexoki_theme.json")
        if flexoki_json is not None:
            ctk.set_default_color_theme(str(flexoki_json))
        else:
            ctk.set_default_color_theme("blue")
        theme.apply_color_scheme(self.settings.color_scheme)

        super().__init__()

        self.title(f"{APP_NAME} {APP_VERSION} · 二遊自動化整合器")
        self._migrate_layout_settings()
        self.geometry(self.settings.window_geometry)
        self.minsize(820, 540)
        self.configure(fg_color=theme.BG_MAIN)
        self._logo_ctk_image: Optional[ctk.CTkImage] = None
        self._window_icon_photo: object = None
        self._icon_after_id: Optional[str] = None
        self._poll_after_id: Optional[str] = None
        self._apply_window_icon()

        self.task_manager = TaskManager(self.storage, self.settings, project_root=self.project_root)
        self.tool_installer = ToolInstaller(self.project_root, self.task_manager)
        # 上次升級若被中斷（斷電、強制關閉），清除殘留暫存區並還原舊版
        for note in self.tool_installer.recover_interrupted_installs():
            logger.warning("工具安裝復原：%s", note)
        self.machine_profiles = MachineProfileManager(self.storage.config_dir, self.project_root)
        # 跨電腦隨身啟動時，自動套用這台電腦的遊戲主程式路徑紀錄
        try:
            self.machine_profiles.apply_current_machine_profile()
        except Exception as exc:
            logger.warning("套用本機遊戲路徑設定檔失敗：%s", exc)
        self.scheduler = SchedulerEngine(
            storage=self.storage,
            task_manager=self.task_manager,
            on_triggered=lambda rule, count: self.task_manager.event_queue.put(
                UIEvent(
                    kind="schedule_triggered",
                    payload={"rule_id": rule.id, "count": count},
                )
            ),
            on_missed=lambda items: self.task_manager.event_queue.put(
                UIEvent(
                    kind="schedule_missed",
                    payload={
                        "items": [(rule.name, due.strftime("%m-%d %H:%M")) for rule, due in items],
                    },
                )
            ),
        )
        self._missed_notice: Optional[ctk.CTkFrame] = None
        self._missed_notice_items: list[tuple[str, str]] = []
        self._missed_notice_after_id: Optional[str] = None

        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._nav_meta: dict[str, tuple[str, str]] = {
            "dashboard": ("grid", "任務工作台"),
            "scheduler": ("clock", "定時排程"),
            "settings": ("settings", "設定"),
        }
        self._views: dict[str, ctk.CTkFrame] = {}
        self.dashboard_view: Optional[WorkbenchView] = None
        self.scheduler_view: Optional[SchedulerView] = None
        self.settings_view: Optional[SettingsView] = None
        self._active_tab: str = "dashboard"
        self._mounted_tab: Optional[str] = None
        self._scheduler_dirty: bool = False
        self._tools_dirty: bool = False
        self._sidebar_collapsed: bool = bool(self.settings.sidebar_collapsed)
        self._settings_save_after_id: Optional[str] = None
        self._settings_dirty: bool = False
        self._last_runtime_tick: float = 0.0
        self._mini_status_tooltip_text: str = "狀態：全部待機中"

        self._build_layout(initial_tab="dashboard")
        self._bind_shortcuts()
        self.scheduler.start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_after_id = self.after(POLL_INTERVAL_ACTIVE_MS, self._poll_events)

    def _resolve_asset_path(self, filename: str) -> Optional[Path]:
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / filename)
        candidates.append(self.project_root / "assets" / filename)
        candidates.append(Path(__file__).resolve().parents[2] / "assets" / filename)
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    def _apply_window_icon(self) -> None:
        ico_path = self._resolve_asset_path("nexora.ico")
        png_path = self._resolve_asset_path("nexora.png")

        if png_path is not None:
            try:
                from PIL import Image, ImageTk

                self._window_icon_photo = ImageTk.PhotoImage(Image.open(png_path))
                self.iconphoto(True, self._window_icon_photo)
            except Exception:
                pass

        if ico_path is None:
            return
        ico_str = str(ico_path)

        def _set_ico() -> None:
            self._icon_after_id = None
            if not self.winfo_exists():
                return
            try:
                self.iconbitmap(ico_str)
                self.wm_iconbitmap(default=ico_str)
            except Exception:
                pass

        _set_ico()
        # CustomTkinter 會在視窗初始化後約 200ms 嘗試套用預設圖示，延遲再強制套用一次確保生效
        self._icon_after_id = self.after(250, _set_ico)

    def _load_sidebar_logo(self) -> Optional[ctk.CTkImage]:
        png_path = self._resolve_asset_path("nexora.png")
        if png_path is None:
            return None
        try:
            from PIL import Image

            img = Image.open(png_path)
            self._logo_ctk_image = ctk.CTkImage(light_image=img, dark_image=img, size=(28, 28))
            return self._logo_ctk_image
        except Exception:
            return None

    def _build_layout(self, initial_tab: str = "dashboard") -> None:
        initial_w = SIDEBAR_COLLAPSED_WIDTH if self._sidebar_collapsed else SIDEBAR_EXPANDED_WIDTH
        self.grid_columnconfigure(0, weight=0, minsize=initial_w)
        self.grid_columnconfigure(1, weight=0, minsize=1)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # 左側可收合窄圖示側欄（收合 62px / 展開 198px）
        self.sidebar = ctk.CTkFrame(
            self,
            width=initial_w,
            corner_radius=0,
            fg_color=theme.BG_SIDEBAR,
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(3, weight=1)
        self.sidebar.grid_columnconfigure(0, weight=1)

        # 側欄與主內容之間的 1px 分隔線
        theme.FlatFrame(self, width=1, fg_color=theme.BORDER_CARD).grid(row=0, column=1, sticky="ns")

        # 左上角：固定於左側 8px 的欄目開關圖示 + 展開時顯示品牌 Logo 與 Nexora 標題
        self.top_bar = theme.FlatFrame(self.sidebar, fg_color=theme.BG_SIDEBAR)
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=0, pady=(10, 10))
        self.top_bar.grid_columnconfigure(0, weight=0)
        self.top_bar.grid_columnconfigure(1, weight=1)

        self.sidebar_toggle_btn = ctk.CTkButton(
            self.top_bar,
            text="",
            image=icons.get_icon("menu", size=20, color=theme.TEXT_PRIMARY),
            width=40,
            height=40,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 17, "bold"),
            bg_color=theme.BG_SIDEBAR,
            fg_color=theme.BG_CARD,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            border_width=1,
            border_color=theme.BORDER_CARD,
            command=self.toggle_sidebar,
        )
        self.sidebar_toggle_btn.grid(row=0, column=0, sticky="w", padx=(8, 0))
        theme.attach_tooltip(
            self.sidebar_toggle_btn,
            lambda: "展開側欄" if self._sidebar_collapsed else "收合側欄",
        )

        self.brand_box = theme.FlatFrame(self.top_bar, fg_color=theme.BG_SIDEBAR)
        self.brand_box.grid(row=0, column=1, sticky="ew", padx=(6, 8))
        self.brand_box.grid_columnconfigure(1, weight=1)

        logo_img = self._load_sidebar_logo()
        if logo_img is not None:
            ctk.CTkLabel(self.brand_box, text="", image=logo_img, bg_color=theme.BG_SIDEBAR).grid(
                row=0, column=0, rowspan=2, padx=(0, 5), sticky="w"
            )

        theme.FlatLabel(
            self.brand_box,
            text=APP_NAME,
            font=(theme.FONT_FAMILY, 16, "bold"),
            fg_color=theme.BG_SIDEBAR,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=1, sticky="ew")
        theme.FlatLabel(
            self.brand_box,
            text=APP_VERSION,
            font=(theme.MONO_FONT_FAMILY, 10),
            fg_color=theme.BG_SIDEBAR,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=1, column=1, sticky="ew")

        # 精簡主導覽（統一圓角按鈕：任務工作台、定時排程）
        for idx, key in enumerate(("dashboard", "scheduler"), start=1):
            btn = ctk.CTkButton(
                self.sidebar,
                text="",
                width=40 if self._sidebar_collapsed else 160,
                height=42,
                corner_radius=8,
                border_width=0,
                bg_color=theme.BG_SIDEBAR,
                fg_color=theme.BG_SIDEBAR,
                hover_color=theme.NEUTRAL_BTN,
                text_color=theme.TEXT_PRIMARY,
                command=lambda k=key: self.show_tab(k),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=8, pady=3)
            self._nav_buttons[key] = btn
            shortcut_num = 1 if key == "dashboard" else 2
            theme.attach_tooltip(
                btn,
                lambda k=key, n=shortcut_num: f"{self._nav_meta[k][1]} (Ctrl+{n})" if self._sidebar_collapsed else "",
            )

        # 左下角底部區：展開時顯示精簡運行狀態 + 固定建置於窄側欄上的設定按鈕
        self.sidebar_footer = theme.FlatFrame(self.sidebar, fg_color=theme.BG_SIDEBAR)
        self.sidebar_footer.grid(row=4, column=0, sticky="ew", padx=8, pady=(6, 10))
        self.sidebar_footer.grid_columnconfigure(0, weight=1)

        self.status_card = ctk.CTkFrame(
            self.sidebar_footer,
            bg_color=theme.BG_SIDEBAR,
            fg_color=theme.BG_CARD,
            corner_radius=8,
            border_width=1,
            border_color=theme.BORDER_CARD,
        )
        self.status_card.grid(row=0, column=0, sticky="ew", pady=(0, 6))

        theme.FlatLabel(
            self.status_card,
            text=f" {self.machine_profiles.machine_id}",
            image=icons.get_icon("home", size=13, color=theme.TEXT_MUTED),
            compound="left",
            font=(theme.MONO_FONT_FAMILY, 11),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_MUTED,
            anchor="w",
        ).pack(fill="x", padx=8, pady=(6, 2))

        self.queue_badge = theme.FlatLabel(
            self.status_card,
            text="狀態：全部待機中",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.queue_badge.pack(fill="x", padx=8, pady=(0, 6))

        # 收合側欄時的迷你狀態指示點（讓使用者一眼辨識是否有任務運行中）
        self.mini_status_dot = theme.FlatLabel(
            self.sidebar_footer,
            text="●",
            font=(theme.FONT_FAMILY, 14),
            fg_color=theme.BG_SIDEBAR,
            text_color=theme.TEXT_MUTED,
            anchor="center",
            pady=3,
        )
        self.mini_status_dot.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        theme.attach_tooltip(self.mini_status_dot, lambda: self._mini_status_tooltip_text)

        # 左下角設定按鈕
        self.settings_btn = ctk.CTkButton(
            self.sidebar_footer,
            text="",
            width=40 if self._sidebar_collapsed else 160,
            height=42,
            corner_radius=8,
            border_width=0,
            bg_color=theme.BG_SIDEBAR,
            fg_color=theme.BG_SIDEBAR,
            hover_color=theme.NEUTRAL_BTN,
            text_color=theme.TEXT_PRIMARY,
            command=lambda: self.show_tab("settings"),
        )
        self.settings_btn.grid(row=1, column=0, sticky="ew")
        self._nav_buttons["settings"] = self.settings_btn
        theme.attach_tooltip(
            self.settings_btn,
            lambda: "設定 (Ctrl+3)" if self._sidebar_collapsed else "",
        )

        # 右側主內容區（明確底色 + 單一掛載 + 零 Canvas，避免多層疊圖破圖與重繪卡頓）
        self.content = theme.FlatFrame(self, fg_color=theme.BG_MAIN)
        self.content.grid(row=0, column=2, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self._mounted_tab = None
        self._apply_sidebar_visual_state()
        self.show_tab(initial_tab)

    def _get_or_create_view(self, tab_key: str) -> ctk.CTkFrame:
        view = self._views.get(tab_key)
        if view is not None:
            return view

        if tab_key == "dashboard":
            self.dashboard_view = WorkbenchView(
                self.content,
                task_manager=self.task_manager,
                scheduler=self.scheduler,
                logs_dir=self.project_root / "logs",
                machine_profiles=self.machine_profiles,
                on_open_hub=lambda: self.show_tab("settings", settings_section="tools"),
                on_tasks_mutated=self._on_tasks_mutated,
                initial_log_visible=bool(self.settings.show_log_panel),
                on_log_visibility_changed=self._on_log_visibility_changed,
            )
            view = self.dashboard_view
        elif tab_key == "scheduler":
            self.scheduler_view = SchedulerView(
                self.content,
                task_manager=self.task_manager,
                scheduler=self.scheduler,
                on_switch_to_dashboard=lambda: self.show_tab("dashboard"),
            )
            self._scheduler_dirty = False
            view = self.scheduler_view
        elif tab_key == "settings":
            self.settings_view = SettingsView(
                self.content,
                storage=self.storage,
                settings=self.settings,
                installer=self.tool_installer,
                machine_id=self.machine_profiles.machine_id,
                on_select_color_scheme=self.change_color_scheme,
                on_toggle_dark_mode=self.set_dark_mode,
                on_toggle_serialize=self.set_serialize_execution,
                on_restart_as_admin=self._restart_as_admin,
                on_tasks_mutated=self._on_tasks_mutated,
            )
            self._tools_dirty = False
            view = self.settings_view
        else:
            raise ValueError(f"Unknown tab key: {tab_key}")

        self._views[tab_key] = view
        return view

    # ------------------------------------------------------------------
    # 全域快捷鍵與延遲存檔
    # ------------------------------------------------------------------
    def _bind_shortcuts(self) -> None:
        self.bind("<Control-Key-1>", lambda _e: self.show_tab("dashboard"))
        self.bind("<Control-Key-2>", lambda _e: self.show_tab("scheduler"))
        self.bind("<Control-Key-3>", lambda _e: self.show_tab("settings"))
        self.bind("<Control-f>", self._on_ctrl_f)
        self.bind("<Control-F>", self._on_ctrl_f)
        self.bind("<Control-l>", self._on_ctrl_l)
        self.bind("<Control-L>", self._on_ctrl_l)

    def _on_ctrl_f(self, _event: object = None) -> None:
        if self._active_tab == "dashboard" and self.dashboard_view is not None:
            self.dashboard_view.focus_log_search()

    def _on_ctrl_l(self, _event: object = None) -> None:
        if self._active_tab == "dashboard" and self.dashboard_view is not None:
            self.dashboard_view.toggle_log_panel()

    def _on_log_visibility_changed(self, visible: bool) -> None:
        self.settings.show_log_panel = bool(visible)
        self._schedule_settings_save()

    def _schedule_settings_save(self, delay_ms: int = 600) -> None:
        self._settings_dirty = True
        if self._settings_save_after_id is not None:
            try:
                self.after_cancel(self._settings_save_after_id)
            except Exception:
                pass
        self._settings_save_after_id = self.after(delay_ms, self._flush_settings_save)

    def _migrate_layout_settings(self) -> None:
        """版面世代升級時一次性將舊版較大的視窗縮回新預設，之後沿用使用者自行調整的大小。"""
        if self.settings.layout_version >= LAYOUT_VERSION:
            return
        self.settings.window_geometry = migrate_window_geometry(self.settings.window_geometry)
        self.settings.layout_version = LAYOUT_VERSION
        try:
            self.storage.save_settings(self.settings)
        except Exception as exc:
            logger.warning("寫入設定檔失敗：%s", exc)

    def _flush_settings_save(self) -> None:
        self._settings_save_after_id = None
        if not self._settings_dirty:
            return
        self._settings_dirty = False
        try:
            self.storage.save_settings(self.settings)
        except Exception as exc:
            logger.warning("寫入設定檔失敗：%s", exc)

    # ------------------------------------------------------------------
    # 可收合窄圖示側欄切換
    # ------------------------------------------------------------------
    def toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self.settings.sidebar_collapsed = self._sidebar_collapsed
        self._schedule_settings_save()
        self._apply_sidebar_visual_state()

    def _apply_sidebar_visual_state(self) -> None:
        collapsed = self._sidebar_collapsed
        target_w = SIDEBAR_COLLAPSED_WIDTH if collapsed else SIDEBAR_EXPANDED_WIDTH
        nav_padx = 8

        self.grid_columnconfigure(0, weight=0, minsize=target_w)
        self.sidebar.configure(width=target_w)
        self.sidebar_footer.grid_configure(padx=nav_padx)

        if collapsed:
            self.brand_box.grid_remove()
            self.status_card.grid_remove()
            self.mini_status_dot.grid()
        else:
            self.brand_box.grid()
            self.mini_status_dot.grid_remove()
            self.status_card.grid()

        for key, btn in self._nav_buttons.items():
            icon_name, label = self._nav_meta[key]
            is_active = key == self._active_tab
            icon_img = icons.get_icon(
                icon_name,
                size=20,
                color="#FFFCF0" if is_active else theme.TEXT_PRIMARY,
            )
            if key != "settings":
                btn.grid_configure(padx=nav_padx)
            if collapsed:
                btn.configure(
                    text="",
                    image=icon_img,
                    compound="left",
                    anchor="center",
                    width=40,
                    font=(theme.FONT_FAMILY, 17),
                )
            else:
                btn.configure(
                    text=f"  {label}",
                    image=icon_img,
                    compound="left",
                    anchor="w",
                    width=160,
                    font=(theme.FONT_FAMILY, 14, "bold"),
                )

    def show_tab(self, tab_key: str, settings_section: Optional[str] = None) -> None:
        # 舊版 "hub" 入口自動導向設定頁並直接定位至「開源工具中心」子分頁
        if tab_key == "hub":
            tab_key = "settings"
            settings_section = settings_section or "tools"
        if tab_key not in self._nav_meta:
            return
        if self._mounted_tab == tab_key:
            if tab_key == "settings" and settings_section and self.settings_view is not None:
                self.settings_view.show_section(settings_section)
            return

        prev_key = self._mounted_tab
        if prev_key is not None and prev_key in self._views:
            self._views[prev_key].grid_remove()

        target_view = self._get_or_create_view(tab_key)
        target_view.grid(row=0, column=0, sticky="nsew")
        self._mounted_tab = tab_key
        self._active_tab = tab_key

        if prev_key is not None and prev_key in self._nav_buttons:
            prev_icon_name = self._nav_meta[prev_key][0]
            self._nav_buttons[prev_key].configure(
                fg_color=theme.BG_SIDEBAR,
                hover_color=theme.NEUTRAL_BTN,
                text_color=theme.TEXT_PRIMARY,
                image=icons.get_icon(prev_icon_name, size=18, color=theme.TEXT_PRIMARY),
            )
        if tab_key in self._nav_buttons:
            active_icon_name = self._nav_meta[tab_key][0]
            self._nav_buttons[tab_key].configure(
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                text_color="#FFFCF0",
                image=icons.get_icon(active_icon_name, size=18, color="#FFFCF0"),
            )

        if tab_key == "scheduler" and self.scheduler_view is not None:
            if self._scheduler_dirty:
                self.scheduler_view.refresh()
                self._scheduler_dirty = False
            from datetime import datetime

            self.scheduler_view.clock_label.configure(
                text=f"目前時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
        elif tab_key == "settings" and self.settings_view is not None:
            if settings_section:
                self.settings_view.show_section(settings_section)
            if self._tools_dirty:
                self.settings_view.refresh_tools()
                self._tools_dirty = False

    def _on_tasks_mutated(self) -> None:
        if self.dashboard_view is not None:
            self.dashboard_view.refresh()
        if self.scheduler_view is not None and self._mounted_tab == "scheduler":
            self.scheduler_view.refresh()
            self._scheduler_dirty = False
        else:
            self._scheduler_dirty = True

        if self.settings_view is not None and self._mounted_tab == "settings":
            self.settings_view.refresh_tools()
            self._tools_dirty = False
        else:
            self._tools_dirty = True

    def set_serialize_execution(self, enabled: bool) -> None:
        self.task_manager.set_serialize_execution(bool(enabled))

    def set_dark_mode(self, is_dark: bool) -> None:
        mode = "Dark" if is_dark else "Light"
        if self.settings_view is not None:
            self.settings_view.sync_dark_mode_ui(bool(is_dark))
        if self.settings.appearance_mode == mode:
            return
        self.settings.appearance_mode = mode
        ctk.set_appearance_mode(mode)
        self.storage.save_settings(self.settings)
        self.update_idletasks()

    def change_color_scheme(self, scheme_id: str) -> None:
        """免重啟即時原地切換 Flexoki 色系：僅更新強調色元件，零閃屏、零重建、保留捲動與未儲存欄位。"""
        scheme = theme.apply_color_scheme(scheme_id)
        if self.settings.color_scheme == scheme.id and self._mounted_tab is not None:
            return
        self.settings.color_scheme = scheme.id
        self.storage.save_settings(self.settings)

        active_btn = self._nav_buttons.get(self._active_tab)
        if active_btn is not None:
            active_btn.configure(
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                text_color="#FFFCF0",
            )

        if self.dashboard_view is not None:
            self.dashboard_view.apply_theme_colors()
        if self.settings_view is not None:
            self.settings_view.apply_theme_colors()
        if self.scheduler_view is not None:
            self.scheduler_view.apply_theme_colors()

        self._update_sidebar_status()
        self.update_idletasks()

    def _restart_as_admin(self) -> None:
        if self.task_manager.has_active_tasks():
            if not messagebox.askyesno(
                "以管理員重啟",
                "目前仍有執行中或排隊中的任務，重啟前將先停止它們。是否繼續？",
                parent=self,
            ):
                return
            self.task_manager.stop_all(wait_timeout=_CLOSE_WAIT_TIMEOUT_SEC)

        entry_script = self.project_root / "main.py"
        # 新行程啟動時會檢查單一實例鎖，所以必須先釋放；提權失敗再取回
        if self._single_instance is not None:
            self._single_instance.release()
        if relaunch_as_admin(entry_script):
            logger.info("以管理員身分重新啟動，關閉目前行程。")
            self.scheduler.stop()
            self.destroy()
        else:
            if self._single_instance is not None:
                self._single_instance.acquire()
            messagebox.showwarning("取消提權", "未能取得系統管理員權限，將維持目前模式繼續執行。", parent=self)

    def _update_sidebar_status(self, snapshot: Optional[dict[str, object]] = None) -> None:
        snap = snapshot or self.task_manager.get_runtime_snapshot()
        running = len(snap["running_elapsed"])  # type: ignore[arg-type]
        queued = len(snap["queue_ids"])  # type: ignore[arg-type]
        cooldown_rem = float(snap["cooldown_remaining"])  # type: ignore[arg-type]
        if running == 0 and cooldown_rem > 0.2:
            summary = f"冷卻中：{max(1, int(round(cooldown_rem)))}s · 排隊：{queued}"
            color = theme.ACCENT
            self.queue_badge.configure(text=summary, text_color=color)
            self.mini_status_dot.configure(text_color=color)
            self._mini_status_tooltip_text = summary
        elif running or queued:
            summary = f"執行中：{running} · 排隊：{queued}"
            color = theme.SUCCESS if running else theme.ACCENT
            self.queue_badge.configure(text=summary, text_color=color)
            self.mini_status_dot.configure(text_color=color)
            self._mini_status_tooltip_text = summary
        else:
            self.queue_badge.configure(text="狀態：全部待機中", text_color=theme.TEXT_SECONDARY)
            self.mini_status_dot.configure(text_color=theme.TEXT_MUTED)
            self._mini_status_tooltip_text = "狀態：全部待機中"

    def _show_missed_notice(self, items: list[tuple[str, str]]) -> None:
        """錯過排程的非打擾提示：右下角小卡片，可手動關閉，20 秒後自動收起；不會自動補跑任務。"""
        if not items:
            return
        self._missed_notice_items.extend(items)
        if self._missed_notice is not None:
            self._missed_notice.destroy()
            self._missed_notice = None
        if self._missed_notice_after_id is not None:
            try:
                self.after_cancel(self._missed_notice_after_id)
            except Exception:
                pass
            self._missed_notice_after_id = None

        shown = self._missed_notice_items
        parts = [f"「{name}」應於 {when}" for name, when in shown[:3]]
        if len(shown) > 3:
            parts.append(f"等 {len(shown)} 筆")
        text = (
            "定時排程錯過：" + "、".join(parts) + "。\n"
            "Nexora 未運行或電腦睡眠，已略過，未自動補跑（可於「定時排程」頁手動執行）。"
        )

        card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_CARD,
            corner_radius=8,
        )
        card.place(relx=1.0, rely=1.0, x=-16, y=-16, anchor="se")
        ctk.CTkLabel(
            card,
            text=text,
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
            justify="left",
            wraplength=420,
        ).grid(row=0, column=0, padx=(12, 6), pady=10, sticky="w")
        ctk.CTkButton(
            card,
            text="關閉",
            width=56,
            height=28,
            corner_radius=6,
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN_HOVER,
            hover_color=theme.BORDER_CARD,
            text_color=theme.TEXT_PRIMARY,
            command=self._dismiss_missed_notice,
        ).grid(row=0, column=1, padx=(0, 10), pady=10)
        card.lift()
        self._missed_notice = card
        self._missed_notice_after_id = self.after(20000, self._dismiss_missed_notice)

    def _dismiss_missed_notice(self) -> None:
        if self._missed_notice_after_id is not None:
            try:
                self.after_cancel(self._missed_notice_after_id)
            except Exception:
                pass
            self._missed_notice_after_id = None
        if self._missed_notice is not None:
            self._missed_notice.destroy()
            self._missed_notice = None
        self._missed_notice_items = []

    def _poll_events(self) -> None:
        self._poll_after_id = None
        if not self.winfo_exists():
            return
        # 先處理背景執行緒交回的 Tk 操作（僅在主執行緒執行）
        drain_ui_queue()
        events = self.task_manager.drain_events(max_items=150)
        log_batch: list[LogEntry] = []
        status_changed = False

        for ev in events:
            if ev.kind == "log":
                entry = ev.payload.get("entry")
                if isinstance(entry, LogEntry):
                    log_batch.append(entry)
            elif ev.kind == "status":
                status_changed = True
                if self.dashboard_view is not None:
                    self.dashboard_view.handle_status_event(
                        task_id=ev.payload["task_id"],
                        status=ev.payload["status"],
                        last_run_at=ev.payload.get("last_run_at"),
                        last_exit_code=ev.payload.get("last_exit_code"),
                    )
            elif ev.kind == "queue":
                status_changed = True
            elif ev.kind == "schedule_triggered":
                if self.scheduler_view is not None and self._mounted_tab == "scheduler":
                    self.scheduler_view.refresh()
                else:
                    self._scheduler_dirty = True
            elif ev.kind == "schedule_missed":
                self._show_missed_notice(list(ev.payload.get("items", [])))

        if log_batch and self.dashboard_view is not None:
            self.dashboard_view.append_log_entries(log_batch)

        snap = self.task_manager.get_runtime_snapshot()
        is_busy = bool(snap["running_elapsed"] or snap["queue_ids"] or float(snap["cooldown_remaining"]) > 0.0)  # type: ignore[arg-type]
        now_mono = time.monotonic()
        if status_changed or (is_busy and now_mono - self._last_runtime_tick >= 0.95):
            self._last_runtime_tick = now_mono
            self._update_sidebar_status(snap)
            if self.dashboard_view is not None:
                self.dashboard_view.tick_runtime_ui()

        next_ms = (
            POLL_INTERVAL_ACTIVE_MS
            if (events or is_busy)
            else POLL_INTERVAL_IDLE_MS
        )
        self._poll_after_id = self.after(next_ms, self._poll_events)

    def _cancel_pending_after_callbacks(self) -> None:
        """銷毀視窗前取消所有已排程的 after() 回呼，避免 Tk 出現 invalid command name 警訊。"""
        for attr in ("_poll_after_id", "_icon_after_id", "_settings_save_after_id", "_missed_notice_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        if self.scheduler_view is not None:
            self.scheduler_view.cancel_timers()
        if self.dashboard_view is not None:
            reload_id = getattr(self.dashboard_view, "_log_reload_after_id", None)
            if reload_id is not None:
                try:
                    self.dashboard_view.after_cancel(reload_id)
                except Exception:
                    pass
                self.dashboard_view._log_reload_after_id = None
            log_panel = getattr(self.dashboard_view, "log_panel", None)
            if log_panel is not None:
                search_id = getattr(log_panel, "_log_search_after_id", None)
                if search_id is not None:
                    try:
                        log_panel.after_cancel(search_id)
                    except Exception:
                        pass
                    log_panel._log_search_after_id = None
        # 僅取消尚未觸發的 CustomTkinter 內部計時器，不直接 deletecommand，避免與子元件 Misc.destroy() 衝突
        try:
            for after_id in self.tk.call("after", "info"):
                try:
                    self.tk.call("after", "cancel", after_id)
                except Exception:
                    pass
        except Exception:
            pass

    def destroy(self) -> None:
        self._cancel_pending_after_callbacks()
        super().destroy()

    def report_callback_exception(self, exc: type[BaseException], val: BaseException, tb: object) -> None:
        """Tk 事件回呼中的例外：寫入日誌，再沿用 Tk 預設處理（輸出到 stderr）。"""
        log_unhandled(exc, val, tb, where="Tk 事件回呼")  # type: ignore[arg-type]
        super().report_callback_exception(exc, val, tb)  # type: ignore[arg-type]

    def _on_close(self) -> None:
        has_tasks = self.task_manager.has_active_tasks()
        has_installs = self.tool_installer.has_active_installs() or (
            self.settings_view is not None and self.settings_view.has_active_tool_jobs()
        )
        if has_tasks or has_installs:
            reasons: list[str] = []
            if has_tasks:
                reasons.append("自動化任務正在執行或排隊中")
            if has_installs:
                reasons.append("開源工具正在下載、升級或收納中")
            detail = "與".join(reasons)
            if not messagebox.askyesno(
                "確認關閉",
                f"目前仍有{detail}，關閉視窗將強制中止這些作業。\n確定要結束程式嗎？",
                parent=self,
            ):
                return
            # 先停排程，避免等待期間又派發新任務；再取消工具下載並等進程樹確實結束，
            # 否則主程式結束時背景停止執行緒會被直接砍掉，工具／遊戲會繼續執行。
            self.scheduler.stop()
            if has_installs and self.settings_view is not None:
                self.settings_view.cancel_active_tool_jobs()
            if has_tasks and not self.task_manager.stop_all(wait_timeout=_CLOSE_WAIT_TIMEOUT_SEC):
                logger.warning("關閉程式時有任務在 %.0f 秒內未能完全結束。", _CLOSE_WAIT_TIMEOUT_SEC)

        if self.settings_view is not None:
            try:
                self.settings_view.flush_pending_auto_save()
            except Exception as exc:
                logger.warning("關閉視窗前儲存設定頁待存變更失敗：%s", exc)

        try:
            self.settings.window_geometry = self.geometry()
            self._settings_dirty = True
            self._flush_settings_save()
        except Exception as exc:
            logger.warning("關閉視窗時儲存視窗幾何資訊失敗：%s", exc)

        self.scheduler.stop()
        self._cancel_pending_after_callbacks()
        logger.info("Nexora 正常關閉。")
        if self._single_instance is not None:
            self._single_instance.release()
        shutdown_logging()
        self.destroy()
