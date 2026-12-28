"""開源工具下載、.zip/.7z 解壓、安全保留設定升級與本機收納引擎。"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import psutil

from src.catalog import CatalogTool
from src.core.config_adapters import _read_yaml_kv, _update_yaml_kv_lossless, _write_text_atomic
from src.core.process_runner import terminate_process_tree
from src.core.task_manager import TaskManager
from src.models import TaskConfig, now_str, to_portable_path


logger = logging.getLogger(__name__)

META_FILENAME = ".installed_meta.json"
# 安裝／升級的暫存區與舊版備份（與 tools/<id> 同磁碟，才能以 rename 原子切換）。
# 刻意使用不易與工具 ID 撞名的後綴。
STAGING_SUFFIX = ".nx-staging"
BACKUP_SUFFIX = ".nx-old"
# 解壓後體積約為壓縮檔的 2~3 倍，預留 3 倍；下載暫存檔另預留 1.2 倍。
_EXTRACT_SPACE_FACTOR = 3.0
_ARCHIVE_SPACE_FACTOR = 1.2
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DOWNLOADABLE_EXTS = (".zip", ".7z", ".exe")
_LIST_CMD_TIMEOUT_SEC = 60.0
_EXTRACT_CMD_TIMEOUT_SEC = 300.0


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size_bytes: int
    sha256: str = ""  # GitHub API 提供的 digest（小寫十六進位）；舊 Release 可能為空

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


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """限制 3xx 重導向協定：預設僅允許 https://，避免 HTTPS→HTTP 降級或導向 file://、ftp://。"""

    def __init__(self, allow_http: bool = False) -> None:
        super().__init__()
        self._allowed_schemes = {"https", "http"} if allow_http else {"https"}

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        scheme = urllib.parse.urlparse(resolved).scheme.lower()
        if scheme not in self._allowed_schemes:
            raise urllib.error.URLError(f"已拒絕不安全的重導向協定：{scheme or 'unknown'}://")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(req: urllib.request.Request, timeout: float, allow_http: bool = False):  # type: ignore[no-untyped-def]
    opener = urllib.request.build_opener(_SafeRedirectHandler(allow_http=allow_http))
    return opener.open(req, timeout=timeout)


def _github_get_json(url: str, timeout: float = 15.0) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Nexora",
        },
    )
    with _open_url(req, timeout=timeout, allow_http=False) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def _parse_digest(raw: object) -> str:
    """解析 GitHub 資產的 digest 欄位（格式 `sha256:<64 位十六進位>`），不合法或非 sha256 一律回傳空字串。"""
    text = str(raw or "").strip().lower()
    algo, _, value = text.partition(":")
    if algo == "sha256" and _SHA256_RE.match(value):
        return value
    return ""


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
        assets.append(
            ReleaseAsset(name=name, download_url=url, size_bytes=size, sha256=_parse_digest(item.get("digest")))
        )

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
    """把下載網址接到加速代理之後；代理必須是 http(s)，避免 file:// 等協定被拿來讀取本機檔案。"""
    prefix = (proxy_prefix or "").strip()
    if not prefix:
        return url
    parsed = urllib.parse.urlparse(prefix)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("GitHub 加速代理網址必須以 http:// 或 https:// 開頭，請至設定頁修正或清空。")
    if not prefix.endswith("/"):
        prefix += "/"
    return f"{prefix}{url}"


_VERSION_NUMBER_RE = re.compile(r"\d+(?:\.\d+)*")


def _version_tuple(text: str) -> Optional[tuple[int, ...]]:
    match = _VERSION_NUMBER_RE.search(text or "")
    if match is None:
        return None
    return tuple(int(part) for part in match.group().split("."))


def is_newer_version(remote: str, installed: str) -> bool:
    """遠端版本是否比已安裝版本新；無法解析數字時退回「字串不同即視為有更新」。"""
    remote_t, installed_t = _version_tuple(remote), _version_tuple(installed)
    if remote_t is None or installed_t is None:
        return remote.strip() != installed.strip()
    width = max(len(remote_t), len(installed_t))
    remote_p = remote_t + (0,) * (width - len(remote_t))
    installed_p = installed_t + (0,) * (width - len(installed_t))
    if remote_p != installed_p:
        return remote_p > installed_p
    # 數字相同時，僅在標記（如 -beta / 正式版）不同時才視為有更新
    return remote.strip().lower().lstrip("v") != installed.strip().lower().lstrip("v")


def _format_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def _rmtree_force(path: Path) -> None:
    """刪除目錄；遇到唯讀檔（Windows 常見）時先解除唯讀再重試。"""

    def _handler(func, target, _exc) -> None:  # type: ignore[no-untyped-def]
        os.chmod(target, 0o700)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handler)
    else:
        shutil.rmtree(path, onerror=_handler)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += os.path.getsize(os.path.join(root, fname))
            except OSError:
                continue
    return total


def _ensure_free_space(path: Path, need_bytes: int, what: str) -> None:
    """檢查 path 所在磁碟剩餘空間；無法取得磁碟資訊時不阻擋。"""
    if need_bytes <= 0:
        return
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        return
    if free < need_bytes:
        raise RuntimeError(
            f"磁碟空間不足：{what}所在磁碟剩餘 {_format_size(free)}，至少需要約 {_format_size(need_bytes)}。"
        )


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
        infos = zf.infolist()
        for info in infos:
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise RuntimeError(f"壓縮檔包含連結檔，已拒絕安裝：{info.filename}")
        _validate_member_names([m.filename for m in infos], dest_dir)
        zf.extractall(dest_dir)


def _run_cmd_cancellable(
    cmd: list[str],
    creationflags: int,
    timeout: float,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[int, bytes, bytes]:
    """執行外部指令（關閉 stdin 防止互動卡死），支援超時與 cancel_event 中止進程樹。"""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    def _drain(stream, bucket: list[bytes]) -> None:  # type: ignore[no-untyped-def]
        try:
            data = stream.read()
            if data:
                bucket.append(data)
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + timeout
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                terminate_process_tree(proc.pid)
                raise CancelledError("已取消解壓縮。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                terminate_process_tree(proc.pid)
                raise RuntimeError(f"指令執行逾時（超過 {int(timeout)} 秒）。")
            try:
                rc = proc.wait(timeout=min(0.15, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    return rc, b"".join(out_chunks), b"".join(err_chunks)


def _is_7z_link_entry(entry: dict[str, str]) -> bool:
    """從 `7z l -slt` 單一條目欄位判斷是否為符號連結、硬連結或 Windows 重解析點。"""
    if entry.get("Symbolic Link", "").strip() or entry.get("Hard Link", "").strip():
        return True
    if entry.get("Mode", "").strip().lower().startswith("l"):
        return True
    attrs = entry.get("Attributes", "").strip()
    if attrs:
        tokens = attrs.split()
        win_flags = tokens[0].rstrip("_")
        # Windows 屬性字元 L 表示 FILE_ATTRIBUTE_REPARSE_POINT（symlink / junction）
        if "L" in win_flags:
            return True
        for tok in tokens[1:]:
            if len(tok) >= 10 and tok[0] == "l":
                return True
    return False


def _list_7z_names(
    seven_z: str,
    archive_path: Path,
    creationflags: int,
    cancel_event: Optional[threading.Event] = None,
) -> list[str]:
    """以 `7z l -slt -p` 列出並預檢所有條目：解壓前即拒絕符號連結／硬連結與異常加密檔。"""
    rc, stdout, stderr = _run_cmd_cancellable(
        [seven_z, "l", "-slt", "-sccUTF-8", "-p", str(archive_path)],
        creationflags=creationflags,
        timeout=_LIST_CMD_TIMEOUT_SEC,
        cancel_event=cancel_event,
    )
    if rc != 0:
        err_out = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"列出條目失敗({rc}): {err_out[:180]}")

    names: list[str] = []
    in_entries = False
    current: dict[str, str] = {}

    def _flush_entry(entry: dict[str, str]) -> None:
        if not entry:
            return
        entry_path = entry.get("Path", "")
        if _is_7z_link_entry(entry):
            raise RuntimeError(f"壓縮檔包含連結檔，已拒絕安裝：{entry_path or '(unknown)'}")
        if entry_path:
            names.append(entry_path)

    for line in stdout.decode("utf-8", errors="replace").splitlines():
        if not in_entries:
            if line.startswith("----------"):
                in_entries = True
            continue
        if not line.strip():
            _flush_entry(current)
            current = {}
            continue
        if " = " in line:
            k, v = line.split(" = ", 1)
            current[k.strip()] = v
    _flush_entry(current)
    return names


def _list_tar_names(
    tar_exe: str,
    archive_path: Path,
    creationflags: int,
    cancel_event: Optional[threading.Event] = None,
) -> list[str]:
    """以 `tar -tvf` 預檢連結檔條目，再以 `tar -tf` 取得精確路徑清單。"""
    rc_v, out_v, err_v = _run_cmd_cancellable(
        [tar_exe, "-tvf", str(archive_path)],
        creationflags=creationflags,
        timeout=_LIST_CMD_TIMEOUT_SEC,
        cancel_event=cancel_event,
    )
    if rc_v != 0:
        err_out = (err_v or out_v or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"列出條目失敗({rc_v}): {err_out[:180]}")
    for line in out_v.decode("utf-8", errors="replace").splitlines():
        stripped = line.lstrip()
        if stripped and stripped[0] in ("l", "h"):
            raise RuntimeError(f"壓縮檔包含連結檔，已拒絕安裝：{stripped[:120]}")

    rc, stdout, stderr = _run_cmd_cancellable(
        [tar_exe, "-tf", str(archive_path)],
        creationflags=creationflags,
        timeout=_LIST_CMD_TIMEOUT_SEC,
        cancel_event=cancel_event,
    )
    if rc != 0:
        err_out = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"列出條目失敗({rc}): {err_out[:180]}")
    return [ln for ln in stdout.decode("utf-8", errors="replace").splitlines() if ln]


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


def _reset_dir(dest_dir: Path) -> None:
    """回退至下一個解壓引擎前清空半截解壓內容，避免殘留衝突。"""
    if dest_dir.exists():
        _rmtree_force(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)


def _is_security_rejection(exc: Exception) -> bool:
    msg = str(exc)
    return "不安全路徑" in msg or "無法解析" in msg or "連結檔" in msg


def _extract_7z(
    archive_path: Path,
    dest_dir: Path,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """優先使用內建官方 7zr.exe（完整支援 BCJ2 與高速解壓），再依序回退至 py7zr 與系統 tar。"""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    errors: list[str] = []

    seven_z = find_bundled_7z_binary()
    if seven_z:
        try:
            _validate_member_names(
                _list_7z_names(seven_z, archive_path, creationflags, cancel_event=cancel_event),
                dest_dir,
            )
        except CancelledError:
            raise
        except RuntimeError as exc:
            if _is_security_rejection(exc):
                raise
            errors.append(f"7z: {exc}")
        else:
            try:
                rc, stdout, stderr = _run_cmd_cancellable(
                    [seven_z, "x", str(archive_path), f"-o{dest_dir}", "-y", "-p", "-bso0", "-bsp0"],
                    creationflags=creationflags,
                    timeout=_EXTRACT_CMD_TIMEOUT_SEC,
                    cancel_event=cancel_event,
                )
            except CancelledError:
                raise
            except RuntimeError as exc:
                errors.append(f"7z: {exc}")
                _reset_dir(dest_dir)
            else:
                if rc == 0:
                    return
                err_out = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
                errors.append(f"7z({rc}): {err_out[:180]}")
                _reset_dir(dest_dir)

    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("已取消解壓縮。")

    # 回退 1：純 Python py7zr
    try:
        import py7zr

        with py7zr.SevenZipFile(archive_path, mode="r") as zf:
            for info in zf.list():
                if getattr(info, "is_symlink", False) or getattr(info, "is_junction", False):
                    raise RuntimeError(f"壓縮檔包含連結檔，已拒絕安裝：{info.filename}")
            _validate_member_names(list(zf.getnames()), dest_dir)
            zf.extractall(path=dest_dir)
        return
    except CancelledError:
        raise
    except RuntimeError as exc:
        if _is_security_rejection(exc):
            raise
        errors.append(f"py7zr: {exc}")
        _reset_dir(dest_dir)
    except Exception as exc:
        errors.append(f"py7zr: {exc}")
        _reset_dir(dest_dir)

    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("已取消解壓縮。")

    # 回退 2：Windows 10/11 內建 tar.exe
    tar_exe = shutil.which("tar")
    if tar_exe:
        try:
            _validate_member_names(
                _list_tar_names(tar_exe, archive_path, creationflags, cancel_event=cancel_event),
                dest_dir,
            )
        except CancelledError:
            raise
        except RuntimeError as exc:
            if _is_security_rejection(exc):
                raise
            errors.append(f"tar: {exc}")
        else:
            try:
                rc, stdout, stderr = _run_cmd_cancellable(
                    [tar_exe, "-xf", str(archive_path), "-C", str(dest_dir)],
                    creationflags=creationflags,
                    timeout=_EXTRACT_CMD_TIMEOUT_SEC,
                    cancel_event=cancel_event,
                )
            except CancelledError:
                raise
            except RuntimeError as exc:
                errors.append(f"tar: {exc}")
                _reset_dir(dest_dir)
            else:
                if rc == 0:
                    return
                err_out = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
                errors.append(f"tar({rc}): {err_out[:180]}")
                _reset_dir(dest_dir)

    raise RuntimeError(f"無法解壓 .7z 壓縮檔（{'；'.join(errors)}）。")


def extract_archive(
    archive_path: Path,
    dest_dir: Path,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = archive_path.suffix.lower()
    if suffix == ".zip":
        _safe_extract_zip(archive_path, dest_dir)
    elif suffix == ".7z":
        _extract_7z(archive_path, dest_dir, cancel_event=cancel_event)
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
        self._locks_guard = threading.Lock()
        self._tool_locks: dict[str, threading.Lock] = {}

    def _get_tool_lock(self, tool_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._tool_locks.get(tool_id)
            if lock is None:
                lock = threading.Lock()
                self._tool_locks[tool_id] = lock
            return lock

    def has_active_installs(self) -> bool:
        with self._locks_guard:
            locks = list(self._tool_locks.values())
        return any(lock.locked() for lock in locks)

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

    def _staging_path(self, tool_id: str) -> Path:
        return self.tools_dir / f"{tool_id}{STAGING_SUFFIX}"

    def _backup_path(self, tool_id: str) -> Path:
        return self.tools_dir / f"{tool_id}{BACKUP_SUFFIX}"

    def recover_interrupted_installs(self) -> list[str]:
        """啟動時清理或還原上次中斷的安裝：殘留的暫存區直接刪除；舊版備份若新版目錄已不存在則還原。"""
        notes: list[str] = []
        try:
            entries = list(self.tools_dir.iterdir())
        except OSError:
            return notes
        for path in entries:
            if not path.is_dir():
                continue
            name = path.name
            try:
                if name.endswith(STAGING_SUFFIX):
                    _rmtree_force(path)
                    notes.append(f"已清除未完成的安裝暫存區 {name}")
                elif name.endswith(BACKUP_SUFFIX):
                    target = self.tools_dir / name[: -len(BACKUP_SUFFIX)]
                    if target.exists():
                        _rmtree_force(path)
                        notes.append(f"已清除舊版備份 {name}")
                    else:
                        path.rename(target)
                        notes.append(f"上次升級中斷，已還原 {target.name} 的舊版")
            except OSError as exc:
                notes.append(f"清理 {name} 失敗：{exc}")
        return notes

    def is_tool_running(self, install_dir: Path, tool_id: Optional[str] = None) -> bool:
        """是否有執行檔位於 install_dir 之下的行程（或由 TaskManager 執行中的對應任務）仍在執行。"""
        try:
            root = install_dir.resolve()
        except OSError:
            return False
        if self.task_manager.is_dir_or_catalog_running(root, catalog_id=tool_id):
            return True
        if not root.exists():
            return False
        for proc in psutil.process_iter(["exe"]):
            try:
                exe = proc.info.get("exe")
                if exe and Path(exe).resolve().is_relative_to(root):
                    return True
            except (psutil.Error, OSError, ValueError):
                continue
        return False

    def _ensure_not_running(self, tool_name: str, install_dir: Path, tool_id: Optional[str] = None) -> None:
        if self.is_tool_running(install_dir, tool_id=tool_id):
            raise RuntimeError(f"「{tool_name}」目前仍在執行，請先停止或關閉它再升級（避免檔案被占用而損毀）。")

    def _copy_preserved(self, src_root: Path, dst_root: Path, preserve_paths: tuple[str, ...]) -> None:
        """把舊版目錄中需保留的使用者資料複製到新版暫存區（覆蓋新版同名檔）。"""
        if not src_root.exists():
            return
        for rel in preserve_paths:
            src = src_root / rel
            if not src.exists():
                continue
            dst = dst_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)

    def _swap_into_place(self, tool_id: str, install_dir: Path, staging_dir: Path) -> Optional[Path]:
        """原子切換：舊版 → .nx-old、暫存區 → 正式目錄。失敗時還原舊版。回傳舊版備份路徑（無舊版則為 None）。"""
        backup_dir = self._backup_path(tool_id)
        if backup_dir.exists():
            try:
                _rmtree_force(backup_dir)
            except OSError as exc:
                raise RuntimeError(f"無法清除上次殘留的備份 {backup_dir.name}：{exc}") from exc

        moved_old = False
        if install_dir.exists():
            try:
                install_dir.rename(backup_dir)
                moved_old = True
            except OSError as exc:
                raise RuntimeError(
                    f"無法替換舊版目錄（可能有檔案被占用，請先關閉該工具）：{exc}"
                ) from exc
        try:
            staging_dir.rename(install_dir)
        except OSError as exc:
            if moved_old:
                try:
                    backup_dir.rename(install_dir)
                except OSError:
                    pass  # 下次啟動時由 recover_interrupted_installs 還原
            raise RuntimeError(f"部署新版失敗，已保留舊版：{exc}") from exc
        return backup_dir if moved_old else None

    def _rollback_swap(self, install_dir: Path, backup_dir: Optional[Path]) -> None:
        """切換後的後續步驟失敗時，丟棄新版並還原舊版。"""
        try:
            if install_dir.exists():
                _rmtree_force(install_dir)
            if backup_dir is not None and backup_dir.exists():
                backup_dir.rename(install_dir)
        except OSError:
            pass  # 下次啟動時由 recover_interrupted_installs 還原

    @staticmethod
    def _discard_backup(backup_dir: Optional[Path]) -> None:
        if backup_dir is None or not backup_dir.exists():
            return
        try:
            _rmtree_force(backup_dir)
        except OSError:
            pass  # 被占用時留待下次啟動清理

    def _download_file(
        self,
        url: str,
        dest_file: Path,
        on_progress: Callable[[str, float], None],
        cancel_event: threading.Event,
    ) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": "Nexora"})
        allow_http = url.strip().lower().startswith("http://")
        with _open_url(req, timeout=30, allow_http=allow_http) as resp:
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

            if total > 0 and downloaded != total:
                raise RuntimeError(
                    f"下載檔案不完整（預期 {total} 位元組，實際僅收到 {downloaded} 位元組），已中止安裝。"
                )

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
        except Exception as exc:
            logger.warning("套用 %s 的無人值守預設設定失敗：%s", tool.id, exc)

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
                stall_timeout_minutes=tool.default_stall_timeout_minutes,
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
            stall_timeout_minutes=tool.default_stall_timeout_minutes,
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
        """從 GitHub Release 下載、驗證、解壓至同磁碟暫存區，通過檢查後才原子切換並保留既有設定。

        任何一步失敗，既有的舊版目錄都維持原樣。
        """
        install_dir = self.tool_dir(tool.id)
        # 僅提供 .exe 的 Release（如 ok-end-field 的 *-setup-*.exe）是安裝程式，不是可攜式程式；
        # 直接複製會把安裝程式當成主程式註冊，因此在下載前就明確拒絕，既有安裝不受影響。
        if asset.name.lower().endswith(".exe"):
            raise RuntimeError(
                f"{tool.name} 此版本只提供安裝程式（{asset.name}），本整合器目前無法自動安裝，已保留舊版、未做任何變更。"
            )
        try:
            download_url = apply_github_proxy(asset.download_url, github_proxy)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        is_http_proxy = github_proxy.strip().lower().startswith("http://")
        if is_http_proxy and not asset.sha256:
            raise RuntimeError(
                "加速代理使用未加密的 http://，但此 Release 未提供 SHA-256 摘要，為確保安全已拒絕下載。"
                "請改用 https:// 代理或清空代理直連 GitHub。"
            )

        tool_lock = self._get_tool_lock(tool.id)
        if not tool_lock.acquire(blocking=False):
            raise RuntimeError(f"「{tool.name}」目前正在安裝或更新中，請稍候完成後再試。")

        staging_dir = self._staging_path(tool.id)
        try:
            self._ensure_not_running(tool.name, install_dir, tool_id=tool.id)
            _ensure_free_space(self.tools_dir, int(asset.size_bytes * _EXTRACT_SPACE_FACTOR), "tools/ ")
            _ensure_free_space(Path(tempfile.gettempdir()), int(asset.size_bytes * _ARCHIVE_SPACE_FACTOR), "暫存資料夾")

            if staging_dir.exists():
                _rmtree_force(staging_dir)

            with tempfile.TemporaryDirectory(prefix=f"gsh_{tool.id}_") as tmp_str:
                archive_file = Path(tmp_str) / Path(asset.name).name

                on_progress(f"連線至 GitHub 準備下載 {asset.name}...", 0.02)
                if is_http_proxy:
                    on_progress("加速代理使用未加密的 http，下載完成後將以 SHA-256 驗證檔案完整性。", 0.02)
                self._download_file(download_url, archive_file, on_progress, cancel_event)

                if cancel_event.is_set():
                    raise CancelledError("已取消安裝。")

                if asset.sha256:
                    on_progress("正在驗證檔案 SHA-256...", 0.86)
                    actual = _sha256_file(archive_file)
                    if actual != asset.sha256:
                        raise RuntimeError(
                            "下載檔案的 SHA-256 與 GitHub 記載不符，已中止安裝"
                            f"（預期 {asset.sha256[:12]}…，實際 {actual[:12]}…）。"
                            "可能是下載不完整或加速代理回傳了被改動的檔案。"
                        )
                else:
                    on_progress("此 Release 未提供 SHA-256 摘要，略過完整性檢查。", 0.86)

                on_progress("正在解壓縮檔案（請稍候）...", 0.88)
                extract_archive(archive_file, staging_dir, cancel_event=cancel_event)
                flatten_single_root_dir(staging_dir)

            exe_in_staging = find_executable(staging_dir, tool.exe_candidates)
            if exe_in_staging is None:
                raise RuntimeError("新版壓縮檔解壓後找不到可執行檔，已保留舊版、未做任何變更。")

            on_progress("正在部署至 tools/ 並保留既有設定...", 0.94)
            self._copy_preserved(install_dir, staging_dir, tool.preserve_paths)

            exe_path = install_dir / exe_in_staging.relative_to(staging_dir)
            meta = InstalledMeta(
                tool_id=tool.id,
                version=release.tag_name,
                installed_at=now_str(),
                asset_name=asset.name,
                executable_rel=to_portable_path(str(exe_path), self.project_root),
                source="github",
            )
            self._write_installed_meta(staging_dir, meta)

            if cancel_event.is_set():
                raise CancelledError("已取消安裝。")
            # 下載期間使用者可能又啟動了工具，切換前再檢查一次
            self._ensure_not_running(tool.name, install_dir, tool_id=tool.id)

            backup_dir = self._swap_into_place(tool.id, install_dir, staging_dir)
            try:
                task = self._register_catalog_task(tool, exe_path, install_dir)
            except BaseException:
                self._rollback_swap(install_dir, backup_dir)
                raise
            self._discard_backup(backup_dir)
        except BaseException as exc:
            logger.warning("安裝／升級 %s（%s）未完成，既有版本已保留：%s", tool.id, release.tag_name, exc)
            raise
        finally:
            try:
                if staging_dir.exists():
                    _rmtree_force(staging_dir)
            except OSError:
                pass
            tool_lock.release()

        logger.info("已安裝 %s %s（資產 %s）", tool.id, release.tag_name, asset.name)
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
        """將電腦上既有的開源工具資料夾一鍵複製收納進 tools/，自動轉為可攜式相對路徑卡片。

        與升級相同先複製到暫存區、確認有執行檔後才原子切換，失敗時不會動到既有的 tools/<id>。
        """
        src = Path(source_dir).resolve()
        if not src.is_dir():
            raise RuntimeError(f"選擇的目錄不存在：{src}")

        tool_id = tool.id if tool is not None else f"local_{src.name.lower().replace(' ', '_')}"
        install_dir = self.tool_dir(tool_id)
        candidates = tool.exe_candidates if tool is not None else ()
        in_place = src == install_dir.resolve()
        backup_dir: Optional[Path] = None
        staging_dir = self._staging_path(tool_id)

        tool_lock = self._get_tool_lock(tool_id)
        if not tool_lock.acquire(blocking=False):
            raise RuntimeError(f"「{tool.name if tool is not None else src.name}」目前正在安裝或收納中，請稍候完成後再試。")

        try:
            if in_place:
                # 已經在目標目錄內，不需複製
                if on_progress:
                    on_progress("工具已位於 tools/ 目錄內，正在建立卡片...", 0.8)
                exe_path = find_executable(install_dir, candidates)
                if exe_path is None:
                    raise RuntimeError(f"已收納至 {install_dir}，但資料夾內找不到 .exe 檔案。")
            else:
                if self.tools_dir.resolve().is_relative_to(src):
                    raise RuntimeError("來源資料夾不可包含本程式的 tools 目錄，請改選工具本身的資料夾。")
                self._ensure_not_running(tool.name if tool is not None else src.name, install_dir, tool_id=tool_id)
                _ensure_free_space(self.tools_dir, int(_dir_size_bytes(src) * 1.1), "tools/ ")
                if staging_dir.exists():
                    _rmtree_force(staging_dir)
                try:
                    if on_progress:
                        on_progress(f"正在收納複製 {src.name} 至 tools/{tool_id}...", 0.2)
                    shutil.copytree(src, staging_dir)
                    exe_in_staging = find_executable(staging_dir, candidates)
                    if exe_in_staging is None:
                        raise RuntimeError(f"資料夾內找不到 .exe 檔案，未做任何變更：{src}")
                    exe_path = install_dir / exe_in_staging.relative_to(staging_dir)
                    self._write_installed_meta(
                        staging_dir,
                        InstalledMeta(
                            tool_id=tool_id,
                            version="本機收納",
                            installed_at=now_str(),
                            asset_name=src.name,
                            executable_rel=to_portable_path(str(exe_path), self.project_root),
                            source="local",
                        ),
                    )
                    self._ensure_not_running(tool.name if tool is not None else src.name, install_dir, tool_id=tool_id)
                    backup_dir = self._swap_into_place(tool_id, install_dir, staging_dir)
                finally:
                    if staging_dir.exists():
                        try:
                            _rmtree_force(staging_dir)
                        except OSError:
                            pass

            exe_rel = to_portable_path(str(exe_path), self.project_root)
            meta = InstalledMeta(
                tool_id=tool_id,
                version="本機收納",
                installed_at=now_str(),
                asset_name=src.name,
                executable_rel=exe_rel,
                source="local",
            )
            try:
                if in_place:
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
            except BaseException:
                if not in_place:
                    self._rollback_swap(install_dir, backup_dir)
                raise
            self._discard_backup(backup_dir)
        finally:
            tool_lock.release()

        if on_progress:
            on_progress("本機收納完成並已建立可攜式卡片！", 1.0)
        return meta, task
