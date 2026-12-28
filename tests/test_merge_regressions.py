"""PR #3 與 PR #4 合併後的回歸測試。"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.log_tailer import LogTailer
from src.core.process_runner import ProcessRunner
from src.models import TaskConfig
from src.storage import ConfigLockedError, ConfigStorage


class TestMergedBehaviour(unittest.TestCase):
    def test_alternating_log_files_are_not_replayed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            got: list[str] = []
            tailer = LogTailer(str(root), "a/*.log;b/*.log", got.append)
            # 不啟動執行緒，直接逐次輪詢，結果不受時序影響
            written: list[str] = []
            for i in range(3):
                for folder in ("a", "b"):
                    line = f"{folder}{i}"
                    path = root / folder / "x.log"
                    with open(path, "a", encoding="utf-8") as fp:
                        fp.write(line + "\n")
                    written.append(line)
                    with patch.object(tailer, "_find_latest_file", return_value=path):
                        tailer._read_new_lines()
            self.assertEqual(got, written)

    def test_raw_task_loading_keeps_locked_file_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = ConfigStorage(tmp)
            with patch.object(storage, "_read_json", side_effect=PermissionError("locked")), patch(
                "src.storage.time.sleep"
            ):
                with self.assertRaises(ConfigLockedError):
                    storage.load_raw_task_dicts()

    def test_stop_logs_outside_runner_lock_for_elevated_process(self) -> None:
        class Fake:
            def terminate(self) -> bool:
                return False

        held: list[bool] = []
        runner = ProcessRunner(TaskConfig(name="t", game="g"), lambda *_a: None, lambda *_a: None)
        runner.on_log = lambda *_a: held.append(runner._lock.locked())
        runner._elevated = Fake()
        worker = threading.Thread(target=runner.stop)
        worker.start()
        worker.join(5)
        self.assertEqual(held, [False, False])


if __name__ == "__main__":
    unittest.main()
