"""測試外部日誌檔即時追蹤器（包含忽略舊內容與偵測新建立的輪替日誌檔）。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from src.core.log_tailer import LogTailer


def _wait_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class TestLogTailer(unittest.TestCase):
    def test_tails_only_new_lines_and_switches_to_newer_log_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            log_dir = base / "logs"
            log_dir.mkdir()
            old_log = log_dir / "tool_20261128.log"
            old_log.write_text("舊日誌不應重複顯示\n", encoding="utf-8")

            captured: list[str] = []
            tailer = LogTailer(
                base_dir=str(base),
                pattern="logs/tool_*.log",
                on_line=captured.append,
                poll_interval=0.1,
            )
            tailer.start()
            try:
                # 寫入新內容到原本檔案
                with open(old_log, "a", encoding="utf-8") as fp:
                    fp.write("INFO 第一筆即時外部日誌\n")

                self.assertTrue(_wait_until(lambda: "INFO 第一筆即時外部日誌" in captured))
                self.assertNotIn("舊日誌不應重複顯示", captured)

                # 模擬工具跨日或重新啟動建立較新的日誌檔（包含 GBK 編碼測試）
                time.sleep(0.05)
                new_log = log_dir / "tool_20261129.log"
                new_log.write_bytes("WARNING 新日誌檔已切換\n".encode("gbk"))

                self.assertTrue(_wait_until(lambda: "WARNING 新日誌檔已切換" in captured))
            finally:
                tailer.stop()


if __name__ == "__main__":
    unittest.main()
