"""圖示資源與遊戲徽章解析測試：驗證所有介面圖示與 8 大開源工具徽章均能正確載入與著色。"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

from src.catalog import CATALOG_TOOLS
from src.ui import icons, theme

USED_UI_ICONS = (
    "menu",
    "grid",
    "clock",
    "settings",
    "home",
    "arrow-up",
    "arrow-down",
    "plus",
    "search",
    "play",
    "stop",
    "x",
    "folder",
    "edit",
    "trash",
    "copy",
    "download",
    "upload",
    "refresh",
    "save",
    "warning",
    "external-link",
    "shield",
)


class TestIcons(unittest.TestCase):
    def setUp(self) -> None:
        icons.clear_cache()

    def test_all_used_ui_icon_masks_exist_and_tint(self) -> None:
        for name in USED_UI_ICONS:
            with self.subTest(icon=name):
                img = icons._tint_mask("png", name, 32, "#DA702C")
                self.assertIsNotNone(img, f"Missing UI icon mask: {name}")
                assert img is not None
                self.assertEqual(img.size, (32, 32))
                self.assertEqual(img.mode, "RGBA")
                # 確認非全透明（確實有繪製筆畫）
                alpha_extrema = img.getchannel("A").getextrema()
                self.assertGreater(alpha_extrema[1], 0, f"Icon {name} rendered blank")

    def test_all_catalog_tools_resolve_specific_game_emblems(self) -> None:
        for tool in CATALOG_TOOLS:
            with self.subTest(tool=tool.id, game=tool.game):
                key = icons.resolve_game_key(tool.game, tool.id)
                self.assertNotEqual(key, "generic", f"Tool {tool.id} should map to a dedicated game emblem")
                vis = icons.get_game_visual(tool.game, tool.id)
                self.assertEqual(vis.key, key)
                img = icons._tint_mask("games_png", key, 32, vis.accent[0])
                self.assertIsNotNone(img, f"Missing game emblem PNG: {key}")
                assert img is not None
                self.assertGreater(img.getchannel("A").getextrema()[1], 0)

    def test_unknown_game_falls_back_to_generic_emblem(self) -> None:
        key = icons.resolve_game_key("自訂未知遊戲", "")
        self.assertEqual(key, "generic")
        vis = icons.get_game_visual("自訂未知遊戲", "")
        self.assertEqual(vis.accent, theme.ACCENT)
        self.assertEqual(vis.soft_bg, theme.ACCENT_SOFT)
        img = icons._tint_mask("games_png", "generic", 32, "#BC5215")
        self.assertIsNotNone(img)
        self.assertFalse(icons.has_game_app_icon("自訂未知遊戲", ""))

    def test_all_catalog_games_load_official_app_icons_with_rounded_corners(self) -> None:
        for tool in CATALOG_TOOLS:
            with self.subTest(tool=tool.id, game=tool.game):
                key = icons.resolve_game_key(tool.game, tool.id)
                self.assertTrue(icons.has_game_app_icon(tool.game, tool.id))
                img = icons._load_app_icon_image(key, 64, rounded=True)
                self.assertIsNotNone(img, f"Missing official app icon: {key}")
                assert img is not None
                self.assertEqual(img.size, (64, 64))
                self.assertEqual(img.mode, "RGBA")
                # 確認四角經圓角裁切為透明、中心為不透明全彩影像
                self.assertEqual(img.getpixel((0, 0))[3], 0)
                self.assertGreater(img.getpixel((32, 32))[3], 200)

    def test_extract_exe_icon_image_from_windows_executable(self) -> None:
        if os.name != "nt":
            return
        sample_exe = Path(sys.executable)
        self.assertTrue(sample_exe.is_file())
        img = icons.extract_exe_icon_image(sample_exe, render_px=48, rounded=True)
        self.assertIsNotNone(img)
        assert img is not None
        self.assertEqual(img.size, (48, 48))
        self.assertEqual(img.mode, "RGBA")
        self.assertGreater(img.getchannel("A").getextrema()[1], 0)
        self.assertIsNone(icons.extract_exe_icon_image(Path("nonexistent_app_12345.exe")))


if __name__ == "__main__":
    unittest.main()
