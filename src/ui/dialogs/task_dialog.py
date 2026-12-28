"""新增／編輯遊戲自動化任務對話框（支援常見二遊工具範本一鍵套用）。"""

from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional
import customtkinter as ctk

from src.models import TOOL_TYPES, TaskConfig, now_str
from src.presets import TOOL_PRESETS
from src.ui import theme


_TOOL_LABEL_TO_KEY = {label: key for key, label in TOOL_TYPES}
_TOOL_KEY_TO_LABEL = {key: label for key, label in TOOL_TYPES}


class TaskDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        on_save: Callable[[TaskConfig], None],
        existing_task: Optional[TaskConfig] = None,
        existing_games: Optional[list[str]] = None,
    ) -> None:
        super().__init__(parent)
        self.on_save = on_save
        self.existing_task = existing_task
        self.existing_games = existing_games or []

        self.title("編輯自動化工具" if existing_task else "新增遊戲自動化工具")
        theme.setup_dialog_window(self, parent, default_w=640, default_h=680, min_w=560, min_h=500)
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=theme.BG_MAIN)
        self._applied_preset: bool = False
        self._initial_resolved_args: str = ""

        self._build_ui()
        if existing_task:
            self._populate(existing_task)
        self._update_python_field_state()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(30, self._center_on_parent)

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        parent = self.master
        if parent is not None:
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            w = self.winfo_width()
            h = self.winfo_height()
            x = max(20, px + (pw - w) // 2)
            y = max(20, py + (ph - h) // 2)
            self.geometry(f"+{x}+{y}")

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # 頂部快速套用範本區（僅新增或隨時可切換）
        preset_frame = ctk.CTkFrame(self, fg_color=theme.BG_CARD, corner_radius=10, border_width=1, border_color=theme.BORDER_CARD)
        preset_frame.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        preset_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            preset_frame,
            text="套用二遊範本",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=(14, 10), pady=12, sticky="w")

        preset_labels = [p.label for p in TOOL_PRESETS]
        self.preset_var = ctk.StringVar(value=preset_labels[0])
        self.preset_menu = ctk.CTkOptionMenu(
            preset_frame,
            values=preset_labels,
            variable=self.preset_var,
            command=self._apply_preset,
            font=(theme.FONT_FAMILY, 12),
            dropdown_font=(theme.FONT_FAMILY, 12),
        )
        self.preset_menu.grid(row=0, column=1, padx=(0, 14), pady=12, sticky="ew")

        # 表單捲動區
        form = ctk.CTkScrollableFrame(self, fg_color=theme.BG_CARD, corner_radius=10, border_width=1, border_color=theme.BORDER_CARD)
        form.grid(row=1, column=0, sticky="nsew", padx=18, pady=8)
        form.grid_columnconfigure(1, weight=1)

        row = 0
        # 任務名稱
        self._add_label(form, row, "任務名稱 *")
        self.name_entry = ctk.CTkEntry(form, placeholder_text="例如：BetterGI 每日一條龍", font=(theme.FONT_FAMILY, 13))
        self.name_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 所屬遊戲
        self._add_label(form, row, "所屬遊戲分類 *")
        game_choices = sorted(
            set(
                self.existing_games
                + [
                    "原神",
                    "崩壞：星穹鐵道",
                    "明日方舟",
                    "明日方舟：終末地",
                    "絕區零",
                    "鳴潮",
                    "異環 NTE",
                    "蔚藍檔案",
                    "碧藍航線",
                    "其他遊戲",
                ]
            )
        )
        self.game_combo = ctk.CTkComboBox(
            form,
            values=game_choices,
            font=(theme.FONT_FAMILY, 13),
            dropdown_font=(theme.FONT_FAMILY, 12),
        )
        self.game_combo.set("其他遊戲")
        self.game_combo.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 腳本類型
        self._add_label(form, row, "執行類型")
        self.type_var = ctk.StringVar(value=_TOOL_KEY_TO_LABEL["exe"])
        self.type_menu = ctk.CTkOptionMenu(
            form,
            values=[label for _, label in TOOL_TYPES],
            variable=self.type_var,
            command=lambda _: self._update_python_field_state(),
            font=(theme.FONT_FAMILY, 13),
            dropdown_font=(theme.FONT_FAMILY, 12),
        )
        self.type_menu.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 目標檔案路徑
        self._add_label(form, row, "執行檔 / 腳本 *")
        self.exe_entry = ctk.CTkEntry(form, placeholder_text="選擇 .exe / .py / .bat / .ps1 路徑", font=(theme.FONT_FAMILY, 12))
        self.exe_entry.grid(row=row, column=1, sticky="ew", padx=(8, 6), pady=8)
        ctk.CTkButton(
            form,
            text="瀏覽...",
            width=76,
            command=self._browse_executable,
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=row, column=2, padx=(0, 14), pady=8)
        row += 1

        # 啟動參數
        self._add_label(form, row, "啟動參數（選填）")
        self.args_entry = ctk.CTkEntry(form, placeholder_text="例如：--startOneDragon 或 main", font=(theme.MONO_FONT_FAMILY, 12))
        self.args_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 工作目錄
        self._add_label(form, row, "工作目錄（選填）")
        self.cwd_entry = ctk.CTkEntry(form, placeholder_text="留空則自動使用執行檔所在資料夾", font=(theme.FONT_FAMILY, 12))
        self.cwd_entry.grid(row=row, column=1, sticky="ew", padx=(8, 6), pady=8)
        ctk.CTkButton(
            form,
            text="選擇...",
            width=76,
            command=self._browse_cwd,
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
        ).grid(row=row, column=2, padx=(0, 14), pady=8)
        row += 1

        # Python 直譯器
        self.py_label = self._add_label(form, row, "Python 直譯器")
        self.py_entry = ctk.CTkEntry(form, placeholder_text="僅 .py 適用；留空使用系統/目前 Python", font=(theme.FONT_FAMILY, 12))
        self.py_entry.grid(row=row, column=1, sticky="ew", padx=(8, 6), pady=8)
        self.py_btn = ctk.CTkButton(
            form,
            text="瀏覽...",
            width=76,
            command=self._browse_python,
            font=(theme.FONT_FAMILY, 12),
            fg_color=theme.NEUTRAL_BTN,
            hover_color=theme.NEUTRAL_BTN_HOVER,
            text_color=theme.TEXT_PRIMARY,
        )
        self.py_btn.grid(row=row, column=2, padx=(0, 14), pady=8)
        row += 1

        # 日誌檔路徑
        self._add_label(form, row, "日誌檔路徑")
        self.log_pattern_entry = ctk.CTkEntry(
            form,
            placeholder_text="選填，例如 logs/*.log 或 debug/gui.log",
            font=(theme.MONO_FONT_FAMILY, 12),
        )
        self.log_pattern_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 超時上限
        self._add_label(form, row, "超時上限 (分鐘)")
        self.timeout_entry = ctk.CTkEntry(
            form,
            placeholder_text="預設 40 分鐘（填 0 表示不限時）",
            font=(theme.MONO_FONT_FAMILY, 12),
        )
        self.timeout_entry.insert(0, "40")
        self.timeout_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 日誌靜默防卡死超時
        self._add_label(form, row, "靜默超時 (分鐘)")
        self.stall_timeout_entry = ctk.CTkEntry(
            form,
            placeholder_text="預設 0（填 0 停用；建議 10 分鐘防卡死）",
            font=(theme.MONO_FONT_FAMILY, 12),
        )
        self.stall_timeout_entry.insert(0, "0")
        self.stall_timeout_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 結束後關閉程式
        self._add_label(form, row, "結束後關閉程式")
        self.post_kill_entry = ctk.CTkEntry(
            form,
            placeholder_text="選填，逗號分隔（如 YuanShen.exe, StarRail.exe）",
            font=(theme.MONO_FONT_FAMILY, 12),
        )
        self.post_kill_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=8)
        row += 1

        # 管理員權限選項
        self.admin_var = ctk.BooleanVar(value=False)
        self.admin_check = ctk.CTkCheckBox(
            form,
            text="此工具需要系統管理員權限（建議原神 / 星鐵 / 絕區零 / 鳴潮等 PC 工具勾選）",
            variable=self.admin_var,
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
        )
        self.admin_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(10, 6))
        row += 1

        # 備註
        self._add_label(form, row, "備註說明")
        self.notes_box = ctk.CTkTextbox(form, height=72, font=(theme.FONT_FAMILY, 12))
        self.notes_box.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(8, 14), pady=(8, 14))

        # 底部操作按鈕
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
            text="儲存任務",
            width=120,
            command=self._submit,
            font=(theme.FONT_FAMILY, 13, "bold"),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=0, column=2)

    def _add_label(self, parent: ctk.CTkBaseClass, row: int, text: str) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(
            parent,
            text=text,
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        lbl.grid(row=row, column=0, sticky="w", padx=(14, 4), pady=8)
        return lbl

    def _populate(self, task: TaskConfig) -> None:
        self.name_entry.insert(0, task.name)
        self.game_combo.set(task.game)
        self.type_var.set(_TOOL_KEY_TO_LABEL.get(task.tool_type, _TOOL_KEY_TO_LABEL["exe"]))
        self.exe_entry.insert(0, task.executable_path)
        self._initial_resolved_args = task.resolved_arguments()
        self.args_entry.insert(0, self._initial_resolved_args)
        self.cwd_entry.insert(0, task.working_dir)
        self.py_entry.insert(0, task.python_interpreter)
        self.log_pattern_entry.insert(0, task.log_watch_pattern)
        self.timeout_entry.delete(0, "end")
        self.timeout_entry.insert(0, str(task.timeout_minutes))
        self.stall_timeout_entry.delete(0, "end")
        self.stall_timeout_entry.insert(0, str(task.stall_timeout_minutes))
        self.post_kill_entry.insert(0, task.post_kill_processes)
        self.admin_var.set(task.run_as_admin)
        if task.notes:
            self.notes_box.insert("1.0", task.notes)

    def _apply_preset(self, label: str) -> None:
        preset = next((p for p in TOOL_PRESETS if p.label == label), None)
        if preset is None:
            return
        self._applied_preset = True
        self.name_entry.delete(0, "end")
        if preset.name:
            self.name_entry.insert(0, preset.name)
        self.game_combo.set(preset.game)
        self.type_var.set(_TOOL_KEY_TO_LABEL.get(preset.tool_type, _TOOL_KEY_TO_LABEL["exe"]))
        self.args_entry.delete(0, "end")
        if preset.arguments:
            self.args_entry.insert(0, preset.arguments)
        self.log_pattern_entry.delete(0, "end")
        if preset.log_watch_pattern:
            self.log_pattern_entry.insert(0, preset.log_watch_pattern)
        self.stall_timeout_entry.delete(0, "end")
        self.stall_timeout_entry.insert(0, str(preset.stall_timeout_minutes))
        self.post_kill_entry.delete(0, "end")
        if preset.post_kill_processes:
            self.post_kill_entry.insert(0, preset.post_kill_processes)
        self.admin_var.set(preset.run_as_admin)
        self.notes_box.delete("1.0", "end")
        if preset.notes:
            self.notes_box.insert("1.0", preset.notes)
        self._update_python_field_state()

    def _update_python_field_state(self) -> None:
        is_py = _TOOL_LABEL_TO_KEY.get(self.type_var.get(), "exe") == "python"
        state = "normal" if is_py else "disabled"
        self.py_entry.configure(state=state)
        self.py_btn.configure(state=state)

    def _browse_executable(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="選擇遊戲自動化工具或腳本",
            filetypes=[
                ("支援的工具與腳本", "*.exe *.py *.bat *.cmd *.ps1"),
                ("執行檔 (*.exe)", "*.exe"),
                ("Python 腳本 (*.py)", "*.py"),
                ("批次檔 (*.bat;*.cmd)", "*.bat *.cmd"),
                ("PowerShell (*.ps1)", "*.ps1"),
                ("所有檔案", "*.*"),
            ],
        )
        if not path:
            return
        self.exe_entry.delete(0, "end")
        self.exe_entry.insert(0, path)

        p = Path(path)
        ext = p.suffix.lower()
        if ext == ".py":
            self.type_var.set(_TOOL_KEY_TO_LABEL["python"])
        elif ext in {".bat", ".cmd"}:
            self.type_var.set(_TOOL_KEY_TO_LABEL["bat"])
        elif ext == ".ps1":
            self.type_var.set(_TOOL_KEY_TO_LABEL["powershell"])
        else:
            self.type_var.set(_TOOL_KEY_TO_LABEL["exe"])
        self._update_python_field_state()

        if not self.name_entry.get().strip():
            self.name_entry.insert(0, p.stem)
        if not self.cwd_entry.get().strip():
            self.cwd_entry.insert(0, str(p.parent))

    def _browse_cwd(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="選擇工作目錄")
        if folder:
            self.cwd_entry.delete(0, "end")
            self.cwd_entry.insert(0, folder)

    def _browse_python(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="選擇 python.exe 直譯器",
            filetypes=[("Python 執行檔", "python*.exe"), ("執行檔", "*.exe"), ("所有檔案", "*.*")],
        )
        if path:
            self.py_entry.delete(0, "end")
            self.py_entry.insert(0, path)

    def _submit(self) -> None:
        name = self.name_entry.get().strip()
        game = self.game_combo.get().strip() or "其他遊戲"
        exe_path = self.exe_entry.get().strip()

        if not name:
            messagebox.showwarning("欄位未完成", "請輸入任務名稱。", parent=self)
            return
        if not exe_path:
            messagebox.showwarning("欄位未完成", "請選擇執行檔或腳本路徑。", parent=self)
            return

        try:
            timeout_min = int(self.timeout_entry.get().strip() or "40")
            if not (0 <= timeout_min <= 720):
                raise ValueError
        except ValueError:
            messagebox.showwarning("格式錯誤", "Watchdog 超時上限請輸入 0～720 的整數分鐘數。", parent=self)
            return

        try:
            stall_min = int(self.stall_timeout_entry.get().strip() or "0")
            if not (0 <= stall_min <= 180):
                raise ValueError
        except ValueError:
            messagebox.showwarning("格式錯誤", "日誌靜默超時請輸入 0～180 的整數分鐘數。", parent=self)
            return

        tool_type = _TOOL_LABEL_TO_KEY.get(self.type_var.get(), "exe")
        edited_args = self.args_entry.get().strip()
        existing = self.existing_task
        preserve_catalog = existing is not None and not self._applied_preset
        catalog_id = existing.catalog_id if preserve_catalog else None
        launch_modes = [dict(m) for m in existing.launch_modes] if preserve_catalog else []
        selected_mode = existing.selected_mode if preserve_catalog else ""

        if launch_modes and edited_args != self._initial_resolved_args:
            matched = False
            for mode in launch_modes:
                if mode.get("label") == selected_mode:
                    mode["arguments"] = edited_args
                    matched = True
                    break
            if not matched:
                launch_modes[0]["arguments"] = edited_args

        task = TaskConfig(
            id=existing.id if existing else TaskConfig().id,
            name=name,
            game=game,
            tool_type=tool_type,
            executable_path=exe_path,
            arguments=edited_args,
            working_dir=self.cwd_entry.get().strip(),
            python_interpreter=self.py_entry.get().strip() if tool_type == "python" else "",
            run_as_admin=bool(self.admin_var.get()),
            log_watch_pattern=self.log_pattern_entry.get().strip(),
            timeout_minutes=timeout_min,
            stall_timeout_minutes=stall_min,
            post_kill_processes=self.post_kill_entry.get().strip(),
            notes=self.notes_box.get("1.0", "end").strip(),
            catalog_id=catalog_id,
            launch_modes=launch_modes,
            selected_mode=selected_mode,
            last_run_at=existing.last_run_at if existing else None,
            last_exit_code=existing.last_exit_code if existing else None,
            created_at=existing.created_at if existing else now_str(),
        )
        self.on_save(task)
        self.destroy()
