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
        dll.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
        dll.ShellExecuteExW.restype = ctypes.c_int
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


_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_SHOWNORMAL = 1
_ERROR_CANCELLED = 1223
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102

_KERNEL32: Optional[Any] = None


class _SHELLEXECUTEINFOW(ctypes.Structure):
    """SHELLEXECUTEINFOW（與 Win32 定義欄位順序一致，用於取得提權行程的控制代碼）。"""

    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("fMask", ctypes.c_ulong),
        ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong),
        ("hIconOrMonitor", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    ]


def _get_kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        from ctypes import wintypes

        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        dll.WaitForSingleObject.restype = wintypes.DWORD
        dll.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        dll.GetExitCodeProcess.restype = wintypes.BOOL
        dll.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        dll.TerminateProcess.restype = wintypes.BOOL
        dll.GetProcessId.argtypes = [wintypes.HANDLE]
        dll.GetProcessId.restype = wintypes.DWORD
        dll.CloseHandle.argtypes = [wintypes.HANDLE]
        dll.CloseHandle.restype = wintypes.BOOL
        _KERNEL32 = dll
    return _KERNEL32


class ElevatedProcess:
    """以 UAC 提權啟動的行程控制代碼包裝：可等待真正結束、取得結束碼、請求中止。

    ShellExecuteW 只代表「已送出啟動」，無法得知提權後的行程何時結束；
    改用 ShellExecuteExW + SEE_MASK_NOCLOSEPROCESS 取得行程控制代碼，才能正確追蹤結束狀態。
    """

    def __init__(self, handle: int) -> None:
        self._handle = handle
        self._closed = False

    @property
    def pid(self) -> int:
        return int(_get_kernel32().GetProcessId(self._handle))

    def wait(self, timeout_ms: int) -> bool:
        """等待行程結束；回傳 True 表示已結束，False 表示逾時仍在執行。"""
        result = _get_kernel32().WaitForSingleObject(self._handle, int(timeout_ms))
        if result == _WAIT_OBJECT_0:
            return True
        if result == _WAIT_TIMEOUT:
            return False
        raise OSError(f"WaitForSingleObject 失敗（回傳值 {result:#x}）")

    def exit_code(self) -> Optional[int]:
        from ctypes import wintypes

        code = wintypes.DWORD()
        if not _get_kernel32().GetExitCodeProcess(self._handle, ctypes.byref(code)):
            return None
        return int(code.value)

    def terminate(self, exit_code: int = 1) -> bool:
        """請求中止行程；若權限不足（提權後的行程可能拒絕）則回傳 False。"""
        return bool(_get_kernel32().TerminateProcess(self._handle, int(exit_code)))

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            _get_kernel32().CloseHandle(self._handle)


def launch_elevated_process(
    executable: str, arguments: str = "", working_dir: str = ""
) -> tuple[Optional[ElevatedProcess], str]:
    """透過 ShellExecuteExW('runas') 以系統管理員權限啟動目標程式，並回傳可追蹤結束狀態的行程物件。

    回傳 (None, 原因) 表示未能啟動（使用者取消 UAC、權限不足或無行程可追蹤）。
    """
    if os.name != "nt":
        return None, "非 Windows 環境不支援 UAC 提權啟動。"
    try:
        cwd = working_dir or str(Path(executable).parent)
        info = _SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
        info.fMask = _SEE_MASK_NOCLOSEPROCESS
        info.lpVerb = "runas"
        info.lpFile = executable
        info.lpParameters = arguments or None
        info.lpDirectory = cwd or None
        info.nShow = _SW_SHOWNORMAL

        ok = _get_shell32().ShellExecuteExW(ctypes.byref(info))
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_CANCELLED:
                return None, "存取被拒絕或使用者取消了 UAC 權限確認。"
            return None, f"UAC 啟動失敗（Win32 錯誤碼 {err}）。"
        if not info.hProcess:
            return None, "UAC 已核准，但系統未回傳行程控制代碼，無法追蹤其結束狀態。"
        proc = ElevatedProcess(int(info.hProcess))
        return proc, "已透過 UAC 以系統管理員權限啟動目標程式（因跨權限限制無法擷取 stdout，結束後才會回報結果）。"
    except Exception as exc:
        return None, f"UAC 啟動發生例外：{exc}"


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
