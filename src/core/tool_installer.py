"""開源工具下載、.zip/.7z 解壓、安全保留設定升級與本機收納引擎。"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import urllib.error
import urllib.request
import zipfile

from src.catalog import CatalogTool
from src.core.config_adapters import _read_yaml_kv, _update_yaml_kv_lossless, _write_text_atomic
from src.core.task_manager import TaskManager
from src.models import TaskConfig, now_str, to_portable_path


META_FILENAME = ".installed_meta.json"
DOWNLOADABLE_EXTS = (".zip", ".7z", ".exe")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size_bytes: int

    @property
    def size_label(self) -> str:
        if self.size_bytes <= 0:
            return "未知大小"
        mb = self.size_bytes / (1024 * 1024)
        if mb >= 1:
            return f"{mb:.1f} MB"
        return f"{self.size_bytes / 1024:.0f} KB"

    @property
    def display_label(self) -> str:
        return f"{self.name} ({self.size_label})"


@dataclass(frozen=True)
class ReleaseInfo:
    repo: str
    tag_name: str
    name: str
    published_at: str
    html_url: str
    prerelease: bool
    assets: tuple[ReleaseAsset, ...]


@dataclass(frozen=True)
class InstalledMeta:
    tool_id: str
    version: str
    installed_at: str
    asset_name: str
    executable_rel: str
    source: str = "github"  # "github" | "local"


class CancelledError(RuntimeError):
    """使用者手動取消下載或安裝。"""


def _github_get_json(url: str, timeout: float = 15.0) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Nexora",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def _parse_release_dict(repo: str, data: dict) -> ReleaseInfo:
    assets: list[ReleaseAsset] = []
    for item in data.get("assets", []) or []:
        name = str(item.get("name", ""))
        url = str(item.get("browser_download_url", ""))
        size = int(item.get("size", 0) or 0)
        low = name.lower()
        if not name or not url:
            continue
        if not any(low.endswith(ext) for ext in DOWNLOADABLE_EXTS):
            continue
        if any(skip in low for skip in (".sha256", ".sig", ".asc", ".blockmap")):
            continue
        assets.append(ReleaseAsset(name=name, download_url=url, size_bytes=size))

    return ReleaseInfo(
        repo=repo,
        tag_name=str(data.get("tag_name") or data.get("name") or "unknown"),
        name=str(data.get("name") or data.get("tag_name") or ""),
        published_at=str(data.get("published_at") or "")[:10],
        html_url=str(data.get("html_url") or f"https://github.com/{repo}/releases"),
        prerelease=bool(data.get("prerelease", False)),
        assets=tuple(assets),
    )


def fetch_latest_release(repo: str, timeout: float = 15.0) -> ReleaseInfo:
    """查詢 GitHub 最新正式 Release；若該倉庫僅有 Pre-release 則自動退回最新列表。"""
    latest_url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        data = _github_get_json(latest_url, timeout=timeout)
        if isinstance(data, dict):
            info = _parse_release_dict(repo, data)
            if info.assets:
                return info
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            if exc.code == 403:
                raise RuntimeError("GitHub API 請求次數達每小時上限（60次），請稍後再試。") from exc
            raise RuntimeError(f"查詢 GitHub Release 失敗（HTTP {exc.code}）。") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"無法連線至 GitHub：{exc.reason}") from exc

    # 退回查詢最近 5 筆 Release（含 pre-release）
    list_url = f"https://api.github.com/repos/{repo}/releases?per_page=5"
    try:
        items = _github_get_json(list_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError("GitHub API 請求次數達每小時上限，請稍後再試。") from exc
        raise RuntimeError(f"查詢 GitHub Release 列表失敗（HTTP {exc.code}）。") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"無法連線至 GitHub：{exc.reason}") from exc

    if isinstance(items, list):
        for entry in items:
            if isinstance(entry, dict):
                info = _parse_release_dict(repo, entry)
                if info.assets:
                    return info
        if items and isinstance(items[0], dict):
            return _parse_release_dict(repo, items[0])

    raise RuntimeError(f"倉庫 {repo} 目前找不到可下載的 Release 版本。")


def filter_and_sort_assets(tool: CatalogTool, assets: tuple[ReleaseAsset, ...]) -> list[ReleaseAsset]:
    """依工具預設規則篩選並排序最推薦的 Windows 資產。"""
    usable = [
        a
        for a in assets
        if not any(fnmatch.fnmatch(a.name.lower(), pat.lower()) for pat in tool.exclude_patterns)
    ]
    if not usable:
        usable = list(assets)

    def _score(asset: ReleaseAsset) -> tuple[int, str]:
        low = asset.name.lower()
        for idx, pat in enumerate(tool.asset_patterns):
            if fnmatch.fnmatch(low, pat.lower()):
                return (idx, low)
        return (len(tool.asset_patterns) + 1, low)

    usable.sort(key=_score)
    return usable


def apply_github_proxy(url: str, proxy_prefix: str) -> str:
    prefix = (proxy_prefix or "").strip()
    if not prefix:
        return url
    if not prefix.endswith("/"):
        prefix += "/"
    return f"{prefix}{url}"


_REPARSE_POINT_ATTR = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT（symlink／junction）


def _validate_member_names(names: list[str], dest_dir: Path) -> None:
    """解壓前驗證所有條目名稱，拒絕絕對路徑、磁碟機代號與 .. 越界（含名稱相似的同層目錄）。"""
    dest_resolved = dest_dir.resolve()
    for raw in names:
        name = raw.replace("\\", "/")
        if not name:
            continue
        if name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
            raise RuntimeError(f"壓縮檔包含不安全路徑：{raw}")
        try:
            target = (dest_resolved / name).resolve()
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"壓縮檔包含無法解析的路徑：{raw}") from exc
        if target != dest_resolved and not target.is_relative_to(dest_resolved):
            raise RuntimeError(f"壓縮檔包含不安全路徑：{raw}")


def _reject_links(dest_dir: Path) -> None:
    """解壓後檢查是否含 symlink／junction，避免後續複製或刪除時被導向目錄外。"""
    for root, dirs, files in os.walk(dest_dir):
        for name in (*dirs, *files):
            path = Path(root) / name
            try:
                attrs = getattr(path.lstat(), "st_file_attributes", 0)
            except OSError:
                continue
            if path.is_symlink() or attrs & _REPARSE_POINT_ATTR:
                raise RuntimeError(f"壓縮檔包含連結檔，已拒絕安裝：{path.relative_to(dest_dir)}")


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> None:
    with zipfile.ZipFile(archive_path, "r") as zf:
        _validate_member_names([m.filename for m in zf.infolist()], dest_dir)
        zf.extractall(dest_dir)


def _list_7z_names(seven_z: str, archive_path: Path, creationflags: int) -> list[str]:
    """以 `7z l -slt` 列出壓縮檔內所有條目路徑（供解壓前驗證）。"""
    res = subprocess.run(
        [seven_z, "l", "-slt", "-sccUTF-8", str(archive_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        check=False,
    )
    if res.returncode != 0:
        err_out = (res.stderr or res.stdout or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"列出條目失敗({res.returncode}): {err_out[:180]}")
    names: list[str] = []
    in_entries = False
    for line in res.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("----------"):
            in_entries = True
            continue
        if in_entries and line.startswith("Path = "):
            names.append(line[len("Path = "):])
    return names


def _list_tar_names(tar_exe: str, archive_path: Path, creationflags: int) -> list[str]:
    res = subprocess.run(
        [tar_exe, "-tf", str(archive_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        check=False,
    )
    if res.returncode != 0:
        err_out = (res.stderr or res.stdout or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"列出條目失敗({res.returncode}): {err_out[:180]}")
    return [ln for ln in res.stdout.decode("utf-8", errors="replace").splitlines() if ln]


def find_bundled_7z_binary() -> Optional[str]:
    """尋找內建或系統安裝的 7-Zip 命令列執行檔（支援 BCJ2 與所有 7z 濾鏡）。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "vendor" / "7zr.exe")
        candidates.append(Path(meipass) / "7zr.exe")

    # 原始碼模式或 .exe 同目錄下的 vendor/7zr.exe
    candidates.append(Path(__file__).resolve().parents[2] / "vendor" / "7zr.exe")
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "vendor" / "7zr.exe")

    for cand in candidates:
        if cand.is_file():
            return str(cand)

    for cmd in ("7zr", "7z", "7za"):
        found = shutil.which(cmd)
        if found:
            return found

    for sys_path in (
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
    ):
        if sys_path.is_file():
            return str(sys_path)
    return None


def _extract_7z(archive_path: Path, dest_dir: Path) -> None:
    """優先使用內建官方 7zr.exe（完整支援 BCJ2 與高速解壓），再依序回退至 py7zr 與系統 tar。"""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    errors: list[str] = []

    seven_z = find_bundled_7z_binary()
    if seven_z:
        try:
            _validate_member_names(_list_7z_names(seven_z, archive_path, creationflags), dest_dir)
        except RuntimeError as exc:
            if "不安全路徑" in str(exc) or "無法解析" in str(exc):
                raise
            errors.append(f"7z: {exc}")
        else:
            res = subprocess.run(
                [seven_z, "x", str(archive_path), f"-o{dest_dir}", "-y", "-bso0", "-bsp0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
                check=False,
            )
            if res.returncode == 0:
                return
            err_out = (res.stderr or res.stdout or b"").decode("utf-8", errors="replace").strip()
            errors.append(f"7z({res.returncode}): {err_out[:180]}")

    # 回退 1：純 Python py7zr
    try:
        import py7zr

        with py7zr.SevenZipFile(archive_path, mode="r") as zf:
            _validate_member_names(list(zf.getnames()), dest_dir)
            zf.extractall(path=dest_dir)
        return
    except RuntimeError:
        raise
    except Exception as exc:
        errors.append(f"py7zr: {exc}")

    # 回退 2：Windows 10/11 內建 tar.exe
    tar_exe = shutil.which("tar")
    if tar_exe:
        try:
            _validate_member_names(_list_tar_names(tar_exe, archive_path, creationflags), dest_dir)
        except RuntimeError as exc:
            if "不安全路徑" in str(exc) or "無法解析" in str(exc):
                raise
            errors.append(f"tar: {exc}")
        else:
            res = subprocess.run(
                [tar_exe, "-xf", str(archive_path), "-C", str(dest_dir)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
                check=False,
            )
            if res.returncode == 0:
                return
            err_out = (res.stderr or res.stdout or b"").decode("utf-8", errors="replace").strip()
            errors.append(f"tar({res.returncode}): {err_out[:180]}")

    raise RuntimeError(f"無法解壓 .7z 壓縮檔（{'；'.join(errors)}）。")


def extract_archive(archive_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = archive_path.suffix.lower()
    if suffix == ".zip":
        _safe_extract_zip(archive_path, dest_dir)
    elif suffix == ".7z":
        _extract_7z(archive_path, dest_dir)
    elif suffix == ".exe":
        shutil.copy2(archive_path, dest_dir / archive_path.name)
        return
    else:
        raise RuntimeError(f"不支援的檔案格式：{archive_path.name}")
    _reject_links(dest_dir)


def flatten_single_root_dir(dest_dir: Path) -> None:
    """若壓縮檔解壓後只有單一層子資料夾（如 BetterGI/BetterGI.exe），將其攤平提升一層。"""
    entries = [p for p in dest_dir.iterdir() if p.name != META_FILENAME]
    if len(entries) == 1 and entries[0].is_dir():
        nested = entries[0]
        # 避免子資料夾與內部同名衝突，先改暫存名
        temp_nested = dest_dir / f"__flatten_{int(time.time() * 1000)}"
        nested.rename(temp_nested)
        for item in temp_nested.iterdir():
            shutil.move(str(item), str(dest_dir / item.name))
        temp_nested.rmdir()


def find_executable(install_dir: Path, candidates: tuple[str, ...]) -> Optional[Path]:
    """在安裝目錄（優先根層，次之深度 2）自動定位主執行檔（支援 .exe / .cmd / .bat）。"""
    if not install_dir.is_dir():
        return None

    all_launchers: list[tuple[int, int, Path]] = []
    for root, dirs, files in os.walk(install_dir):
        rel_parts = Path(root).relative_to(install_dir).parts
        depth = len(rel_parts)
        if depth > 2:
            dirs[:] = []
            continue
        for fname in files:
            low = fname.lower()
            if low.endswith(".exe"):
                all_launchers.append((depth, 0, Path(root) / fname))
            elif low.endswith((".cmd", ".bat")):
                all_launchers.append((depth, 1, Path(root) / fname))

    all_launchers.sort(key=lambda triple: (triple[0], triple[1], triple[2].name.lower()))

    for pattern in candidates:
        low_pat = pattern.lower()
        for _, _, path in all_launchers:
            if fnmatch.fnmatch(path.name.lower(), low_pat):
                return path

    # 若無完全符合候補，排除常見非主程式（uninstall / updater / crash）後回傳第一個
    for _, _, path in all_launchers:
        low = path.name.lower()
        if any(skip in low for skip in ("unins", "crash", "vc_redist", "dotnet")):
            continue
        return path
    return all_launchers[0][2] if all_launchers else None


class ToolInstaller:
    """負責管理 tools/ 目錄下的所有內建開源工具之安裝、升級與本機收納。"""

    def __init__(self, project_root: Path, task_manager: TaskManager) -> None:
        self.project_root = project_root.resolve()
        self.tools_dir = self.project_root / "tools"
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.task_manager = task_manager

    def tool_dir(self, tool_id: str) -> Path:
        return self.tools_dir / tool_id

    def get_installed_meta(self, tool_id: str) -> Optional[InstalledMeta]:
        meta_path = self.tool_dir(tool_id) / META_FILENAME
        if not meta_path.exists():
            return None
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return InstalledMeta(
                tool_id=str(data.get("tool_id", tool_id)),
                version=str(data.get("version", "已安裝")),
                installed_at=str(data.get("installed_at", "")),
                asset_name=str(data.get("asset_name", "")),
                executable_rel=str(data.get("executable_rel", "")),
                source=str(data.get("source", "github")),
            )
        except Exception:
            return None

    def _write_installed_meta(self, install_dir: Path, meta: InstalledMeta) -> None:
        payload = {
            "tool_id": meta.tool_id,
            "version": meta.version,
            "installed_at": meta.installed_at,
            "asset_name": meta.asset_name,
            "executable_rel": meta.executable_rel,
            "source": meta.source,
        }
        (install_dir / META_FILENAME).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _backup_preserved(self, install_dir: Path, preserve_paths: tuple[str, ...], backup_dir: Path) -> list[str]:
        backed_up: list[str] = []
        if not install_dir.exists():
            return backed_up
        for rel in preserve_paths:
            src = install_dir / rel
            if not src.exists():
                continue
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
            backed_up.append(rel)
        return backed_up

    def _restore_preserved(self, backup_dir: Path, install_dir: Path, backed_up: list[str]) -> None:
        for rel in backed_up:
            src = backup_dir / rel
            dst = install_dir / rel
            if not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)

    def _download_file(
        self,
        url: str,
        dest_file: Path,
        on_progress: Callable[[str, float], None],
        cancel_event: threading.Event,
    ) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": "Nexora"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            start_t = time.monotonic()
            chunk_size = 128 * 1024

            with open(dest_file, "wb") as fp:
                while True:
                    if cancel_event.is_set():
                        raise CancelledError("已取消下載。")
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    fp.write(chunk)
                    downloaded += len(chunk)
                    elapsed = max(0.05, time.monotonic() - start_t)
                    speed_mb = (downloaded / (1024 * 1024)) / elapsed
                    dl_mb = downloaded / (1024 * 1024)
                    if total > 0:
                        total_mb = total / (1024 * 1024)
                        ratio = min(0.85, (downloaded / total) * 0.85)
                        pct = (downloaded / total) * 100
                        on_progress(
                            f"下載中 {dl_mb:.1f} / {total_mb:.1f} MB ({pct:.0f}%) · {speed_mb:.1f} MB/s",
                            ratio,
                        )
                    else:
                        on_progress(f"下載中 {dl_mb:.1f} MB · {speed_mb:.1f} MB/s", 0.4)

    def _detect_embedded_pyappify(self, install_dir: Path) -> Optional[tuple[Path, Path, Path]]:
        """偵測 ok-ww 等 pyappify 內嵌 Python 結構 (python.exe + working/main.py)，避免 .cmd 秒退。"""
        apps_dir = install_dir / "data" / "apps"
        if not apps_dir.is_dir():
            return None
        for app_sub in apps_dir.iterdir():
            if not app_sub.is_dir():
                continue
            py_exe = app_sub / "python" / "python.exe"
            main_py = app_sub / "working" / "main.py"
            if py_exe.is_file() and main_py.is_file():
                return main_py, py_exe, main_py.parent
        return None

    def _apply_post_install_defaults(self, tool: CatalogTool, install_dir: Path) -> None:
        """針對特定開源工具套用無損的無人值守退出預設（僅在原設定為預設無動作時調整）。"""
        if tool.id != "march7th":
            return
        cfg_path = install_dir / "userdata" / "config.yaml"
        if not cfg_path.is_file():
            return
        try:
            raw = cfg_path.read_text(encoding="utf-8", errors="replace")
            kv = _read_yaml_kv(raw)
            updates: dict[str, object] = {}
            if str(kv.get("after_finish", "None")).strip() in {"", "None"}:
                updates["after_finish"] = "Exit"
            if kv.get("exit_app_after_success") is not True:
                updates["exit_app_after_success"] = True
            if kv.get("pause_after_success") is not False:
                updates["pause_after_success"] = False
            if kv.get("exit_after_failure") is not True:
                updates["exit_after_failure"] = True
            if updates:
                _write_text_atomic(cfg_path, _update_yaml_kv_lossless(raw, updates))
        except Exception:
            pass

    def _register_catalog_task(self, tool: CatalogTool, exe_path: Path, install_dir: Path) -> TaskConfig:
        self._apply_post_install_defaults(tool, install_dir)
        modes = [m.to_dict() for m in tool.launch_modes]
        embedded = self._detect_embedded_pyappify(install_dir)
        if embedded is not None and exe_path.suffix.lower() in {".cmd", ".bat"}:
            main_py, py_exe, work_dir = embedded
            task = TaskConfig(
                name=tool.name,
                game=tool.game,
                tool_type="python",
                executable_path=to_portable_path(str(main_py), self.project_root),
                arguments=tool.default_arguments,
                working_dir=to_portable_path(str(work_dir), self.project_root),
                python_interpreter=to_portable_path(str(py_exe), self.project_root),
                run_as_admin=tool.run_as_admin,
                log_watch_pattern=tool.log_watch_pattern,
                post_kill_processes=tool.default_post_kill_processes,
                notes=tool.notes,
                catalog_id=tool.id,
                launch_modes=modes,
                selected_mode=tool.default_mode,
            )
            return self.task_manager.upsert_catalog_task(task)

        suffix = exe_path.suffix.lower()
        tool_type = "bat" if suffix in {".cmd", ".bat"} else "exe"
        task = TaskConfig(
            name=tool.name,
            game=tool.game,
            tool_type=tool_type,
            executable_path=to_portable_path(str(exe_path), self.project_root),
            arguments=tool.default_arguments,
            working_dir=to_portable_path(str(exe_path.parent if exe_path.parent != install_dir else install_dir), self.project_root),
            run_as_admin=tool.run_as_admin,
            log_watch_pattern=tool.log_watch_pattern,
            post_kill_processes=tool.default_post_kill_processes,
            notes=tool.notes,
            catalog_id=tool.id,
            launch_modes=modes,
            selected_mode=tool.default_mode,
        )
        return self.task_manager.upsert_catalog_task(task)

    def install_from_release(
        self,
        tool: CatalogTool,
        release: ReleaseInfo,
        asset: ReleaseAsset,
        on_progress: Callable[[str, float], None],
        cancel_event: threading.Event,
        github_proxy: str = "",
    ) -> tuple[InstalledMeta, TaskConfig]:
        """從 GitHub Release 下載、解壓、保留舊設定並自動建立可攜式任務卡片。"""
        install_dir = self.tool_dir(tool.id)
        download_url = apply_github_proxy(asset.download_url, github_proxy)

        with tempfile.TemporaryDirectory(prefix=f"gsh_{tool.id}_") as tmp_str:
            tmp_dir = Path(tmp_str)
            archive_file = tmp_dir / asset.name
            staging_dir = tmp_dir / "staging"
            backup_dir = tmp_dir / "backup"

            on_progress(f"連線至 GitHub 準備下載 {asset.name}...", 0.02)
            self._download_file(download_url, archive_file, on_progress, cancel_event)

            if cancel_event.is_set():
                raise CancelledError("已取消安裝。")

            on_progress("正在解壓縮檔案（請稍候）...", 0.88)
            extract_archive(archive_file, staging_dir)
            flatten_single_root_dir(staging_dir)

            on_progress("正在部署至 tools/ 並保留既有設定...", 0.94)
            backed_up = self._backup_preserved(install_dir, tool.preserve_paths, backup_dir)

            if install_dir.exists():
                shutil.rmtree(install_dir)
            shutil.copytree(staging_dir, install_dir)

            if backed_up:
                self._restore_preserved(backup_dir, install_dir, backed_up)

            exe_path = find_executable(install_dir, tool.exe_candidates)
            if exe_path is None:
                raise RuntimeError(f"已完成解壓至 {install_dir}，但找不到可執行的 .exe 檔案，請至目錄手動確認。")

            exe_rel = to_portable_path(str(exe_path), self.project_root)
            meta = InstalledMeta(
                tool_id=tool.id,
                version=release.tag_name,
                installed_at=now_str(),
                asset_name=asset.name,
                executable_rel=exe_rel,
                source="github",
            )
            self._write_installed_meta(install_dir, meta)
            task = self._register_catalog_task(tool, exe_path, install_dir)

            on_progress(f"已安裝 {release.tag_name} 並建立任務卡片！", 1.0)
            return meta, task

    def import_local_folder(
        self,
        source_dir: Path,
        tool: Optional[CatalogTool] = None,
        custom_name: str = "",
        custom_game: str = "其他遊戲",
        on_progress: Optional[Callable[[str, float], None]] = None,
    ) -> tuple[InstalledMeta, TaskConfig]:
        """將電腦上既有的開源工具資料夾一鍵複製收納進 tools/，自動轉為可攜式相對路徑卡片。"""
        src = Path(source_dir).resolve()
        if not src.is_dir():
            raise RuntimeError(f"選擇的目錄不存在：{src}")

        tool_id = tool.id if tool is not None else f"local_{src.name.lower().replace(' ', '_')}"
        install_dir = self.tool_dir(tool_id)

        if src == install_dir.resolve():
            # 已經在目標目錄內，不需複製
            if on_progress:
                on_progress("工具已位於 tools/ 目錄內，正在建立卡片...", 0.8)
        else:
            if on_progress:
                on_progress(f"正在收納複製 {src.name} 至 tools/{tool_id}...", 0.2)
            if install_dir.exists():
                shutil.rmtree(install_dir)
            shutil.copytree(src, install_dir)

        candidates = tool.exe_candidates if tool is not None else ()
        exe_path = find_executable(install_dir, candidates)
        if exe_path is None:
            raise RuntimeError(f"已收納至 {install_dir}，但資料夾內找不到 .exe 檔案。")

        exe_rel = to_portable_path(str(exe_path), self.project_root)
        meta = InstalledMeta(
            tool_id=tool_id,
            version="本機收納",
            installed_at=now_str(),
            asset_name=src.name,
            executable_rel=exe_rel,
            source="local",
        )
        self._write_installed_meta(install_dir, meta)

        if tool is not None:
            task = self._register_catalog_task(tool, exe_path, install_dir)
        else:
            task = self.task_manager.upsert_catalog_task(
                TaskConfig(
                    name=custom_name.strip() or src.name,
                    game=custom_game.strip() or "其他遊戲",
                    tool_type="exe",
                    executable_path=exe_rel,
                    working_dir=to_portable_path(str(exe_path.parent), self.project_root),
                    catalog_id=tool_id,
                    notes=f"由本機目錄 {src.name} 收納至 tools/{tool_id}（可攜式相對路徑）。",
                )
            )

        if on_progress:
            on_progress("本機收納完成並已建立可攜式卡片！", 1.0)
        return meta, task
