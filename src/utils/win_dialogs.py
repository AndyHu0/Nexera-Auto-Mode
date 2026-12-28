"""啟動階段使用的原生 Windows 訊息框（不依賴 Tk，可於建立主視窗前呼叫）。"""

from __future__ import annotations

import ctypes
import os

_MB_RETRYCANCEL = 0x00000005
_MB_ICONWARNING = 0x00000030
_MB_TOPMOST = 0x00040000
_IDRETRY = 4


def ask_retry_config_locked(file_name: str) -> bool:
    """設定檔被鎖定且自動重試失敗時詢問使用者：True 為重試，False 為取消啟動（不會覆寫原檔）。"""
    if os.name != "nt":
        return False
    text = (
        f"Nexora 無法讀取設定檔「{file_name}」，它可能正被其他程式鎖定"
        "（例如文字編輯器、雲端同步或防毒軟體）。\n\n"
        "請關閉占用該檔案的程式後按「重試」。\n"
        "按「取消」將結束本次啟動；Nexora 不會以預設值覆寫此檔案。"
    )
    try:
        result = ctypes.windll.user32.MessageBoxW(
            0,
            text,
            "設定檔被鎖定",
            _MB_RETRYCANCEL | _MB_ICONWARNING | _MB_TOPMOST,
        )
    except Exception:
        return False
    return int(result) == _IDRETRY
