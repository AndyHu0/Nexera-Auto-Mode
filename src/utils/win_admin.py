"""Windows UAC 管理員權限偵測、提權重啟與檔案總管開啟輔助。"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

_SHELL32: Optional[Any] = None


def _get_shell32() -> Any:
    """回傳具備完整 64 位元 argtypes/restype 宣告的模組專屬 shell32 WinDLL。"""
    global _SHELL32
    if _SHELL32 is None:
        from ctypes import wintypes

        dll = ctypes.WinDLL("shell32", use_last_error=True)
        dll.IsUserAnAdmin.argtypes = []
        dll.IsUserAnAdmin.restype = wintypes.BOOL
        dll.ShellExecuteW.argtypes = [
            wintypes.HWND,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            ctypes.c_int,
        ]
        # 64 位元下 HINSTANCE 為指標大小，避免預設 c_int 溢位為負數導致 ret > 32 誤判
        dll.ShellExecuteW.restype = ctypes.c_void_p
        _SHELL32 = dll
    return _SHELL32


def is_admin() -> bool:
    """回傳目前行程是否具備 Windows 系統管理員權限。"""
    if os.name != "nt":
        return False
    try:
        return bool(_get_shell32().IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(script_path: str | Path) -> bool:
    """嘗試以系統管理員身分重新啟動目前應用程式（相容原始碼與 PyInstaller .exe）。"""
    if os.name != "nt":
        return False

    executable = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        launcher = str(executable)
        params = None
        cwd = str(executable.parent)
    else:
        script = Path(script_path).resolve()
        # 優先使用 pythonw.exe 避免跳出多餘 console 視窗
        pythonw = executable.with_name("pythonw.exe")
        launcher = str(pythonw if pythonw.exists() else executable)
        params = f'"{script}"'
        cwd = str(script.parent)

    try:
        ret = _get_shell32().ShellExecuteW(
            None,
            "runas",
            launcher,
            params,
            cwd,
            1,
        )
        return int(ret or 0) > 32
    except Exception:
        return False


def launch_elevated_detached(executable: str, arguments: str = "", working_dir: str = "") -> tuple[bool, str]:
    """透過 ShellExecuteW('runas') 單獨以系統管理員權限啟動目標工具。"""
    if os.name != "nt":
        return False, "非 Windows 環境不支援 UAC 提權啟動。"
    try:
        cwd = working_dir or str(Path(executable).parent)
        ret = _get_shell32().ShellExecuteW(
            None,
            "runas",
            executable,
            arguments or None,
            cwd or None,
            1,
        )
        code = int(ret or 0)
        if code > 32:
            return True, "已透過 UAC 獨立啟動目標程式（因跨權限限制無法擷取 stdout，建議改用外部日誌檔追蹤或以管理員重啟本整合器）。"
        if code == 5:
            return False, "存取被拒絕或使用者取消了 UAC 權限確認。"
        return False, f"UAC 啟動失敗（錯誤碼 {code}）。"
    except Exception as exc:
        return False, f"UAC 啟動發生例外：{exc}"


def open_in_explorer(target_path: str) -> bool:
    """在 Windows 檔案總管開啟指定資料夾或選取指定檔案。"""
    if not target_path:
        return False
    path = Path(target_path)
    try:
        if os.name == "nt":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
                return True
            if path.is_dir():
                os.startfile(str(path))  # type: ignore[attr-defined]
                return True
            if path.parent.is_dir():
                os.startfile(str(path.parent))  # type: ignore[attr-defined]
                return True
        return False
    except Exception:
        return False
