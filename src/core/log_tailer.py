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


# 繁體（Big5 / cp950）與簡體（GBK / GB18030）各自常見、且彼此不同形的字，用來判斷中文日誌的實際編碼。
# 注意：GB18030 幾乎能解碼所有 Big5 位元組，因此「能否解碼」無法區分兩者，必須以字形命中數決定。
_TRAD_MARKERS = frozenset(
    "這們說來時為與對後會過還經發開關進應請錯誤處務設檔網戲載視數據啟動執點體機單獲從將個車門題實見無萬號區頭錄問間讀寫決況內條運種態話聽雲認離專續導線紅藍讓總龍亂華義組兩價"
    "顯檢測遊戲資訊產載還沒關閉確認預設儲存紀錄聯繫鍵盤視"
)
_SIMP_MARKERS = frozenset(
    "这们说来时为与对后会过还经发开关进应请错误处务设档网戏载视数据启动执点体机单获从将个车门题实见无万号区头录问间读写决况内条运种态话听云认离专续导线红蓝让总龙乱华义组两价"
    "显检测游戏资讯产载还没关闭确认预设储存记录联系键盘标视"
)


def _count_markers(text: str, markers: frozenset[str]) -> int:
    return sum(1 for ch in text if ch in markers)


def decode_bytes(raw: bytes) -> str:
    """解碼一行日誌位元組：UTF-8 優先；中文位元組則在 Big5 與 GBK/GB18030 之間依字形命中數擇優。

    - UTF-8 嚴格解碼成功即採用（多位元組序列在 Big5/GBK 中極少能完整通過）。
    - 其餘情況同時嘗試 cp950（Big5）與 gb18030（GBK 超集）：
      Big5 文字的繁體特徵字多於簡體特徵字時採用 cp950，否則採用 gb18030（沿用舊版 GBK 行為）。
    - 任何候選都無法嚴格解碼時，以 UTF-8 替換字元保底，不拋出例外。
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    candidates: dict[str, str] = {}
    for enc in ("cp950", "gb18030"):
        try:
            candidates[enc] = raw.decode(enc)
        except UnicodeDecodeError:
            continue

    if not candidates:
        return raw.decode("utf-8", errors="replace")
    if len(candidates) == 1:
        return next(iter(candidates.values()))

    trad_hits = _count_markers(candidates["cp950"], _TRAD_MARKERS)
    simp_hits = _count_markers(candidates["gb18030"], _SIMP_MARKERS)
    if trad_hits > simp_hits:
        return candidates["cp950"]
    return candidates["gb18030"]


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


_READ_CHUNK_BYTES = 256 * 1024
_MAX_BYTES_PER_POLL = 1024 * 1024
_MAX_PENDING_LINE_BYTES = 64 * 1024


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
        self._pending_bytes: bytes = b""
        self._initial_files: dict[str, int] = {}
        self._file_offsets: dict[str, int] = {}

    def _iter_glob_patterns(self) -> list[str]:
        patterns: list[str] = []
        for raw_part in re.split(r"[;\r\n]+", self.pattern):
            part = raw_part.strip()
            if not part:
                continue
            pat = Path(part)
            if pat.is_absolute():
                patterns.append(str(pat))
            elif self.base_dir:
                patterns.append(str(Path(self.base_dir) / part))
            else:
                patterns.append(part)
        return patterns

    def _resolve_glob_pattern(self) -> str:
        patterns = self._iter_glob_patterns()
        return patterns[0] if patterns else ""

    def _find_latest_file(self) -> Optional[Path]:
        seen: set[str] = set()
        files: list[tuple[float, Path]] = []
        for full_pattern in self._iter_glob_patterns():
            for match in glob.glob(full_pattern, recursive=True):
                p = Path(match)
                if not p.is_file():
                    continue
                try:
                    key = str(p.resolve())
                    if key in seen:
                        continue
                    seen.add(key)
                    files.append((p.stat().st_mtime, p))
                except OSError:
                    continue
        if not files:
            return None
        files.sort(key=lambda item: (item[0], str(item[1])))
        return files[-1][1]

    def _snapshot_existing_files(self) -> None:
        for full_pattern in self._iter_glob_patterns():
            for match in glob.glob(full_pattern, recursive=True):
                p = Path(match)
                if not p.is_file():
                    continue
                try:
                    resolved_key = str(p.resolve())
                    if resolved_key not in self._initial_files:
                        self._initial_files[resolved_key] = p.stat().st_size
                except OSError:
                    continue
        latest = self._find_latest_file()
        if latest is not None:
            self._current_file = latest
            self._offset = self._initial_files.get(str(latest.resolve()), 0)

    def start(self) -> None:
        if not self._iter_glob_patterns():
            return
        self._pending_bytes = b""
        self._file_offsets = {}
        self._snapshot_existing_files()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="LogTailer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _emit_decoded_lines(self, data: bytes) -> None:
        if not data:
            return
        text = decode_bytes(data)
        for line in text.splitlines():
            cleaned = line.rstrip("\r\n")
            if cleaned:
                self.on_line(cleaned)

    def _consume_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        buf = self._pending_bytes + chunk
        last_nl = buf.rfind(b"\n")
        if last_nl == -1:
            if len(buf) >= _MAX_PENDING_LINE_BYTES:
                self._pending_bytes = b""
                self._emit_decoded_lines(buf)
            else:
                self._pending_bytes = buf
            return
        complete = buf[: last_nl + 1]
        self._pending_bytes = buf[last_nl + 1 :]
        self._emit_decoded_lines(complete)

    def _flush_pending(self) -> None:
        if self._pending_bytes:
            pending = self._pending_bytes
            self._pending_bytes = b""
            self._emit_decoded_lines(pending)

    def _drain_file(self, path: Path, drain_all: bool = False) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            return

        if size < self._offset:
            # 檔案被清空或重新覆寫
            self._flush_pending()
            self._offset = 0
        if size == self._offset:
            return

        read_budget = (size - self._offset) if drain_all else _MAX_BYTES_PER_POLL
        bytes_read = 0
        try:
            with open(path, "rb") as fp:
                fp.seek(self._offset)
                while bytes_read < read_budget:
                    to_read = min(_READ_CHUNK_BYTES, read_budget - bytes_read)
                    chunk = fp.read(to_read)
                    if not chunk:
                        break
                    self._offset = fp.tell()
                    bytes_read += len(chunk)
                    self._consume_chunk(chunk)
        except OSError:
            return

    def _read_new_lines(self) -> None:
        latest = self._find_latest_file()
        if latest is None:
            return

        if self._current_file is None or latest.resolve() != self._current_file.resolve():
            # 切換至新輪替日誌檔前，先補讀舊檔尾端與尚未換行的殘餘內容
            if self._current_file is not None:
                self._drain_file(self._current_file, drain_all=True)
                self._flush_pending()
                self._file_offsets[str(self._current_file.resolve())] = self._offset
            resolved_key = str(latest.resolve())
            self._current_file = latest
            # 讀過的檔案從上次位置續讀（多路徑日誌會來回切換）；
            # 否則新建立的日誌檔從頭讀取，既有檔案從基準偏移讀
            self._offset = self._file_offsets.get(resolved_key, self._initial_files.get(resolved_key, 0))

        self._drain_file(self._current_file, drain_all=False)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self._read_new_lines()
            self._stop_event.wait(self.poll_interval)
        # 結束前再補讀一次尾端尚未刷出的日誌，並輸出殘餘半行
        self._read_new_lines()
        if self._current_file is not None:
            self._drain_file(self._current_file, drain_all=True)
        self._flush_pending()
