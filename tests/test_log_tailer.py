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

    def test_partial_line_and_split_utf8_multibyte_char_are_buffered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            log_file = base / "app.log"
            log_file.write_bytes(b"")

            captured: list[str] = []
            tailer = LogTailer(
                base_dir=str(base),
                pattern="app.log",
                on_line=captured.append,
                poll_interval=0.1,
            )
            tailer.start()
            try:
                raw_line = "INFO 繁體中文完整日誌\n".encode("utf-8")
                # 刻意在 3-byte UTF-8 中文字元中間切開寫入
                split_at = len("INFO ".encode("utf-8")) + 1
                with open(log_file, "ab") as fp:
                    fp.write(raw_line[:split_at])
                    fp.flush()
                time.sleep(0.25)
                # 尚未收到換行，不可輸出半截亂碼
                self.assertEqual(captured, [])

                with open(log_file, "ab") as fp:
                    fp.write(raw_line[split_at:])
                    fp.flush()
                self.assertTrue(_wait_until(lambda: captured == ["INFO 繁體中文完整日誌"]))
            finally:
                tailer.stop()

    def test_rotation_drains_remaining_old_file_tail_before_switching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            old_log = base / "run_1.log"
            old_log.write_text("seed\n", encoding="utf-8")

            captured: list[str] = []
            tailer = LogTailer(
                base_dir=str(base),
                pattern="run_*.log",
                on_line=captured.append,
                poll_interval=0.5,
            )
            tailer._snapshot_existing_files()

            # 在同一次輪詢前同時追加舊檔尾行並建立新輪替檔
            with open(old_log, "a", encoding="utf-8") as fp:
                fp.write("OLD_FINAL_LINE\n")
            time.sleep(0.05)
            new_log = base / "run_2.log"
            new_log.write_text("NEW_FIRST_LINE\n", encoding="utf-8")

            tailer._read_new_lines()
            self.assertEqual(captured, ["OLD_FINAL_LINE", "NEW_FIRST_LINE"])

    def test_multi_pattern_semicolon_tracks_newest_across_dirs_without_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dir_a = base / "logs"
            dir_b = base / "data" / "apps" / "ok-ww" / "working" / "logs"
            dir_a.mkdir(parents=True)
            dir_b.mkdir(parents=True)

            log_a = dir_a / "old.log"
            log_a.write_text("seed_a\n", encoding="utf-8")

            captured: list[str] = []
            # 刻意加入空白片段與重疊 pattern（logs/*.log 與 logs/old*.log）
            tailer = LogTailer(
                base_dir=str(base),
                pattern="logs/*.log; ; data/apps/ok-ww/working/logs/*.log; logs/old*.log",
                on_line=captured.append,
                poll_interval=0.1,
            )
            tailer.start()
            try:
                with open(log_a, "a", encoding="utf-8") as fp:
                    fp.write("LINE_FROM_A\n")
                self.assertTrue(_wait_until(lambda: captured == ["LINE_FROM_A"]))

                time.sleep(0.05)
                log_b = dir_b / "ok-script.log"
                log_b.write_text("LINE_FROM_B\n", encoding="utf-8")
                self.assertTrue(_wait_until(lambda: "LINE_FROM_B" in captured))
                self.assertEqual(captured.count("LINE_FROM_A"), 1)
                self.assertEqual(captured.count("LINE_FROM_B"), 1)
            finally:
                tailer.stop()


if __name__ == "__main__":
    unittest.main()
