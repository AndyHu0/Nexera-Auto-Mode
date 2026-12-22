"""多電腦隨身攜帶支援：按電腦名稱記住本機遊戲路徑，並支援一鍵自動掃描新電腦的遊戲主程式。"""

from __future__ import annotations

import ctypes
import json
import logging
import os
from pathlib import Path
import socket
import string
import threading
from typing import Any, Optional

from src.core.config_adapters import BaseConfigAdapter, build_all_adapters
from src.storage import write_text_atomic

logger = logging.getLogger(__name__)


# tool_id -> (adapter 中對應的遊戲路徑欄位 key, 主程式檔名候補, 常見安裝相對資料夾)
GAME_DETECT_SPECS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "bettergi": (
        "GenshinStartConfig.InstallPath",
        ("YuanShen.exe", "GenshinImpact.exe"),
        (
            "Genshin Impact/Genshin Impact game",
            "HoYoPlay/games/Genshin Impact game",
            "Genshin Impact game",
            "Genshin Impact",
        ),
    ),
    "march7th": (
        "game_path",
        ("StarRail.exe",),
        (
            "Star Rail/Games",
            "Star Rail/Game",
            "HoYoPlay/games/Star Rail Games",
            "Star Rail Games",
            "Star Rail",
        ),
    ),
    "zzz_onedragon": (
        "game_path",
        ("ZenlessZoneZero.exe",),
        (
            "ZenlessZoneZero Game",
            "HoYoPlay/games/ZenlessZoneZero Game",
            "ZenlessZoneZero",
        ),
    ),
    "ok_ww": (
        "pc_full_path",
        ("Wuthering Waves.exe", "Client-Win64-Shipping.exe"),
        (
            "Wuthering Waves/Wuthering Waves Game",
            "Wuthering Waves Game",
            "Wuthering Waves",
        ),
    ),
    "ok_nte": (
        "pc_full_path",
        ("NTE.exe", "NevernessToEverness.exe", "HTGame.exe"),
        (
            "NTE",
            "Neverness to Everness",
            "NevernessToEverness",
            "異環",
            "异环",
        ),
    ),
}


def get_machine_id() -> str:
    """回傳目前電腦識別名稱（用於多台電腦隨身碟切換時區分各自的遊戲安裝路徑）。"""
    name = (os.environ.get("COMPUTERNAME") or socket.gethostname() or "default").strip()
    return name or "default"


def _list_windows_drives() -> list[Path]:
    if os.name != "nt":
        return []
    drives: list[Path] = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if bitmask & (1 << idx):
                root = f"{letter}:\\"
                # 僅掃描本機硬碟 (3) 與外接硬碟/隨身碟 (2)，略過光碟與網路磁碟避免卡頓
                dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
                if dtype in (2, 3):
                    drives.append(Path(root))
    except Exception:
        for letter in ("C", "D", "E", "F"):
            p = Path(f"{letter}:\\")
            if p.exists():
                drives.append(p)
    return drives


def _collect_registry_install_dirs() -> list[Path]:
    """從 Windows 登錄檔讀取常見遊戲與啟動器安裝路徑（如 HoYoPlay / 庫洛等）。"""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []

    dirs: list[Path] = []
    seen: set[str] = set()
    reg_paths = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    keywords = ("genshin", "yuanshen", "star rail", "starrail", "zenless", "hoyoplay", "wuthering", "kuro", "nte", "everness", "endfield")

    for hive, subkey in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as item:
                            display_name = ""
                            install_loc = ""
                            try:
                                display_name = str(winreg.QueryValueEx(item, "DisplayName")[0])
                            except OSError:
                                pass
                            try:
                                install_loc = str(winreg.QueryValueEx(item, "InstallLocation")[0])
                            except OSError:
                                pass
                            combined = f"{name} {display_name} {install_loc}".lower()
                            if install_loc and any(k in combined for k in keywords):
                                p = Path(install_loc.strip().strip('"'))
                                key_str = str(p).lower()
                                if p.is_dir() and key_str not in seen:
                                    seen.add(key_str)
                                    dirs.append(p)
                    except OSError:
                        continue
        except OSError:
            continue
    return dirs


def _search_exe_in_dir(base: Path, exe_names: tuple[str, ...], max_depth: int = 3) -> Optional[Path]:
    if not base.is_dir():
        return None
    lower_targets = {e.lower(): idx for idx, e in enumerate(exe_names)}
    found: list[tuple[int, int, Path]] = []
    for root, dirs, files in os.walk(base):
        depth = len(Path(root).relative_to(base).parts)
        if depth > max_depth:
            dirs[:] = []
            continue
        # 避開大型無關資料夾以加快掃描速度
        dirs[:] = [d for d in dirs if d.lower() not in {"_data", "logs", "webcaches", "temp", "cache", "crashreport"}]
        for f in files:
            low = f.lower()
            if low in lower_targets:
                found.append((lower_targets[low], depth, Path(root) / f))
    if not found:
        return None
    found.sort(key=lambda item: (item[0], item[1]))
    return found[0][2]


def detect_local_game_exes(extra_roots: Optional[list[Path]] = None) -> dict[str, str]:
    """快速掃描目前電腦的常見遊戲安裝路徑與登錄檔，回傳 {tool_id: exe_abs_path}。"""
    discovered: dict[str, str] = {}
    drives = _list_windows_drives()
    reg_dirs = _collect_registry_install_dirs()

    base_parents: list[Path] = []
    if extra_roots:
        base_parents.extend(extra_roots)
    for d in drives:
        base_parents.append(d)
        for sub in ("Games", "Game", "Program Files", "Program Files (x86)", "HoYoPlay", "HoYoPlay/games"):
            cand = d / sub
            if cand.is_dir():
                base_parents.append(cand)

    for tool_id, (_field_key, exe_names, common_subpaths) in GAME_DETECT_SPECS.items():
        match: Optional[Path] = None

        # 1) 優先檢查登錄檔定位到的目錄
        for rdir in reg_dirs:
            match = _search_exe_in_dir(rdir, exe_names, max_depth=3)
            if match:
                break

        # 2) 檢查各磁碟常見遊戲資料夾
        if match is None:
            for parent in base_parents:
                for rel in common_subpaths:
                    cand_dir = parent / rel
                    if cand_dir.is_dir():
                        match = _search_exe_in_dir(cand_dir, exe_names, max_depth=2)
                        if match:
                            break
                if match:
                    break

        if match is not None:
            discovered[tool_id] = str(match)

    return discovered


class MachineProfileManager:
    """管理 config/machine_profiles.json：依電腦名稱自動記憶並切換各工具的本機遊戲路徑。"""

    def __init__(self, config_dir: Path, project_root: Path) -> None:
        self.config_dir = Path(config_dir)
        self.project_root = Path(project_root).resolve()
        self.profile_path = self.config_dir / "machine_profiles.json"
        self.machine_id = get_machine_id()
        self._lock = threading.RLock()

    def _read_all(self) -> dict[str, dict[str, str]]:
        with self._lock:
            if not self.profile_path.is_file():
                return {}
            try:
                raw = json.loads(self.profile_path.read_text(encoding="utf-8-sig"))
                machines = raw.get("machines", {}) if isinstance(raw, dict) else {}
                if not isinstance(machines, dict):
                    return {}
                return {
                    str(k): {str(tk): str(tv) for tk, tv in v.items()}
                    for k, v in machines.items()
                    if isinstance(v, dict)
                }
            except Exception:
                return {}

    def _write_all(self, machines: dict[str, dict[str, str]]) -> None:
        with self._lock:
            payload = {"machines": machines}
            write_text_atomic(self.profile_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def get_machine_paths(self, machine_id: Optional[str] = None) -> dict[str, str]:
        mid = machine_id or self.machine_id
        with self._lock:
            return dict(self._read_all().get(mid, {}))

    def record_tool_path(self, tool_id: str, exe_path: str, machine_id: Optional[str] = None) -> None:
        """在使用者儲存設定時同步記住「目前這台電腦」的遊戲路徑。"""
        if tool_id not in GAME_DETECT_SPECS:
            return
        cleaned = (exe_path or "").strip()
        if not cleaned:
            return
        mid = machine_id or self.machine_id
        with self._lock:
            data = self._read_all()
            data.setdefault(mid, {})[tool_id] = cleaned
            self._write_all(data)

    def snapshot_existing_adapter_paths(self, machine_id: Optional[str] = None) -> dict[str, str]:
        """從已初始化的工具設定檔抓取當前本機存在的遊戲路徑並存檔。"""
        mid = machine_id or self.machine_id
        with self._lock:
            data = self._read_all()
            machine_map = data.setdefault(mid, {})
            adapters: dict[str, BaseConfigAdapter] = {a.tool_id: a for a in build_all_adapters(self.project_root)}
            changed = False

            for tool_id, (field_key, _, _) in GAME_DETECT_SPECS.items():
                if tool_id in machine_map:
                    continue
                adapter = adapters.get(tool_id)
                if adapter is None:
                    continue
                loaded = adapter.load()
                if not loaded.initialized:
                    continue
                for f in loaded.fields:
                    if f.key == field_key and isinstance(f.value, str) and f.value.strip():
                        if Path(f.value.strip()).is_file():
                            machine_map[tool_id] = f.value.strip()
                            changed = True
                        break

            if changed:
                self._write_all(data)
            return dict(machine_map)

    def apply_current_machine_profile(self, machine_id: Optional[str] = None) -> list[str]:
        """啟動時自動套用這台電腦先前記憶的遊戲路徑至各工具設定檔（不破壞其他電腦的紀錄）。"""
        mid = machine_id or self.machine_id
        saved_map = self.get_machine_paths(mid)
        if not saved_map:
            # 第一次在這台電腦啟動時，順手把目前工具中本機有效的路徑記下來
            self.snapshot_existing_adapter_paths(mid)
            return []

        adapters: dict[str, BaseConfigAdapter] = {a.tool_id: a for a in build_all_adapters(self.project_root)}
        applied: list[str] = []

        for tool_id, target_path in saved_map.items():
            if tool_id not in GAME_DETECT_SPECS or not target_path:
                continue
            if not Path(target_path).is_file():
                continue
            field_key = GAME_DETECT_SPECS[tool_id][0]
            adapter = adapters.get(tool_id)
            if adapter is None:
                continue
            loaded = adapter.load()
            if not loaded.initialized:
                continue
            current_val = next((str(f.value) for f in loaded.fields if f.key == field_key), "")
            if current_val.strip() != target_path.strip():
                try:
                    adapter.save({field_key: target_path})
                    applied.append(tool_id)
                except Exception:
                    continue
        return applied

    def auto_detect_and_apply(
        self,
        overwrite_existing: bool = False,
        extra_roots: Optional[list[Path]] = None,
        machine_id: Optional[str] = None,
    ) -> dict[str, str]:
        """掃描這台電腦的遊戲路徑，記憶到目前電腦 Profile 並無損寫入各已初始化工具設定檔。"""
        mid = machine_id or self.machine_id
        detected = detect_local_game_exes(extra_roots=extra_roots)
        if not detected:
            return {}

        with self._lock:
            data = self._read_all()
            machine_map = data.setdefault(mid, {})
            adapters: dict[str, BaseConfigAdapter] = {a.tool_id: a for a in build_all_adapters(self.project_root)}
            updated: dict[str, str] = {}

            for tool_id, exe_path in detected.items():
                field_key = GAME_DETECT_SPECS[tool_id][0]
                adapter = adapters.get(tool_id)
                if adapter is None:
                    continue
                loaded = adapter.load()
                if not loaded.initialized:
                    machine_map[tool_id] = exe_path
                    updated[tool_id] = exe_path
                    continue
                current_val = next((str(f.value) for f in loaded.fields if f.key == field_key), "").strip()
                if overwrite_existing or not current_val or not Path(current_val).is_file():
                    try:
                        adapter.save({field_key: exe_path})
                    except Exception as exc:
                        logger.warning("套用 %s 的本機遊戲路徑失敗：%s", tool_id, exc)
                    machine_map[tool_id] = exe_path
                    updated[tool_id] = exe_path
                elif not machine_map.get(tool_id):
                    machine_map[tool_id] = current_val

            self._write_all(data)
            return updated
