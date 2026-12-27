"""測試開源工具目錄、資產排序、.zip/.7z 解壓、保留設定升級、本機收納與快捷模式切換。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request
import zipfile

import py7zr

from src.catalog import CATALOG_BY_ID, CATALOG_TOOLS
from src.core.process_runner import build_command
from src.core.task_manager import TaskManager
from src.core.tool_installer import (
    BACKUP_SUFFIX,
    STAGING_SUFFIX,
    ReleaseAsset,
    ReleaseInfo,
    ToolInstaller,
    _SafeRedirectHandler,
    _is_7z_link_entry,
    _list_7z_names,
    _list_tar_names,
    extract_archive,
    filter_and_sort_assets,
    apply_github_proxy,
    find_bundled_7z_binary,
    flatten_single_root_dir,
    is_newer_version,
    _parse_digest,
)
from src.models import AppSettings, TaskConfig
from src.storage import ConfigStorage


class TestToolCatalogAndInstaller(unittest.TestCase):
    def test_catalog_contains_all_seven_games_and_asset_ranking(self) -> None:
        games = {tool.game for tool in CATALOG_TOOLS}
        for expected in ("原神", "崩壞：星穹鐵道", "明日方舟", "明日方舟：終末地", "絕區零", "鳴潮", "異環 NTE"):
            self.assertIn(expected, games)

        # 驗證 ok-ww 優先挑選 Global 資產
        ok_ww = CATALOG_BY_ID["ok_ww"]
        ranked = filter_and_sort_assets(
            ok_ww,
            (
                ReleaseAsset("ok-ww-win32-China-3.8.18.7z", "https://example/c", 100),
                ReleaseAsset("ok-ww-win32-Global-3.8.18.7z", "https://example/g", 100),
            ),
        )
        self.assertEqual(ranked[0].name, "ok-ww-win32-Global-3.8.18.7z")

        # 驗證三月七小助手排除 android apk 並優先挑選 full.zip
        m7 = CATALOG_BY_ID["march7th"]
        ranked_m7 = filter_and_sort_assets(
            m7,
            (
                ReleaseAsset("March7thAssistant_full_android.apk", "https://example/apk", 10),
                ReleaseAsset("March7thAssistant_full.7z", "https://example/7z", 10),
                ReleaseAsset("March7thAssistant_full.zip", "https://example/zip", 10),
            ),
        )
        self.assertEqual([a.name for a in ranked_m7], ["March7thAssistant_full.zip", "March7thAssistant_full.7z"])

        # 驗證絕區零 OneDragon 排除 RuntimeLauncher.zip 並優先挑選 WithRuntime-Full.zip
        zzz = CATALOG_BY_ID["zzz_onedragon"]
        ranked_zzz = filter_and_sort_assets(
            zzz,
            (
                ReleaseAsset("ZenlessZoneZero-OneDragon-RuntimeLauncher.zip", "https://example/u", 10),
                ReleaseAsset("ZenlessZoneZero-OneDragon-v2.0-WithRuntime.zip", "https://example/w", 10),
                ReleaseAsset("ZenlessZoneZero-OneDragon-v2.0-WithRuntime-Full.zip", "https://example/f", 10),
            ),
        )
        self.assertEqual(ranked_zzz[0].name, "ZenlessZoneZero-OneDragon-v2.0-WithRuntime-Full.zip")
        self.assertNotIn("ZenlessZoneZero-OneDragon-RuntimeLauncher.zip", [a.name for a in ranked_zzz])

    def test_install_zip_and_upgrade_7z_preserves_user_config_and_task_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            root.mkdir()
            storage = ConfigStorage(root / "config")
            mgr = TaskManager(storage, AppSettings(), project_root=root)
            installer = ToolInstaller(root, mgr)
            bettergi = CATALOG_BY_ID["bettergi"]

            # 準備 v1.0 .zip（帶一層巢狀目錄 BetterGI/）
            zip_path = Path(tmp) / "BetterGI_v1.0.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("BetterGI/BetterGI.exe", "v1-binary")
                zf.writestr("BetterGI/User/config.json", '{"ver": 1}')

            # 準備 v2.0 .7z（驗證 py7zr 解壓與升級保留 User/config.json）
            src_v2 = Path(tmp) / "src_v2"
            (src_v2 / "BetterGI").mkdir(parents=True)
            (src_v2 / "BetterGI" / "BetterGI.exe").write_text("v2-binary", encoding="utf-8")
            seven_z_path = Path(tmp) / "BetterGI_v2.0.7z"
            with py7zr.SevenZipFile(seven_z_path, "w") as zf:
                zf.writeall(src_v2 / "BetterGI", arcname="BetterGI")

            def _fake_download_v1(url, dest_file, on_progress, cancel_event):
                shutil.copy2(zip_path, dest_file)

            def _fake_download_v2(url, dest_file, on_progress, cancel_event):
                shutil.copy2(seven_z_path, dest_file)

            # 1) 首次安裝 v1.0 (.zip)
            rel1 = ReleaseInfo(bettergi.repo, "v1.0", "v1.0", "2026-11-01", bettergi.homepage, False, ())
            asset1 = ReleaseAsset("BetterGI_v1.0.zip", "https://example/v1.zip", 100)
            with patch.object(installer, "_download_file", side_effect=_fake_download_v1):
                meta1, task1 = installer.install_from_release(
                    bettergi, rel1, asset1, lambda _t, _r: None, threading.Event()
                )

            self.assertEqual(meta1.version, "v1.0")
            # 必須儲存為可攜式相對路徑
            self.assertFalse(Path(task1.executable_path).is_absolute())
            self.assertEqual(task1.executable_path.replace("\\", "/"), "tools/bettergi/BetterGI.exe")

            # 模擬使用者在 v1.0 修改了設定檔
            user_cfg = root / "tools" / "bettergi" / "User" / "config.json"
            user_cfg.write_text('{"my_account": "keep_me"}', encoding="utf-8")

            # 2) 升級至 v2.0 (.7z)
            rel2 = ReleaseInfo(bettergi.repo, "v2.0", "v2.0", "2026-11-30", bettergi.homepage, False, ())
            asset2 = ReleaseAsset("BetterGI_v2.0.7z", "https://example/v2.7z", 100)
            with patch.object(installer, "_download_file", side_effect=_fake_download_v2):
                meta2, task2 = installer.install_from_release(
                    bettergi, rel2, asset2, lambda _t, _r: None, threading.Event()
                )

            self.assertEqual(meta2.version, "v2.0")
            # 任務 ID 必須保持一致（不破壞現有排程）
            self.assertEqual(task2.id, task1.id)
            # 執行檔已更新為 v2，且使用者設定完整保留
            self.assertEqual((root / "tools" / "bettergi" / "BetterGI.exe").read_text(encoding="utf-8"), "v2-binary")
            self.assertEqual(user_cfg.read_text(encoding="utf-8"), '{"my_account": "keep_me"}')

    def test_import_local_folder_and_march7th_mode_switching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            root.mkdir()
            existing = Path(tmp) / "my_march7th"
            existing.mkdir()
            (existing / "March7th Assistant.exe").write_text("cli", encoding="utf-8")
            (existing / "March7th Launcher.exe").write_text("gui", encoding="utf-8")
            (existing / "userdata").mkdir()
            (existing / "userdata" / "config.yaml").write_text(
                "pause_after_success: true\n"
                "exit_after_failure: false\n"
                "exit_app_after_success: false\n"
                "after_finish: None\n",
                encoding="utf-8",
            )

            storage = ConfigStorage(root / "config")
            mgr = TaskManager(storage, AppSettings(), project_root=root)
            installer = ToolInstaller(root, mgr)
            m7 = CATALOG_BY_ID["march7th"]
            self.assertIn("userdata", m7.preserve_paths)
            self.assertEqual(m7.log_watch_pattern, "userdata/logs/*.log")
            self.assertIn("StarRail.exe", m7.default_post_kill_processes)

            meta, task = installer.import_local_folder(existing, tool=m7)
            self.assertEqual(meta.source, "local")
            self.assertFalse(Path(task.executable_path).is_absolute())
            self.assertIn("StarRail.exe", task.post_kill_processes)
            self.assertEqual(task.log_watch_pattern, "userdata/logs/*.log")

            # 驗證安裝／收納後自動套用無損無人值守退出設定
            m7_cfg = (root / "tools" / "march7th" / "userdata" / "config.yaml").read_text(encoding="utf-8")
            self.assertIn("after_finish: Exit", m7_cfg)
            self.assertIn("exit_app_after_success: true", m7_cfg)
            self.assertIn("pause_after_success: false", m7_cfg)
            self.assertIn("exit_after_failure: true", m7_cfg)

            # 預設模式應為「完整一條龍 (CLI)」-> March7th Assistant.exe main
            cmd_cli = build_command(task, base_dir=root)
            self.assertTrue(cmd_cli[0].endswith("March7th Assistant.exe"))
            self.assertEqual(cmd_cli[1:], ["main"])

            # 切換為「開啟圖形介面」-> March7th Launcher.exe（無參數）
            mgr.set_task_mode(task.id, "開啟圖形介面")
            reloaded = mgr.get_task(task.id)
            assert reloaded is not None
            cmd_gui = build_command(reloaded, base_dir=root)
            self.assertTrue(cmd_gui[0].endswith("March7th Launcher.exe"))
            self.assertEqual(cmd_gui[1:], [])

    def test_extract_bcj2_7z_archive_with_bundled_7zr(self) -> None:
        """驗證內建 7zr.exe 能解壓 py7zr 不支援的 BCJ2 濾鏡 .7z（如 BetterGI）。"""
        import subprocess

        seven_z = find_bundled_7z_binary()
        self.assertIsNotNone(seven_z, "預期專案內建 vendor/7zr.exe")
        assert seven_z is not None

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "payload"
            src.mkdir()
            # 放入模擬二進位檔案並明確以 BCJ2 + LZMA2 壓縮
            (src / "BetterGI.exe").write_bytes(b"MZ" + bytes(range(256)) * 64)
            archive = tmp_path / "bcj2_test.7z"
            res = subprocess.run(
                [seven_z, "a", "-t7z", "-m0=BCJ2", "-m1=LZMA2", str(archive), str(src)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))

            dest = tmp_path / "out"
            extract_archive(archive, dest)
            flatten_single_root_dir(dest)
            self.assertTrue((dest / "BetterGI.exe").is_file())
            self.assertEqual((dest / "BetterGI.exe").stat().st_size, 2 + 256 * 64)

    def test_zzz_onedragon_cli_defaults_and_legacy_task_migration(self) -> None:
        """驗證絕區零 OneDragon 預設帶 -o -c 自動運行與關閉遊戲，並能自動升級舊版任務設定。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            root.mkdir()
            storage = ConfigStorage(root / "config")
            legacy_task = TaskConfig(
                id="task_legacy_zzz",
                name="絕區零 OneDragon (一條龍)",
                game="絕區零",
                tool_type="exe",
                executable_path="tools\\zzz_onedragon\\OneDragon-RuntimeLauncher.exe",
                arguments="",
                working_dir="tools\\zzz_onedragon",
                run_as_admin=True,
                log_watch_pattern=".log/*.log",
                post_kill_processes="",
                catalog_id="zzz_onedragon",
                launch_modes=[{"label": "啟動 OneDragon", "arguments": "", "executable_override": ""}],
                selected_mode="啟動 OneDragon",
            )
            storage.save_tasks([legacy_task])

            mgr = TaskManager(storage, AppSettings(), project_root=root)
            migrated = mgr.get_task("task_legacy_zzz")
            assert migrated is not None

            self.assertEqual(migrated.arguments, "-o -c")
            self.assertEqual(migrated.log_watch_pattern, ".log/log.txt")
            self.assertIn("ZenlessZoneZero.exe", migrated.post_kill_processes)
            self.assertIn("OneDragon-RuntimeLauncher.exe", migrated.post_kill_processes)

            daily_mode = migrated.resolve_daily_mode()
            assert daily_mode is not None
            self.assertEqual(daily_mode.arguments, "-o -c")
            self.assertEqual(build_command(migrated, base_dir=root)[1:], ["-o", "-c"])

            gui_mode = migrated.resolve_settings_gui_mode()
            self.assertEqual(gui_mode.arguments, "")
            self.assertEqual(build_command(migrated, base_dir=root, mode_label=gui_mode.label)[1:], [])



class TestExtractionSafety(unittest.TestCase):
    def test_zip_slip_with_similar_prefix_dir_is_rejected(self) -> None:
        from src.core.tool_installer import extract_archive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "evil.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../staging_evil/pwn.txt", "x")
            dest = root / "staging"
            with self.assertRaises(RuntimeError):
                extract_archive(archive, dest)
            self.assertFalse((root / "staging_evil" / "pwn.txt").exists())

    def test_zip_with_absolute_or_drive_path_is_rejected(self) -> None:
        from src.core.tool_installer import extract_archive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for evil in ("C:/Windows/pwn.txt", "/pwn.txt"):
                archive = root / "evil.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    zf.writestr(evil, "x")
                with self.assertRaises(RuntimeError):
                    extract_archive(archive, root / "dest")

    def test_normal_zip_still_extracts(self) -> None:
        from src.core.tool_installer import extract_archive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "ok.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Tool/Tool.exe", "x")
                zf.writestr("Tool/data/a.txt", "y")
            extract_archive(archive, root / "dest")
            self.assertTrue((root / "dest" / "Tool" / "Tool.exe").is_file())

    def test_7z_with_parent_traversal_is_rejected(self) -> None:
        from src.core.tool_installer import extract_archive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "evil.7z"
            payload = root / "payload.txt"
            payload.write_text("x", encoding="utf-8")
            with py7zr.SevenZipFile(archive, "w") as zf:
                zf.write(payload, "../escaped_7z/pwn.txt")
            dest = root / "dest"
            with self.assertRaises(RuntimeError):
                extract_archive(archive, dest)
            self.assertFalse((root / "escaped_7z").exists())

    def test_zip_symlink_entry_is_rejected_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "symlink.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                info = zipfile.ZipInfo("link_dir")
                info.create_system = 3  # Unix
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "/etc")
                zf.writestr("link_dir/payload.txt", "boom")
            dest = root / "dest"
            with self.assertRaisesRegex(RuntimeError, "連結檔"):
                extract_archive(archive, dest)
            self.assertFalse((dest / "link_dir").exists())

    def test_7z_and_tar_and_py7zr_symlink_entries_are_rejected_before_extraction(self) -> None:
        # 1) _is_7z_link_entry 精準辨識符號連結／硬連結／重解析點，且不誤殺一般檔
        self.assertFalse(_is_7z_link_entry({"Path": "a.txt", "Attributes": "A"}))
        self.assertFalse(_is_7z_link_entry({"Path": "dir", "Attributes": "D"}))
        self.assertFalse(_is_7z_link_entry({"Path": "a.txt", "Attributes": "A_ -rw-r--r--"}))
        self.assertTrue(_is_7z_link_entry({"Path": "lnk", "Symbolic Link": "C:\\Windows"}))
        self.assertTrue(_is_7z_link_entry({"Path": "hlnk", "Hard Link": "other.exe"}))
        self.assertTrue(_is_7z_link_entry({"Path": "junc", "Attributes": "DL"}))
        self.assertTrue(_is_7z_link_entry({"Path": "ulnk", "Attributes": "A_ lrwxrwxrwx"}))
        self.assertTrue(_is_7z_link_entry({"Path": "mlnk", "Mode": "lrwxrwxrwx"}))

        # 2) _list_7z_names 帶 -p 且在發現連結條目時立刻拒絕
        fake_slt = (
            b"----------\n"
            b"Path = evil_link\n"
            b"Attributes = DL\n"
            b"Symbolic Link = C:\\Windows\\System32\n\n"
        )
        with patch("src.core.tool_installer._run_cmd_cancellable", return_value=(0, fake_slt, b"")) as mock_run:
            with self.assertRaisesRegex(RuntimeError, "連結檔"):
                _list_7z_names("7zr.exe", Path("a.7z"), 0)
            self.assertIn("-p", mock_run.call_args.args[0])

        # 3) _list_tar_names 透過 tar -tvf 發現連結條目時立刻拒絕
        with patch(
            "src.core.tool_installer._run_cmd_cancellable",
            return_value=(0, b"lrwxrwxrwx 0 root root 0 Jan 1 00:00 link -> /etc/passwd\n", b""),
        ) as mock_tar:
            with self.assertRaisesRegex(RuntimeError, "連結檔"):
                _list_tar_names("tar.exe", Path("a.7z"), 0)
            self.assertEqual(mock_tar.call_count, 1)  # 未進入 -tf

        # 4) py7zr 回退分支同樣在解壓前拒絕 symlink
        with tempfile.TemporaryDirectory() as tmp:
            fake_info = MagicMock(filename="foo", is_symlink=True, is_junction=False)
            fake_zf = MagicMock()
            fake_zf.__enter__.return_value = fake_zf
            fake_zf.list.return_value = [fake_info]
            with (
                patch("src.core.tool_installer.find_bundled_7z_binary", return_value=None),
                patch("py7zr.SevenZipFile", return_value=fake_zf),
            ):
                with self.assertRaisesRegex(RuntimeError, "連結檔"):
                    extract_archive(Path(tmp) / "fake.7z", Path(tmp) / "out")
            fake_zf.extractall.assert_not_called()

    def test_7z_fallback_resets_partial_files_in_dest_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "ok.txt").write_text("clean", encoding="utf-8")
            archive = root / "ok.7z"
            with py7zr.SevenZipFile(archive, "w") as zf:
                zf.writeall(src, arcname="pkg")

            dest = root / "out"

            def _failing_7z_extract(cmd, *_a, **_k):
                if cmd[1] == "l":
                    return (0, b"----------\nPath = pkg/ok.txt\nAttributes = A\n\n", b"")
                # 模擬 7zr 解壓到一半留下殘留檔後失敗
                (dest / "half_corrupt.bin").write_text("junk", encoding="utf-8")
                return (2, b"", b"crc error")

            with (
                patch("src.core.tool_installer.find_bundled_7z_binary", return_value="7zr.exe"),
                patch("src.core.tool_installer._run_cmd_cancellable", side_effect=_failing_7z_extract),
            ):
                extract_archive(archive, dest)
            self.assertFalse((dest / "half_corrupt.bin").exists())
            self.assertTrue((dest / "pkg" / "ok.txt").is_file())


class TestAtomicUpgrade(unittest.TestCase):
    """升級改為「暫存區驗證通過後才原子切換」：任何失敗都不得動到既有安裝。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "hub"
        self.root.mkdir()
        mgr = TaskManager(ConfigStorage(self.root / "config"), AppSettings(), project_root=self.root)
        self.installer = ToolInstaller(self.root, mgr)
        self.tool = CATALOG_BY_ID["bettergi"]
        self.release = ReleaseInfo(self.tool.repo, "v2.0", "v2.0", "2026-11-30", self.tool.homepage, False, ())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_zip(self, name: str, files: dict[str, str]) -> Path:
        path = self.tmp / name
        with zipfile.ZipFile(path, "w") as zf:
            for rel, text in files.items():
                zf.writestr(rel, text)
        return path

    def _install(self, archive: Path, sha256: str = "", cancel: threading.Event | None = None):
        asset = ReleaseAsset(archive.name, "https://example/x", 100, sha256=sha256)

        def _fake_download(url, dest_file, on_progress, cancel_event):
            shutil.copy2(archive, dest_file)

        with patch.object(self.installer, "_download_file", side_effect=_fake_download):
            return self.installer.install_from_release(
                self.tool, self.release, asset, lambda _t, _r: None, cancel or threading.Event()
            )

    def _seed_v1(self) -> Path:
        self._install(self._make_zip("v1.zip", {"BetterGI.exe": "v1", "User/config.json": "mine"}))
        return self.root / "tools" / "bettergi"

    def _no_leftovers(self) -> None:
        names = [p.name for p in (self.root / "tools").iterdir()]
        self.assertFalse([n for n in names if n.endswith((STAGING_SUFFIX, BACKUP_SUFFIX))], names)

    def test_archive_without_executable_keeps_old_install(self) -> None:
        install_dir = self._seed_v1()
        bad = self._make_zip("bad.zip", {"readme.txt": "no exe here"})
        with self.assertRaises(RuntimeError):
            self._install(bad)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self.assertEqual((install_dir / "User" / "config.json").read_text(encoding="utf-8"), "mine")
        self._no_leftovers()

    def test_registration_failure_rolls_back_to_old_version(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        with patch.object(self.installer, "_register_catalog_task", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self._install(v2)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self.assertEqual((install_dir / "User" / "config.json").read_text(encoding="utf-8"), "mine")
        self._no_leftovers()

    def test_failed_swap_restores_old_directory(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        real_rename = Path.rename

        def _flaky_rename(self_path, target):
            if self_path.name.endswith(STAGING_SUFFIX):
                raise PermissionError("locked")
            return real_rename(self_path, target)

        with patch.object(Path, "rename", _flaky_rename):
            with self.assertRaises(RuntimeError):
                self._install(v2)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self._no_leftovers()

    def test_installer_only_exe_release_is_refused_before_download(self) -> None:
        """僅提供 *-setup-*.exe 安裝程式的 Release 必須在下載前拒絕，且不得動到既有安裝。"""
        install_dir = self._seed_v1()
        setup_exe = self.tmp / "ok-ef-win32-Global-setup-v2.0.44.exe"
        setup_exe.write_bytes(b"MZ-installer")
        asset = ReleaseAsset(setup_exe.name, "https://example/setup", 100)

        with patch.object(self.installer, "_download_file") as download:
            with self.assertRaises(RuntimeError) as ctx:
                self.installer.install_from_release(
                    self.tool, self.release, asset, lambda _t, _r: None, threading.Event()
                )
        download.assert_not_called()
        self.assertIn("安裝程式", str(ctx.exception))
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self._no_leftovers()

    def test_running_tool_blocks_upgrade_before_download(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        downloads: list[str] = []
        asset = ReleaseAsset(v2.name, "https://example/x", 100)
        with patch.object(self.installer, "is_tool_running", return_value=True), patch.object(
            self.installer, "_download_file", side_effect=lambda *a, **k: downloads.append("x")
        ):
            with self.assertRaisesRegex(RuntimeError, "仍在執行"):
                self.installer.install_from_release(
                    self.tool, self.release, asset, lambda _t, _r: None, threading.Event()
                )
        self.assertEqual(downloads, [])
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")

    def test_sha256_mismatch_aborts_and_match_installs(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            self._install(v2, sha256="0" * 64)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self._no_leftovers()

        good = hashlib.sha256(v2.read_bytes()).hexdigest()
        self._install(v2, sha256=good)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v2")
        self.assertEqual((install_dir / "User" / "config.json").read_text(encoding="utf-8"), "mine")
        self._no_leftovers()

    def test_insufficient_disk_space_aborts_before_download(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        asset = ReleaseAsset(v2.name, "https://example/x", 500 * 1024 * 1024)
        fake_usage = shutil._ntuple_diskusage(100 * 1024 * 1024, 90 * 1024 * 1024, 10 * 1024 * 1024)
        with patch("src.core.tool_installer.shutil.disk_usage", return_value=fake_usage), patch.object(
            self.installer, "_download_file"
        ) as dl:
            with self.assertRaisesRegex(RuntimeError, "磁碟空間不足"):
                self.installer.install_from_release(
                    self.tool, self.release, asset, lambda _t, _r: None, threading.Event()
                )
            dl.assert_not_called()
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")

    def test_recover_interrupted_installs(self) -> None:
        tools = self.root / "tools"
        (tools / f"a{STAGING_SUFFIX}").mkdir()
        (tools / f"a{STAGING_SUFFIX}" / "half.bin").write_text("x", encoding="utf-8")
        # 切換到一半中斷：只剩 .nx-old → 應還原
        (tools / f"b{BACKUP_SUFFIX}").mkdir()
        (tools / f"b{BACKUP_SUFFIX}" / "b.exe").write_text("old", encoding="utf-8")
        # 已切換完成但沒刪備份：新版存在 → 備份應被清掉
        (tools / "c").mkdir()
        (tools / "c" / "c.exe").write_text("new", encoding="utf-8")
        (tools / f"c{BACKUP_SUFFIX}").mkdir()

        notes = self.installer.recover_interrupted_installs()

        self.assertEqual(len(notes), 3)
        self.assertFalse((tools / f"a{STAGING_SUFFIX}").exists())
        self.assertEqual((tools / "b" / "b.exe").read_text(encoding="utf-8"), "old")
        self.assertEqual((tools / "c" / "c.exe").read_text(encoding="utf-8"), "new")
        self._no_leftovers()

    def test_import_without_exe_keeps_existing_install(self) -> None:
        install_dir = self._seed_v1()
        empty_src = self.tmp / "empty_tool"
        empty_src.mkdir()
        (empty_src / "notes.txt").write_text("no exe", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.installer.import_local_folder(empty_src, tool=self.tool)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self._no_leftovers()

    def test_import_replaces_atomically_and_rejects_source_containing_tools(self) -> None:
        install_dir = self._seed_v1()
        src = self.tmp / "my_bettergi"
        src.mkdir()
        (src / "BetterGI.exe").write_text("local", encoding="utf-8")
        meta, _task = self.installer.import_local_folder(src, tool=self.tool)
        self.assertEqual(meta.source, "local")
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "local")
        self.assertEqual(self.installer.get_installed_meta("bettergi").source, "local")  # type: ignore[union-attr]
        self._no_leftovers()

        with self.assertRaisesRegex(RuntimeError, "tools"):
            self.installer.import_local_folder(self.tmp, tool=self.tool)  # self.tmp 包含 hub/tools

    def test_http_proxy_requires_sha256_before_download(self) -> None:
        install_dir = self._seed_v1()
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        asset_no_hash = ReleaseAsset(v2.name, "https://github.com/org/repo/releases/download/v2/v2.zip", 100, sha256="")

        with patch.object(self.installer, "_download_file") as dl:
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                self.installer.install_from_release(
                    self.tool, self.release, asset_no_hash, lambda _t, _r: None, threading.Event(), github_proxy="http://proxy.example/"
                )
            dl.assert_not_called()
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")

        # 有 SHA-256 時 http 代理可放行並完成驗證安裝
        good_hash = hashlib.sha256(v2.read_bytes()).hexdigest()
        asset_with_hash = ReleaseAsset(v2.name, "https://github.com/org/repo/releases/download/v2/v2.zip", 100, sha256=good_hash)
        with patch.object(self.installer, "_download_file", side_effect=lambda u, d, p, c: shutil.copy2(v2, d)):
            self.installer.install_from_release(
                self.tool, self.release, asset_with_hash, lambda _t, _r: None, threading.Event(), github_proxy="http://proxy.example/"
            )
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v2")

    def test_per_tool_lock_rejects_concurrent_install(self) -> None:
        v2 = self._make_zip("v2.zip", {"BetterGI.exe": "v2"})
        lock = self.installer._get_tool_lock(self.tool.id)
        lock.acquire()
        try:
            self.assertTrue(self.installer.has_active_installs())
            with self.assertRaisesRegex(RuntimeError, "正在安裝或更新中"):
                self._install(v2)
        finally:
            lock.release()
        self.assertFalse(self.installer.has_active_installs())

    def test_staging_readonly_files_are_cleaned_up_on_failure(self) -> None:
        install_dir = self._seed_v1()
        bad_zip = self._make_zip("ro_bad.zip", {"readonly.txt": "no exe"})

        def _extract_and_mark_ro(archive_path, dest_dir, cancel_event=None):
            dest_dir.mkdir(parents=True, exist_ok=True)
            f = dest_dir / "readonly.txt"
            f.write_text("locked", encoding="utf-8")
            os.chmod(f, stat.S_IREAD)

        with patch("src.core.tool_installer.extract_archive", side_effect=_extract_and_mark_ro):
            with self.assertRaises(RuntimeError):
                self._install(bad_zip)
        self.assertEqual((install_dir / "BetterGI.exe").read_text(encoding="utf-8"), "v1")
        self._no_leftovers()

    def test_is_tool_running_detects_task_manager_python_script_in_tool_dir(self) -> None:
        tool_dir = self.root / "tools" / "bettergi"
        tool_dir.mkdir(parents=True, exist_ok=True)
        script = tool_dir / "run.py"
        script.write_text("import time\ntime.sleep(15)\n", encoding="utf-8")

        task = self.installer.task_manager.add_task(
            TaskConfig(
                name="PyScript",
                game="原神",
                tool_type="python",
                executable_path=str(script),
                working_dir=str(tool_dir),
                python_interpreter=sys.executable,
                catalog_id="bettergi",
            )
        )
        self.installer.task_manager.start_task(task.id)
        try:
            self.assertTrue(self.installer.is_tool_running(tool_dir, tool_id="bettergi"))
        finally:
            self.installer.task_manager.stop_all(wait_timeout=5.0)
        self.assertFalse(self.installer.is_tool_running(tool_dir, tool_id="bettergi"))

    def test_download_file_rejects_truncated_response(self) -> None:
        fake_resp = MagicMock()
        fake_resp.headers = {"Content-Length": "100"}
        fake_resp.read.side_effect = [b"0123456789", b""]
        fake_resp.__enter__.return_value = fake_resp
        dest = self.tmp / "truncated.zip"

        with patch("src.core.tool_installer._open_url", return_value=fake_resp):
            with self.assertRaisesRegex(RuntimeError, "下載檔案不完整"):
                self.installer._download_file("https://github.com/a/b.zip", dest, lambda _t, _r: None, threading.Event())


class TestIntegrityHelpers(unittest.TestCase):
    def test_proxy_must_be_http_or_https(self) -> None:
        self.assertEqual(apply_github_proxy("https://github.com/a", ""), "https://github.com/a")
        self.assertEqual(
            apply_github_proxy("https://github.com/a", "https://gh-proxy.com"),
            "https://gh-proxy.com/https://github.com/a",
        )
        for bad in ("file:///C:/secret", "ftp://x.y/", "gh-proxy.com", "javascript:alert(1)"):
            with self.assertRaises(ValueError, msg=bad):
                apply_github_proxy("https://github.com/a", bad)

    def test_parse_digest(self) -> None:
        good = "a" * 64
        self.assertEqual(_parse_digest(f"sha256:{good}"), good)
        self.assertEqual(_parse_digest(f"SHA256:{good.upper()}"), good)
        for bad in (None, "", "sha1:abc", "sha256:short", f"md5:{good}"):
            self.assertEqual(_parse_digest(bad), "", msg=str(bad))

    def test_is_newer_version(self) -> None:
        self.assertTrue(is_newer_version("v1.10.0", "v1.9.0"))
        self.assertFalse(is_newer_version("v1.9.0", "v1.10.0"))
        self.assertFalse(is_newer_version("1.2.0", "v1.2.0"))
        self.assertTrue(is_newer_version("v1.2.1", "v1.2"))
        self.assertTrue(is_newer_version("nightly-b", "nightly-a"))  # 無法解析數字 → 字串不同即視為更新
        self.assertFalse(is_newer_version("nightly", "nightly"))

    def test_safe_redirect_handler_blocks_downgrade_and_non_http_schemes(self) -> None:
        req = urllib.request.Request("https://github.com/org/repo/releases/download/v1/a.zip")
        strict = _SafeRedirectHandler(allow_http=False)
        self.assertIsNotNone(strict.redirect_request(req, None, 302, "Found", {}, "https://objects.githubusercontent.com/a.zip"))
        for bad_target in ("http://evil.example/a.zip", "file:///C:/Windows/win.ini", "ftp://evil.example/a.zip"):
            with self.assertRaises(urllib.error.URLError, msg=bad_target):
                strict.redirect_request(req, None, 302, "Found", {}, bad_target)

        http_allowed = _SafeRedirectHandler(allow_http=True)
        self.assertIsNotNone(http_allowed.redirect_request(req, None, 302, "Found", {}, "http://mirror.example/a.zip"))
        for bad_target in ("file:///C:/secret", "ftp://evil.example/a.zip"):
            with self.assertRaises(urllib.error.URLError, msg=bad_target):
                http_allowed.redirect_request(req, None, 302, "Found", {}, bad_target)


class TestCatalogPresetsAndMigration(unittest.TestCase):
    def test_catalog_and_presets_enhanced_defaults(self) -> None:
        from src.presets import TOOL_PRESETS

        for tool in CATALOG_TOOLS:
            self.assertEqual(tool.default_stall_timeout_minutes, 10, msg=tool.id)

        bgi = CATALOG_BY_ID["bettergi"]
        self.assertEqual(bgi.default_arguments, "--startOneDragon")
        self.assertIn("BetterGI.exe", bgi.default_post_kill_processes)
        self.assertIn("YuanShen.exe", bgi.default_post_kill_processes)
        self.assertIn("GenshinImpact.exe", bgi.default_post_kill_processes)

        maa_end = CATALOG_BY_ID["maa_end"]
        self.assertEqual(maa_end.default_arguments, "--autostart --quit-after-run")
        self.assertIn("Endfield.exe", maa_end.default_post_kill_processes)
        self.assertTrue(any(m.arguments == "--autostart --quit-after-run" for m in maa_end.launch_modes))

        ok_ww = CATALOG_BY_ID["ok_ww"]
        self.assertEqual(ok_ww.log_watch_pattern, "logs/*.log;data/apps/ok-ww/working/logs/*.log")
        self.assertIn("Client-Win64-Shipping.exe", ok_ww.default_post_kill_processes)

        ok_nte = CATALOG_BY_ID["ok_nte"]
        self.assertEqual(ok_nte.log_watch_pattern, "logs/*.log;data/apps/ok-nte/working/logs/*.log")
        self.assertIn("ok-nte.exe", ok_nte.default_post_kill_processes)

        ok_ef = CATALOG_BY_ID["ok_endfield"]
        self.assertEqual(ok_ef.default_arguments, "-t 1 -e")
        self.assertEqual(ok_ef.log_watch_pattern, "logs/*.log;data/apps/ok-end-field/working/logs/*.log")
        self.assertIn("Endfield.exe", ok_ef.default_post_kill_processes)

        presets_by_label = {p.label: p for p in TOOL_PRESETS}
        maa_end_preset = next(p for p in TOOL_PRESETS if "MaaEnd" in p.label)
        self.assertEqual(maa_end_preset.arguments, "--autostart --quit-after-run")
        self.assertEqual(maa_end_preset.stall_timeout_minutes, 10)
        self.assertIn("Endfield.exe", maa_end_preset.post_kill_processes)

        ok_ww_preset = next(p for p in TOOL_PRESETS if "ok-ww" in p.label)
        self.assertEqual(ok_ww_preset.arguments, "-t DailyTask -e")
        self.assertEqual(ok_ww_preset.log_watch_pattern, "logs/*.log;data/apps/ok-ww/working/logs/*.log")
        self.assertIn("Client-Win64-Shipping.exe", ok_ww_preset.post_kill_processes)
        self.assertEqual(ok_ww_preset.stall_timeout_minutes, 10)
        self.assertIn("自訂工具 / 腳本（空白範本）", presets_by_label)

    def test_legacy_catalog_migration_for_all_tools_and_preserves_explicit_user_clears(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            root.mkdir()
            storage = ConfigStorage(root / "config")
            # 模擬升級前的舊版 tasks.json（不含 stall_timeout_minutes 鍵）
            legacy_payload = [
                {
                    "id": "legacy_bgi",
                    "name": "BetterGI",
                    "game": "原神",
                    "tool_type": "exe",
                    "executable_path": "tools/bettergi/BetterGI.exe",
                    "arguments": "--startOneDragon",
                    "working_dir": "tools/bettergi",
                    "run_as_admin": True,
                    "log_watch_pattern": "log/better-genshin-impact*.log",
                    "post_kill_processes": "",
                    "catalog_id": "bettergi",
                    "launch_modes": [
                        {"label": "直接跑一條龍", "arguments": "--startOneDragon", "executable_override": ""},
                        {"label": "開啟設定介面", "arguments": "", "executable_override": ""},
                    ],
                    "selected_mode": "直接跑一條龍",
                },
                {
                    "id": "legacy_maa_end",
                    "name": "MaaEnd",
                    "game": "明日方舟：終末地",
                    "tool_type": "exe",
                    "executable_path": "tools/maa_end/MaaEnd.exe",
                    "arguments": "--autostart",
                    "working_dir": "tools/maa_end",
                    "run_as_admin": True,
                    "log_watch_pattern": "debug/*.log",
                    "post_kill_processes": "",
                    "catalog_id": "maa_end",
                    "launch_modes": [
                        {"label": "自動啟動日常 (--autostart)", "arguments": "--autostart", "executable_override": ""},
                        {"label": "開啟主介面", "arguments": "", "executable_override": ""},
                    ],
                    "selected_mode": "自動啟動日常 (--autostart)",
                },
                {
                    "id": "legacy_ok_ww",
                    "name": "ok-ww",
                    "game": "鳴潮",
                    "tool_type": "exe",
                    "executable_path": "tools/ok_ww/ok-ww.exe",
                    "arguments": "-t DailyTask -e",
                    "working_dir": "tools/ok_ww",
                    "run_as_admin": True,
                    "log_watch_pattern": "logs/*.log",
                    "post_kill_processes": "",
                    "catalog_id": "ok_ww",
                    "launch_modes": [
                        {"label": "自動日常並退出 (CLI)", "arguments": "-t DailyTask -e", "executable_override": ""},
                        {"label": "開啟設定介面", "arguments": "", "executable_override": ""},
                    ],
                    "selected_mode": "自動日常並退出 (CLI)",
                },
                {
                    "id": "legacy_ok_ef",
                    "name": "ok-end-field",
                    "game": "明日方舟：終末地",
                    "tool_type": "exe",
                    "executable_path": "tools/ok_endfield/ok-ef.exe",
                    "arguments": "",
                    "working_dir": "tools/ok_endfield",
                    "run_as_admin": True,
                    "log_watch_pattern": "logs/*.log",
                    "post_kill_processes": "",
                    "catalog_id": "ok_endfield",
                    "launch_modes": [
                        {"label": "啟動 ok-end-field", "arguments": "", "executable_override": ""},
                    ],
                    "selected_mode": "啟動 ok-end-field",
                },
            ]
            storage.tasks_path.write_text(json.dumps(legacy_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            mgr = TaskManager(storage, AppSettings(), project_root=root)

            bgi = mgr.get_task("legacy_bgi")
            assert bgi is not None
            self.assertIn("YuanShen.exe", bgi.post_kill_processes)
            self.assertEqual(bgi.stall_timeout_minutes, 10)

            maa_end = mgr.get_task("legacy_maa_end")
            assert maa_end is not None
            self.assertEqual(maa_end.resolved_arguments(), "--autostart --quit-after-run")
            self.assertIn("Endfield.exe", maa_end.post_kill_processes)
            self.assertEqual(maa_end.stall_timeout_minutes, 10)

            ok_ww = mgr.get_task("legacy_ok_ww")
            assert ok_ww is not None
            self.assertEqual(ok_ww.log_watch_pattern, "logs/*.log;data/apps/ok-ww/working/logs/*.log")
            self.assertIn("Client-Win64-Shipping.exe", ok_ww.post_kill_processes)
            self.assertEqual(ok_ww.stall_timeout_minutes, 10)

            ok_ef = mgr.get_task("legacy_ok_ef")
            assert ok_ef is not None
            self.assertEqual(ok_ef.resolved_arguments(), "-t 1 -e")
            self.assertEqual(ok_ef.log_watch_pattern, "logs/*.log;data/apps/ok-end-field/working/logs/*.log")
            self.assertIn("Endfield.exe", ok_ef.post_kill_processes)
            self.assertEqual(ok_ef.stall_timeout_minutes, 10)

            # 使用者刻意清空 post_kill_processes 與將 stall_timeout_minutes 設為 0 後，重啟絕不可被填回
            bgi.post_kill_processes = ""
            bgi.stall_timeout_minutes = 0
            mgr.update_task(bgi)

            mgr2 = TaskManager(storage, AppSettings(), project_root=root)
            reloaded_bgi = mgr2.get_task("legacy_bgi")
            assert reloaded_bgi is not None
            self.assertEqual(reloaded_bgi.post_kill_processes, "")
            self.assertEqual(reloaded_bgi.stall_timeout_minutes, 0)

    def test_upsert_catalog_task_preserves_user_timeout_stall_and_empty_post_kill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hub"
            root.mkdir()
            storage = ConfigStorage(root / "config")
            mgr = TaskManager(storage, AppSettings(), project_root=root)

            existing = mgr.add_task(
                TaskConfig(
                    name="BetterGI",
                    game="原神",
                    tool_type="exe",
                    executable_path="tools/bettergi/BetterGI.exe",
                    arguments="--startOneDragon",
                    working_dir="tools/bettergi",
                    timeout_minutes=60,
                    stall_timeout_minutes=0,
                    post_kill_processes="",
                    catalog_id="bettergi",
                )
            )

            bgi_tool = CATALOG_BY_ID["bettergi"]
            updated = mgr.upsert_catalog_task(
                TaskConfig(
                    name=bgi_tool.name,
                    game=bgi_tool.game,
                    tool_type="exe",
                    executable_path="tools/bettergi/BetterGI.exe",
                    arguments=bgi_tool.default_arguments,
                    working_dir="tools/bettergi",
                    timeout_minutes=40,
                    stall_timeout_minutes=bgi_tool.default_stall_timeout_minutes,
                    post_kill_processes=bgi_tool.default_post_kill_processes,
                    catalog_id="bettergi",
                    launch_modes=[m.to_dict() for m in bgi_tool.launch_modes],
                    selected_mode=bgi_tool.default_mode,
                )
            )
            self.assertEqual(updated.id, existing.id)
            self.assertEqual(updated.timeout_minutes, 60)
            self.assertEqual(updated.stall_timeout_minutes, 0)
            self.assertEqual(updated.post_kill_processes, "")


if __name__ == "__main__":
    unittest.main()
