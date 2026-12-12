"""測試隨身多電腦遊戲路徑 Profile 切換與自動掃描本機遊戲主程式功能。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.core.machine_profiles import MachineProfileManager, detect_local_game_exes


class TestMachineProfiles(unittest.TestCase):
    def test_detect_local_game_exes_finds_mock_games(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sr = root / "Star Rail" / "Games" / "StarRail.exe"
            sr.parent.mkdir(parents=True)
            sr.write_bytes(b"MZ")

            zzz = root / "ZenlessZoneZero Game" / "ZenlessZoneZero.exe"
            zzz.parent.mkdir(parents=True)
            zzz.write_bytes(b"MZ")

            with (
                patch("src.core.machine_profiles._list_windows_drives", return_value=[]),
                patch("src.core.machine_profiles._collect_registry_install_dirs", return_value=[]),
            ):
                found = detect_local_game_exes(extra_roots=[root])
            self.assertEqual(Path(found["march7th"]).resolve(), sr.resolve())
            self.assertEqual(Path(found["zzz_onedragon"]).resolve(), zzz.resolve())

    def test_switch_profiles_between_two_computers_updates_tool_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 建立兩台不同電腦的假遊戲執行檔路徑
            pc_a_exe = root / "PC_A_Games" / "StarRail.exe"
            pc_b_exe = root / "PC_B_Games" / "StarRail.exe"
            pc_a_exe.parent.mkdir(parents=True)
            pc_b_exe.parent.mkdir(parents=True)
            pc_a_exe.write_bytes(b"MZ")
            pc_b_exe.write_bytes(b"MZ")

            # 建立 march7th 設定檔
            m7_cfg = root / "tools" / "march7th" / "userdata" / "config.yaml"
            m7_cfg.parent.mkdir(parents=True)
            m7_cfg.write_text(f"game_path: {pc_a_exe} # 遊戲路徑\ndaily_enable: true\n", encoding="utf-8")

            mp = MachineProfileManager(root / "config", root)
            mp.record_tool_path("march7th", str(pc_a_exe), machine_id="HOME-PC")
            mp.record_tool_path("march7th", str(pc_b_exe), machine_id="LAB-PC")

            # 模擬隨身碟插到 LAB-PC：自動把 config.yaml 切換為 LAB-PC 的路徑
            applied_b = mp.apply_current_machine_profile(machine_id="LAB-PC")
            self.assertEqual(applied_b, ["march7th"])
            self.assertIn(str(pc_b_exe), m7_cfg.read_text(encoding="utf-8"))

            # 模擬插回 HOME-PC：自動切回 HOME-PC 的路徑且保留註解
            applied_a = mp.apply_current_machine_profile(machine_id="HOME-PC")
            self.assertEqual(applied_a, ["march7th"])
            txt = m7_cfg.read_text(encoding="utf-8")
            self.assertIn(str(pc_a_exe), txt)
            self.assertIn("# 遊戲路徑", txt)


if __name__ == "__main__":
    unittest.main()
