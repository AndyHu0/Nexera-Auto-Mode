"""開源工具條列元件：供系統設定頁內嵌七款遊戲八大開源項目之一鍵下載安裝、檢查更新與本機收納。"""

from __future__ import annotations

from pathlib import Path
import threading
from tkinter import filedialog, messagebox
from typing import Callable, Optional
import webbrowser
import customtkinter as ctk

from src.catalog import CatalogTool
from src.core.tool_installer import (
    CancelledError,
    ReleaseAsset,
    ReleaseInfo,
    ToolInstaller,
    fetch_latest_release,
    filter_and_sort_assets,
    is_newer_version,
)
from src.ui import icons, theme
from src.ui.ui_dispatch import post_to_ui, run_if_alive
from src.utils.win_admin import open_in_explorer


class _CatalogToolMixin:
    """開源工具項目共用的狀態刷新、版本查詢、下載與本機收納邏輯。"""

    def _safe_ui(self, fn: Callable[[], None]) -> None:
        """可於背景執行緒呼叫：回呼排入主執行緒佇列，於主執行緒再檢查元件是否仍存在。"""
        post_to_ui(lambda: run_if_alive(self, fn))

    def _set_progress(self, value: float) -> None:
        bar = getattr(self, "progress_bar", None)
        if bar is not None:
            bar.set(max(0.0, min(1.0, value)))

    def refresh_install_state(self) -> None:
        meta = self.installer.get_installed_meta(self.tool.id)
        install_dir = self.installer.tool_dir(self.tool.id)
        has_dir = install_dir.is_dir() and any(install_dir.iterdir())

        self.open_dir_btn.configure(state="normal" if has_dir else "disabled")

        if meta is None:
            if self._release:
                self.version_badge.configure(
                    text=f"最新：{self._release.tag_name}",
                    text_color=theme.ACCENT,
                )
            else:
                self.version_badge.configure(text="尚未安裝", text_color=theme.TEXT_SECONDARY)
            if not self._busy:
                self.install_btn.configure(
                    text=getattr(self, "_idle_install_text", " 一鍵下載安裝"),
                    image=icons.get_icon("download", size=13, color="#FFFCF0"),
                    fg_color=theme.ACCENT,
                    hover_color=theme.ACCENT_HOVER,
                    text_color="#FFFCF0",
                    border_width=0,
                )
        else:
            if self._release and meta.source == "github" and is_newer_version(self._release.tag_name, meta.version):
                self.version_badge.configure(
                    text=f"可更新 {meta.version} → {self._release.tag_name}",
                    text_color=theme.WARNING,
                )
                if not self._busy:
                    self.install_btn.configure(
                        text=" 一鍵更新版本",
                        image=icons.get_icon("upload", size=13, color="#FFFCF0"),
                        fg_color=theme.ACCENT,
                        hover_color=theme.ACCENT_HOVER,
                        text_color="#FFFCF0",
                        border_width=0,
                    )
            else:
                self.version_badge.configure(
                    text=f"已安裝 {meta.version}",
                    text_color=theme.SUCCESS,
                )
                if not self._busy:
                    self.install_btn.configure(
                        text=" 重新下載 / 更新",
                        image=icons.get_icon("refresh", size=13, color=theme.ACCENT),
                        fg_color=theme.ACCENT_SOFT,
                        hover_color=theme.NEUTRAL_BTN_HOVER,
                        text_color=theme.ACCENT,
                        border_width=1,
                        border_color=theme.ACCENT,
                    )

    def check_update_async(self) -> None:
        if self._busy:
            return
        self.check_btn.configure(state="disabled", text=" 查詢中...")
        self.status_label.configure(
            text=f"正在向 GitHub 查詢 {self.tool.repo} 最新版本...",
            text_color=theme.TEXT_SECONDARY,
        )

        def _worker() -> None:
            try:
                release = fetch_latest_release(self.tool.repo)
                assets = filter_and_sort_assets(self.tool, release.assets)
                self._safe_ui(lambda: self._apply_release_info(release, assets))
            except Exception as exc:
                msg = str(exc)
                self._safe_ui(lambda: self._on_check_error(msg))

        threading.Thread(target=_worker, name=f"Check-{self.tool.id}", daemon=True).start()

    def _on_check_error(self, message: str) -> None:
        self.check_btn.configure(state="disabled" if self._busy else "normal", text=" 檢查版本")
        self.status_label.configure(text=f"查詢失敗：{message}", text_color=theme.DANGER)

    def is_busy(self) -> bool:
        return bool(self._busy)

    def request_cancel(self) -> None:
        if self._busy:
            self._cancel_event.set()

    def start_install_if_idle(self) -> bool:
        """若目前未在執行任務則觸發下載安裝，供批次安裝呼叫。"""
        if self._busy:
            return False
        self._on_install_or_cancel()
        return True

    def _on_install_or_cancel(self) -> None:
        if self._busy:
            self._cancel_event.set()
            self.status_label.configure(text="正在取消下載...", text_color=theme.WARNING)
            return

        self._busy = True
        self._cancel_event.clear()
        self._set_progress(0.02)
        self.install_btn.configure(
            text=" 取消下載",
            image=icons.get_icon("x", size=13, color="#FFFCF0"),
            fg_color=theme.DANGER,
            hover_color=theme.DANGER_HOVER,
            text_color="#FFFCF0",
            border_width=0,
        )
        self.import_btn.configure(state="disabled")
        self.check_btn.configure(state="disabled")

        proxy = self.get_proxy()
        chosen_release = self._release
        chosen_asset = self._asset_label_map.get(self.asset_var.get())

        def _on_progress(text: str, ratio: float) -> None:
            self._safe_ui(
                lambda: (
                    self._set_progress(ratio),
                    self.status_label.configure(text=text, text_color=theme.TEXT_PRIMARY),
                )
            )

        def _worker() -> None:
            try:
                rel = chosen_release
                asset = chosen_asset
                if rel is None or asset is None:
                    _on_progress(f"查詢 {self.tool.repo} 最新 Release...", 0.03)
                    rel = fetch_latest_release(self.tool.repo)
                    assets = filter_and_sort_assets(self.tool, rel.assets)
                    self._safe_ui(lambda r=rel, a=assets: self._apply_release_info(r, a))
                    if not assets:
                        raise RuntimeError("此項目最新 Release 找不到可下載的壓縮檔或執行檔。")
                    asset = assets[0]

                meta, task = self.installer.install_from_release(
                    tool=self.tool,
                    release=rel,
                    asset=asset,
                    on_progress=_on_progress,
                    cancel_event=self._cancel_event,
                    github_proxy=proxy,
                )
                self._safe_ui(lambda: self._on_install_success(meta.version, task.name))
            except CancelledError:
                self._safe_ui(lambda: self._on_install_finish("已取消下載。", is_error=False))
            except Exception as exc:
                err_msg = str(exc)
                self._safe_ui(lambda: self._on_install_finish(f"安裝失敗：{err_msg}", is_error=True))

        threading.Thread(target=_worker, name=f"Install-{self.tool.id}", daemon=True).start()

    def _on_install_success(self, version: str, task_name: str) -> None:
        self._busy = False
        self.import_btn.configure(state="normal")
        self.check_btn.configure(state="normal")
        self._set_progress(1.0)
        self.status_label.configure(
            text=f"已安裝 {version}，並加入「{task_name}」至工作台。",
            text_color=theme.SUCCESS,
        )
        self.refresh_install_state()
        self.on_installed()

    def _on_install_finish(self, message: str, is_error: bool) -> None:
        self._busy = False
        self.import_btn.configure(state="normal")
        self.check_btn.configure(state="normal")
        self._set_progress(0.0)
        self.status_label.configure(
            text=message,
            text_color=theme.DANGER if is_error else theme.WARNING,
        )
        self.refresh_install_state()

    def _import_existing_folder(self) -> None:
        if self._busy:
            return
        folder = filedialog.askdirectory(
            parent=self.winfo_toplevel(),
            title=f"選擇本機既有的「{self.tool.name}」資料夾以收納進 tools/{self.tool.id}",
        )
        if not folder:
            return

        if not messagebox.askyesno(
            "確認收納本機工具",
            f"即將把資料夾：\n{folder}\n\n複製收納至本程式的 tools\\{self.tool.id} 目錄（不刪除原資料夾），並自動建立可攜式任務卡片。\n確定繼續嗎？",
            parent=self.winfo_toplevel(),
        ):
            return

        self._busy = True
        self.install_btn.configure(state="disabled")
        self.import_btn.configure(state="disabled")
        self._set_progress(0.25)
        self.status_label.configure(
            text="正在複製資料夾至 tools/（大型工具可能需要十餘秒）...",
            text_color=theme.TEXT_PRIMARY,
        )

        def _worker() -> None:
            try:
                meta, task = self.installer.import_local_folder(
                    source_dir=Path(folder),
                    tool=self.tool,
                    on_progress=lambda text, ratio: self._safe_ui(
                        lambda: (
                            self._set_progress(ratio),
                            self.status_label.configure(text=text, text_color=theme.TEXT_PRIMARY),
                        )
                    ),
                )
                self._safe_ui(lambda: self._on_import_done(meta.version, task.name))
            except Exception as exc:
                msg = str(exc)
                self._safe_ui(lambda: self._on_import_error(msg))

        threading.Thread(target=_worker, name=f"Import-{self.tool.id}", daemon=True).start()

    def _on_import_done(self, version: str, task_name: str) -> None:
        self._busy = False
        self.install_btn.configure(state="normal")
        self.import_btn.configure(state="normal")
        self._set_progress(1.0)
        self.status_label.configure(
            text=f"收納完成（{version}）！已建立可攜式任務「{task_name}」。",
            text_color=theme.SUCCESS,
        )
        self.refresh_install_state()
        self.on_installed()

    def _on_import_error(self, message: str) -> None:
        self._busy = False
        self.install_btn.configure(state="normal")
        self.import_btn.configure(state="normal")
        self._set_progress(0.0)
        self.status_label.configure(text=f"收納失敗：{message}", text_color=theme.DANGER)

    def _open_install_dir(self) -> None:
        target = self.installer.tool_dir(self.tool.id)
        if not open_in_explorer(str(target)):
            messagebox.showwarning("無法開啟", f"目錄尚未建立：{target}", parent=self.winfo_toplevel())


class CatalogToolRow(_CatalogToolMixin, theme.FlatFrame):
    """零多餘 Canvas 的輕量條列式開源項目列，內嵌於獨立設定頁的「開源工具下載與更新」區塊。

    直接於單一 FlatFrame 以 Grid 佈局兩列，進度條與多套件切換選單僅於需要時延遲建立，降低畫布數量與切換耗時。
    """

    _idle_install_text = " 下載安裝"

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        tool: CatalogTool,
        installer: ToolInstaller,
        get_proxy: Callable[[], str],
        on_installed: Callable[[], None],
        on_select_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        theme.FlatFrame.__init__(self, parent, fg_color=theme.BG_CARD)
        self.tool = tool
        self.installer = installer
        self.get_proxy = get_proxy
        self.on_installed = on_installed
        self._on_select_changed = on_select_changed

        self._release: Optional[ReleaseInfo] = None
        self._assets: list[ReleaseAsset] = []
        self._asset_label_map: dict[str, ReleaseAsset] = {}
        self._busy: bool = False
        self._cancel_event = threading.Event()
        self.asset_var = ctk.StringVar(value="自動抓取最新發行包")
        self.asset_menu: Optional[ctk.CTkOptionMenu] = None
        self.progress_bar: Optional[ctk.CTkProgressBar] = None

        self.grid_columnconfigure(2, weight=1)
        self._build_row_ui()
        self.refresh_install_state()

    def _build_row_ui(self) -> None:
        # 第一列：勾選 + 遊戲徽章 + 名稱（左）| 版本狀態 + 主動作鈕（右）
        self.select_var = ctk.BooleanVar(value=False)
        if self._on_select_changed is not None:
            self.select_var.trace_add("write", lambda *_: self._on_select_changed())
        self.select_check = theme.FlatCheckBox(
            self,
            variable=self.select_var,
            fg_color=theme.BG_CARD,
            accent_color=theme.ACCENT,
        )
        self.select_check.grid(row=0, column=0, sticky="w", padx=(12, 4), pady=(10, 4))

        vis = icons.get_game_visual(self.tool.game, self.tool.id)
        self.game_badge = theme.FlatLabel(
            self,
            text=f" {self.tool.game} ",
            image=icons.get_game_icon(self.tool.game, self.tool.id, size=18),
            compound="left",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=vis.soft_bg,
            text_color=vis.accent,
            anchor="center",
            padx=6,
            pady=3,
        )
        self.game_badge.grid(row=0, column=1, sticky="w", padx=(0, 8), pady=(8, 3))

        self.name_lbl = theme.FlatLabel(
            self,
            text=self.tool.name,
            font=(theme.FONT_FAMILY, 14, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        self.name_lbl.grid(row=0, column=2, sticky="ew", padx=(0, 8), pady=(8, 3))

        self.version_badge = theme.FlatLabel(
            self,
            text="尚未安裝",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_CARD_ALT,
            text_color=theme.TEXT_SECONDARY,
            anchor="center",
            padx=7,
            pady=3,
        )
        self.version_badge.grid(row=0, column=3, sticky="e", padx=(0, 6), pady=(8, 3))

        self.install_btn = theme.FlatButton(
            self,
            text=self._idle_install_text,
            image=icons.get_icon("download", size=14, color="#FFFCF0"),
            compound="left",
            font=(theme.FONT_FAMILY, 12, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            text_color="#FFFCF0",
            padx=10,
            pady=5,
            command=self._on_install_or_cancel,
        )
        self.install_btn.grid(row=0, column=4, sticky="e", padx=(0, 12), pady=(8, 3))

        # 第二列：狀態說明（左）| 輔助按鈕（右）
        self.status_label = theme.FlatLabel(
            self,
            text=f"{self.tool.repo} · tools\\{self.tool.id}",
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=280,
        )
        self.status_label.grid(row=1, column=0, columnspan=3, sticky="ew", padx=(36, 8), pady=(0, 8))

        sub_btns = theme.FlatFrame(self, fg_color=theme.BG_CARD)
        sub_btns.grid(row=1, column=3, columnspan=2, sticky="e", padx=(0, 14), pady=(0, 10))

        self.check_btn = theme.FlatButton(
            sub_btns,
            text=" 檢查版本",
            image=icons.get_icon("refresh", size=12, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=8,
            pady=3,
            command=self.check_update_async,
        )
        self.check_btn.pack(side="left", padx=(0, 4))

        self.import_btn = theme.FlatButton(
            sub_btns,
            text=" 匯入本機",
            image=icons.get_icon("upload", size=12, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=8,
            pady=3,
            command=self._import_existing_folder,
        )
        self.import_btn.pack(side="left", padx=(0, 4))

        self.open_dir_btn = theme.FlatButton(
            sub_btns,
            text=" 目錄",
            image=icons.get_icon("folder", size=12, color=theme.TEXT_PRIMARY),
            compound="left",
            font=(theme.FONT_FAMILY, 10),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
            padx=8,
            pady=3,
            command=self._open_install_dir,
        )
        self.open_dir_btn.pack(side="left", padx=(0, 4))

        theme.FlatButton(
            sub_btns,
            text="GitHub ",
            image=icons.get_icon("external-link", size=12, color=theme.TEXT_SECONDARY),
            compound="right",
            font=(theme.MONO_FONT_FAMILY, 10),
            fg_color=theme.BG_CARD_ALT,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_SECONDARY,
            padx=8,
            pady=3,
            command=lambda: webbrowser.open(self.tool.homepage),
        ).pack(side="left")

    def _show_progress_bar(self) -> None:
        if self.progress_bar is None:
            self.progress_bar = ctk.CTkProgressBar(self, height=6, bg_color=theme.BG_CARD)
            self.progress_bar.set(0)
        self.progress_bar.grid(row=3, column=0, columnspan=5, sticky="ew", padx=(38, 14), pady=(0, 10))

    def _hide_progress_bar(self) -> None:
        if self.progress_bar is not None:
            self.progress_bar.grid_remove()

    def _show_asset_selector(self, labels: list[str]) -> None:
        if self.asset_menu is None:
            self.asset_menu = ctk.CTkOptionMenu(
                self,
                values=labels,
                variable=self.asset_var,
                height=26,
                font=(theme.MONO_FONT_FAMILY, 10),
                dropdown_font=(theme.MONO_FONT_FAMILY, 10),
                bg_color=theme.BG_CARD,
            )
        else:
            self.asset_menu.configure(values=labels, state="normal")
        self.asset_menu.grid(row=2, column=0, columnspan=5, sticky="ew", padx=(38, 14), pady=(0, 8))

    def set_status_wraplength(self, wraplength: int) -> None:
        self.status_label.configure(wraplength=max(160, wraplength))

    def apply_theme_colors(self) -> None:
        """免重建即時更新工具列強調色系。"""
        self.select_check.set_accent_color(theme.ACCENT)
        vis = icons.get_game_visual(self.tool.game, self.tool.id)
        self.game_badge.configure(
            image=icons.get_game_icon(self.tool.game, self.tool.id, size=16),
            fg_color=vis.soft_bg,
            text_color=vis.accent,
        )
        if self.progress_bar is not None:
            self.progress_bar.configure(progress_color=theme.ACCENT)
        self.refresh_install_state()

    def _apply_release_info(self, release: ReleaseInfo, assets: list[ReleaseAsset]) -> None:
        self._release = release
        self._assets = assets
        self._asset_label_map = {a.display_label: a for a in assets}
        self.check_btn.configure(state="disabled" if self._busy else "normal", text=" 檢查版本")
        if assets:
            labels = [a.display_label for a in assets]
            self.asset_var.set(labels[0])
            tag_note = " (Pre-release)" if release.prerelease else ""
            date_note = f" · {release.published_at}" if release.published_at else ""
            self.status_label.configure(
                text=f"最新：{release.tag_name}{tag_note}{date_note} · 套件：{assets[0].name}",
                text_color=theme.TEXT_SECONDARY,
            )
            if len(labels) > 1:
                self._show_asset_selector(labels)
            elif self.asset_menu is not None:
                self.asset_menu.grid_remove()
        else:
            self.status_label.configure(
                text=f"最新：{release.tag_name}，但 Release 未附帶 .zip/.7z/.exe 檔案。",
                text_color=theme.WARNING,
            )
            if self.asset_menu is not None:
                self.asset_menu.grid_remove()
        self.refresh_install_state()

    def _on_install_or_cancel(self) -> None:
        if not self._busy:
            self._show_progress_bar()
        super()._on_install_or_cancel()

    def _on_install_success(self, version: str, task_name: str) -> None:
        super()._on_install_success(version, task_name)
        self._hide_progress_bar()

    def _on_install_finish(self, message: str, is_error: bool) -> None:
        super()._on_install_finish(message, is_error)
        self._hide_progress_bar()

    def _import_existing_folder(self) -> None:
        if not self._busy:
            self._show_progress_bar()
        super()._import_existing_folder()
        if not self._busy:
            self._hide_progress_bar()

    def _on_import_done(self, version: str, task_name: str) -> None:
        super()._on_import_done(version, task_name)
        self._hide_progress_bar()

    def _on_import_error(self, message: str) -> None:
        super()._on_import_error(message)
        self._hide_progress_bar()
