"""測試六大開源工具設定檔轉接器的無損讀寫（保留 YAML 註解與 JSON 未涉及欄位）。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from src.core.config_adapters import (
    BetterGIConfigAdapter,
    MaaEndConfigAdapter,
    March7thConfigAdapter,
    OkScriptConfigAdapter,
    OneDragonZZZConfigAdapter,
)


class TestConfigAdapters(unittest.TestCase):
    def test_march7th_yaml_lossless_preserves_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "tools" / "march7th" / "userdata" / "config.yaml"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                "# 頂部註解必須保留\n"
                "game_path: D:\\StarRail\\StarRail.exe # 遊戲安裝路徑\n"
                "pause_after_success: true # 結束暫停\n"
                "exit_app_after_success: false # 關閉助手\n"
                "after_finish: None # 完成後動作\n"
                "daily_enable: true # 每日實訓\n"
                "universe_enable: false # 模擬宇宙\n"
                "unrelated_custom_key: keep_me\n",
                encoding="utf-8",
            )

            adapter = March7thConfigAdapter(root)
            loaded = adapter.load()
            self.assertTrue(loaded.initialized)

            adapter.save(
                {
                    "game_path": r"E:\Games\StarRail.exe",
                    "after_finish": "Exit",
                    "exit_app_after_success": True,
                    "auto_exit_no_pause": True,
                    "universe_enable": True,
                }
            )
            updated = cfg.read_text(encoding="utf-8")
            self.assertIn("# 頂部註解必須保留", updated)
            self.assertIn("# 遊戲安裝路徑", updated)
            self.assertIn("game_path: E:\\Games\\StarRail.exe", updated)
            self.assertIn("after_finish: Exit # 完成後動作", updated)
            self.assertIn("exit_app_after_success: true # 關閉助手", updated)
            self.assertIn("pause_after_success: false", updated)
            self.assertIn("universe_enable: true", updated)
            self.assertIn("unrelated_custom_key: keep_me", updated)

    def test_zzz_onedragon_account_and_group_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            acc = root / "tools" / "zzz_onedragon" / "config" / "01" / "game_account.yml"
            grp = root / "tools" / "zzz_onedragon" / "config" / "01" / "one_dragon" / "_group.yml"
            acc.parent.mkdir(parents=True)
            grp.parent.mkdir(parents=True)
            acc.write_text("game_path: D:\\ZZZ\\ZZZ.exe\ngame_region: asia\n", encoding="utf-8")
            grp.write_text(
                "app_list:\n"
                "- app_id: daily_signin\n"
                "  enabled: true\n"
                "- app_id: lost_void\n"
                "  enabled: false\n",
                encoding="utf-8",
            )

            adapter = OneDragonZZZConfigAdapter(root)
            loaded = adapter.load()
            self.assertTrue(loaded.initialized)
            adapter.save({"game_region": "cn", "app:daily_signin": False, "app:lost_void": True})

            self.assertIn("game_region: cn", acc.read_text(encoding="utf-8"))
            grp_txt = grp.read_text(encoding="utf-8")
            self.assertIn("- app_id: daily_signin\n  enabled: false", grp_txt)
            self.assertIn("- app_id: lost_void\n  enabled: true", grp_txt)

    def test_maa_end_json_update_preserves_other_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "tools" / "maa_end" / "config" / "mxu-MaaEnd.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                json.dumps(
                    {
                        "customAccents": ["keep"],
                        "instances": [
                            {
                                "name": "全套日常",
                                "resourceName": "官服",
                                "controllerName": "Win32-Front",
                                "tasks": [
                                    {
                                        "taskName": "DailyRewards",
                                        "enabled": True,
                                        "enabledByController": {"Win32-Front": True},
                                    },
                                    {
                                        "taskName": "CloseGamePC",
                                        "enabled": False,
                                        "enabledByController": {"Win32-Front": False},
                                    },
                                ],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            adapter = MaaEndConfigAdapter(root)
            loaded = adapter.load()
            self.assertTrue(loaded.initialized)
            adapter.save({"resourceName": "國際服", "task:CloseGamePC": True})

            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved["customAccents"], ["keep"])
            self.assertEqual(saved["instances"][0]["resourceName"], "國際服")
            close_task = saved["instances"][0]["tasks"][1]
            self.assertTrue(close_task["enabled"])
            self.assertTrue(close_task["enabledByController"]["Win32-Front"])

    def test_ok_script_and_bettergi_adapters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # ok-nte
            ok_dir = root / "tools" / "ok_nte" / "configs"
            ok_dir.mkdir(parents=True)
            (ok_dir / "Basic Options.json").write_text(json.dumps({"Start/Stop": "F9", "Mute Game while in Background": False}), encoding="utf-8")
            (ok_dir / "devices.json").write_text(json.dumps({"pc_full_path": ""}), encoding="utf-8")

            ok_adapter = OkScriptConfigAdapter(root, "ok_nte", "異環 NTE", "ok-nte", "configs", "NTE.exe")
            self.assertTrue(ok_adapter.load().initialized)
            ok_adapter.save({"pc_full_path": r"D:\NTE\NTE.exe", "Mute Game while in Background": True})
            self.assertEqual(json.loads((ok_dir / "devices.json").read_text(encoding="utf-8"))["pc_full_path"], r"D:\NTE\NTE.exe")
            self.assertTrue(json.loads((ok_dir / "Basic Options.json").read_text(encoding="utf-8"))["Mute Game while in Background"])

            # BetterGI（未初始化 -> 初始化後寫入）
            bgi = BetterGIConfigAdapter(root)
            self.assertFalse(bgi.load().initialized)
            bgi_cfg = root / "tools" / "bettergi" / "User" / "config.json"
            bgi_cfg.parent.mkdir(parents=True)
            bgi_cfg.write_text(json.dumps({"GenshinStartConfig": {"InstallPath": ""}, "AutoPickConfig": {"Enabled": False}}), encoding="utf-8")
            self.assertTrue(bgi.load().initialized)
            bgi.save({"GenshinStartConfig.InstallPath": r"D:\Genshin\YuanShen.exe", "AutoPickConfig.Enabled": True})
            saved_bgi = json.loads(bgi_cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved_bgi["GenshinStartConfig"]["InstallPath"], r"D:\Genshin\YuanShen.exe")
            self.assertTrue(saved_bgi["AutoPickConfig"]["Enabled"])

    def test_yaml_special_characters_and_hash_in_windows_path_roundtrip(self) -> None:
        from src.core.config_adapters import _read_yaml_kv, _update_yaml_kv_lossless

        original = (
            "game_path: 'D:\\My #1 Games\\StarRail.exe' # 原本的行尾註解\n"
            "custom_note: plain\n"
        )
        kv0 = _read_yaml_kv(original)
        self.assertEqual(kv0["game_path"], r"D:\My #1 Games\StarRail.exe")

        updated = _update_yaml_kv_lossless(
            original,
            {
                "game_path": r"E:\Folder #2\O'Brien: Game\StarRail.exe",
                "custom_note": "line1\nline2",
                "spaced_val": " leading ",
            },
        )
        # 行尾註解必須保留，且新路徑中的 #2 不會被截斷或混入註解
        self.assertIn("# 原本的行尾註解", updated)
        kv1 = _read_yaml_kv(updated)
        self.assertEqual(kv1["game_path"], r"E:\Folder #2\O'Brien: Game\StarRail.exe")
        self.assertEqual(kv1["custom_note"], "line1\nline2")
        self.assertEqual(kv1["spaced_val"], " leading ")


if __name__ == "__main__":
    unittest.main()
