"""二遊自動化腳本整合啟動器 — 程式入口。"""

from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import sys
import traceback


def _enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Nexora.GachaAutomation.1")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _ensure_stdio_for_pythonw() -> None:
    """在 pythonw.exe 無 console 模式下避免第三方套件寫入 stdout/stderr 時報錯。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _show_fatal_error(project_root: Path, err_text: str) -> None:
    try:
        log_dir = project_root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        err_file = log_dir / "startup_error.log"
        err_file.write_text(err_text, encoding="utf-8")
        hint = f"\n\n詳細錯誤已儲存至：\n{err_file}"
    except Exception:
        hint = ""

    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                f"啟動 Nexora 時發生錯誤：\n\n{err_text[:800]}{hint}",
                "啟動失敗",
                0x10,
            )
        except Exception:
            pass


def _show_already_running_notice() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            0,
            "Nexora 已在執行中（找不到可切換的視窗，請檢查工作列或系統匣）。",
            "Nexora",
            0x40,
        )
    except Exception:
        pass


def get_app_root() -> Path:
    """回傳應用程式根目錄（PyInstaller 打包後指向 .exe 所在目錄，確保設定可持久化）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _enforce_admin_privileges(project_root: Path) -> bool:
    """強制要求以 Windows 系統管理員權限執行；非管理員時嘗試提權重啟，失敗或取消則拒絕啟動。"""
    if os.name != "nt":
        return True
    from src.utils.win_admin import is_admin, relaunch_as_admin

    if is_admin():
        return True

    # 若以原始碼方式非管理員啟動，嘗試自動觸發 UAC 提權重啟
    if not getattr(sys, "frozen", False):
        if relaunch_as_admin(Path(__file__).resolve()):
            return False

    try:
        ctypes.windll.user32.MessageBoxW(
            0,
            "Nexora 僅能以「系統管理員」權限開啟。\n\n請同意 UAC 權限確認，或對程式按右鍵選擇「以系統管理員身分執行」。",
            "需要系統管理員權限",
            0x30,
        )
    except Exception:
        pass
    return False


def main() -> None:
    project_root = get_app_root()
    if not getattr(sys, "frozen", False) and str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    _ensure_stdio_for_pythonw()
    _enable_windows_dpi_awareness()

    if not _enforce_admin_privileges(project_root):
        sys.exit(1)

    # 單一實例檢查須在寫日誌之前：第二個行程不應去碰同一份輪替日誌檔
    from src.utils.single_instance import SingleInstance

    instance = SingleInstance(project_root, pid_file=project_root / "config" / ".instance.pid")
    if not instance.acquire():
        if not instance.focus_existing():
            _show_already_running_notice()
        sys.exit(0)

    from src.utils.logging_setup import install_exception_hooks, setup_logging

    setup_logging(project_root / "logs")
    install_exception_hooks()

    try:
        from src.storage import ConfigLockedError
        from src.ui.app import APP_VERSION, App

        logging.getLogger("src.main").info(
            "Nexora %s 啟動（Python %s，%s，根目錄 %s）",
            APP_VERSION,
            sys.version.split()[0],
            "打包版" if getattr(sys, "frozen", False) else "原始碼",
            project_root,
        )
        app = App(project_root=project_root, single_instance=instance)
        app.mainloop()
    except ConfigLockedError as exc:
        # 設定檔持續被鎖定：已在使用者同意下中止，原檔未被修改，不顯示程式錯誤堆疊
        logging.getLogger("src.main").error("設定檔被鎖定，取消本次啟動：%s", exc)
        _show_fatal_error(project_root, f"設定檔 {exc.file_name} 持續被其他程式鎖定，本次啟動已取消（原檔未被修改）。\n請關閉占用該檔案的程式後重新啟動。")
        sys.exit(1)
    except Exception:
        logging.getLogger("src.main").exception("啟動或執行期間發生致命錯誤")
        _show_fatal_error(project_root, traceback.format_exc())
        raise


if __name__ == "__main__":
    main()

