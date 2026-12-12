"""編碼解析、日誌層級判斷與外部日誌檔即時追蹤器（Tail）。"""

from __future__ import annotations

import glob
import re
import threading
from pathlib import Path
from typing import Callable, Optional

from src.models import LogLevel


_ERROR_RE = re.compile(
    r"(\b(ERROR|CRITICAL|FATAL|EXCEPTION|TRACEBACK)\b|錯誤|失敗|異常|崩潰|Traceback \(most recent call last\))",
    re.IGNORECASE,
)
_WARN_RE = re.compile(
    r"(\b(WARN|WARNING)\b|警告|超時|逾時|重試)",
    re.IGNORECASE,
)
_SUCCESS_RE = re.compile(
    r"(\b(SUCCESS|SUCCEEDED|COMPLETED|FINISHED)\b|已完成|執行完成|任務完成|成功完成)",
    re.IGNORECASE,
)


def decode_bytes(raw: bytes) -> str:
    """以常見 Windows/中文工具編碼順序解碼位元組。"""
    for enc in ("utf-8", "gb18030", "cp950"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def classify_log_level(line: str, default: LogLevel = LogLevel.INFO) -> LogLevel:
    """依文字內容判斷日誌層級以便介面高亮顯示。"""
    if not line:
        return default
    if _ERROR_RE.search(line):
        return LogLevel.ERROR
    if _WARN_RE.search(line):
        return LogLevel.WARNING
    if _SUCCESS_RE.search(line):
        return LogLevel.SUCCESS
    return default


class LogTailer:
    """追蹤外部 GUI 工具寫入磁碟的最新日誌檔，並逐行回呼。"""

    def __init__(
        self,
        base_dir: str,
        pattern: str,
        on_line: Callable[[str], None],
        poll_interval: float = 0.4,
    ) -> None:
        self.base_dir = base_dir
        self.pattern = pattern.strip()
        self.on_line = on_line
        self.poll_interval = max(0.1, poll_interval)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._current_file: Optional[Path] = None
        self._offset: int = 0
        self._initial_files: dict[str, int] = {}

    def _resolve_glob_pattern(self) -> str:
        pat = Path(self.pattern)
        if pat.is_absolute():
            return str(pat)
        if self.base_dir:
            return str(Path(self.base_dir) / self.pattern)
        return self.pattern

    def _find_latest_file(self) -> Optional[Path]:
        full_pattern = self._resolve_glob_pattern()
        matches = glob.glob(full_pattern, recursive=True)
        files: list[tuple[float, Path]] = []
        for match in matches:
            p = Path(match)
            if p.is_file():
                try:
                    files.append((p.stat().st_mtime, p))
                except OSError:
                    continue
        if not files:
            return None
        files.sort(key=lambda item: (item[0], str(item[1])))
        return files[-1][1]

    def _snapshot_existing_files(self) -> None:
        full_pattern = self._resolve_glob_pattern()
        for match in glob.glob(full_pattern, recursive=True):
            p = Path(match)
            if p.is_file():
                try:
                    self._initial_files[str(p.resolve())] = p.stat().st_size
                except OSError:
                    continue
        latest = self._find_latest_file()
        if latest is not None:
            self._current_file = latest
            self._offset = self._initial_files.get(str(latest.resolve()), 0)

    def start(self) -> None:
        if not self.pattern:
            return
        self._snapshot_existing_files()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="LogTailer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _read_new_lines(self) -> None:
        latest = self._find_latest_file()
        if latest is None:
            return

        if self._current_file is None or latest.resolve() != self._current_file.resolve():
            resolved_key = str(latest.resolve())
            self._current_file = latest
            # 若是啟動後新建立的日誌檔，從頭讀取；若是既有檔案，從基準偏移繼續讀
            self._offset = self._initial_files.get(resolved_key, 0)

        try:
            size = self._current_file.stat().st_size
            if size < self._offset:
                # 檔案被清空或重新覆寫
                self._offset = 0
            if size == self._offset:
                return
            with open(self._current_file, "rb") as fp:
                fp.seek(self._offset)
                chunk = fp.read()
                self._offset = fp.tell()
        except OSError:
            return

        if not chunk:
            return

        text = decode_bytes(chunk)
        for line in text.splitlines():
            cleaned = line.rstrip("\r\n")
            if cleaned:
                self.on_line(cleaned)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self._read_new_lines()
            self._stop_event.wait(self.poll_interval)
        # 結束前再補讀一次尾端尚未刷出的日誌
        self._read_new_lines()
