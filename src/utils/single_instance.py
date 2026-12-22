"""單一實例鎖：避免同一個資料夾同時開兩個 Nexora（排程會重複觸發、設定檔會互相覆蓋）。

以「資料夾路徑雜湊」命名 Windows 具名 Mutex，因此不同資料夾的 Nexora（例如不同版本各自一份）仍可並存。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Optional

_ERROR_ALREADY_EXISTS = 183
_SW_RESTORE = 9

_KERNEL32: Optional[Any] = None
_USER32: Optional[Any] = None


def _get_kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        import ctypes
        from ctypes import wintypes

        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        dll.CreateMutexW.restype = wintypes.HANDLE
        dll.CloseHandle.argtypes = [wintypes.HANDLE]
        dll.CloseHandle.restype = wintypes.BOOL
        _KERNEL32 = dll
    return _KERNEL32


def _get_user32() -> Any:
    global _USER32
    if _USER32 is None:
        import ctypes
        from ctypes import wintypes

        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
        dll.EnumWindows.restype = wintypes.BOOL
        dll.IsWindowVisible.argtypes = [wintypes.HWND]
        dll.IsWindowVisible.restype = wintypes.BOOL
        dll.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        dll.GetWindowTextLengthW.restype = ctypes.c_int
        dll.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        dll.GetWindowTextW.restype = ctypes.c_int
        dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        dll.GetWindowThreadProcessId.restype = wintypes.DWORD
        dll.IsIconic.argtypes = [wintypes.HWND]
        dll.IsIconic.restype = wintypes.BOOL
        dll.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        dll.ShowWindow.restype = wintypes.BOOL
        dll.SetForegroundWindow.argtypes = [wintypes.HWND]
        dll.SetForegroundWindow.restype = wintypes.BOOL
        _USER32 = dll
    return _USER32


def mutex_name_for(app_root: Path) -> str:
    key = os.path.normcase(str(Path(app_root).resolve()))
    return "Local\\Nexora_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


class SingleInstance:
    def __init__(self, app_root: Path, pid_file: Optional[Path] = None) -> None:
        self.app_root = Path(app_root)
        self.name = mutex_name_for(self.app_root)
        self.pid_file = pid_file
        self._handle: Optional[int] = None

    def acquire(self) -> bool:
        """取得鎖；已有其他實例持有時回傳 False。非 Windows 一律視為取得。"""
        if os.name != "nt":
            return True
        import ctypes

        kernel32 = _get_kernel32()
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            return True  # 建立失敗時寧可放行，不能讓鎖本身擋住使用者
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._handle = int(handle)
        self._write_pid()
        return True

    def release(self) -> None:
        if self._handle is None or os.name != "nt":
            return
        kernel32 = _get_kernel32()
        kernel32.CloseHandle(self._handle)
        self._handle = None
        if self.pid_file is not None:
            try:
                if self._read_pid() == os.getpid():
                    self.pid_file.unlink(missing_ok=True)
            except OSError:
                pass

    def _write_pid(self) -> None:
        if self.pid_file is None:
            return
        try:
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(str(os.getpid()), encoding="utf-8")
        except OSError:
            pass

    def _read_pid(self) -> Optional[int]:
        if self.pid_file is None:
            return None
        try:
            return int(self.pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def focus_existing(self) -> bool:
        """把已在執行的 Nexora 視窗帶到前景（最小化時還原）。找不到視窗時回傳 False。"""
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes

        user32 = _get_user32()
        owner_pid = self._read_pid()
        found: list[int] = []

        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _on_window(hwnd, _lparam):  # type: ignore[no-untyped-def]
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if not buf.value.startswith("Nexora "):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if owner_pid is None or pid.value == owner_pid:
                found.append(int(hwnd))
            return True

        callback = enum_proc_t(_on_window)
        user32.EnumWindows(callback, 0)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
