"""Nexora 統一圖示載入與即時著色引擎（零額外相依，支援高 DPI 與 Flexoki 亮／暗雙模式）。

- 介面功能圖示 (`get_icon`)：預先由 24x24 線性 SVG 轉繪為 96x96 抗鋸齒透明遮罩 PNG，執行期以 Pillow 即時著色與快取。
- 遊戲應用程式圖示 (`get_game_icon` / `get_game_visual`)：優先使用內建官方 App 圖示 (`assets/icons/games_app`)；自訂工具支援透過 Windows API 自動擷取 `.exe` 原生應用程式圖示；若無則退回線性識別徽章。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Optional, Union

from PIL import Image, ImageDraw

from src.ui import theme

ColorSpec = Union[str, tuple[str, str], list[str]]

_MASK_CACHE: dict[tuple[str, str], Optional[Image.Image]] = {}
_TINTED_PIL_CACHE: dict[tuple[str, str, int, str], Image.Image] = {}
_APP_ICON_PIL_CACHE: dict[tuple[str, int, bool], Optional[Image.Image]] = {}
_EXE_ICON_PIL_CACHE: dict[tuple[str, int, int, bool], Optional[Image.Image]] = {}
_CTK_IMAGE_CACHE: dict[tuple[object, ...], object] = {}


@dataclass(frozen=True)
class GameVisual:
    """遊戲專屬識別徽章與 Flexoki 協調配色。"""

    key: str
    accent: tuple[str, str]
    soft_bg: tuple[str, str]


GAME_VISUALS: dict[str, GameVisual] = {
    "genshin": GameVisual(
        key="genshin",
        accent=("#24837B", "#3AA99F"),
        soft_bg=("#DCF0ED", "#162E2C"),
    ),
    "hsr": GameVisual(
        key="hsr",
        accent=("#5E409D", "#8B7EC8"),
        soft_bg=("#E8E2F4", "#272038"),
    ),
    "arknights": GameVisual(
        key="arknights",
        accent=("#205EA6", "#4385BE"),
        soft_bg=("#DDEAF6", "#18293A"),
    ),
    "endfield": GameVisual(
        key="endfield",
        accent=("#AD8301", "#D0A215"),
        soft_bg=("#F6EDD0", "#362D14"),
    ),
    "zzz": GameVisual(
        key="zzz",
        accent=("#BC5215", "#DA702C"),
        soft_bg=("#F6E4D2", "#382315"),
    ),
    "wuwa": GameVisual(
        key="wuwa",
        accent=("#66800B", "#879A39"),
        soft_bg=("#EAEFD7", "#262D16"),
    ),
    "nte": GameVisual(
        key="nte",
        accent=("#A02F6F", "#CE5D97"),
        soft_bg=("#F4E0EC", "#361C2B"),
    ),
}

_CATALOG_TO_GAME_KEY: dict[str, str] = {
    "bettergi": "genshin",
    "march7th": "hsr",
    "maa": "arknights",
    "maa_end": "endfield",
    "ok_endfield": "endfield",
    "zzz_onedragon": "zzz",
    "ok_ww": "wuwa",
    "ok_nte": "nte",
}


def _resolve_icons_dir(subdir: str) -> Optional[Path]:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "icons" / subdir)
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "icons" / subdir)
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def _load_mask(subdir: str, name: str) -> Optional[Image.Image]:
    cache_key = (subdir, name)
    if cache_key in _MASK_CACHE:
        return _MASK_CACHE[cache_key]
    base_dir = _resolve_icons_dir(subdir)
    if base_dir is None:
        _MASK_CACHE[cache_key] = None
        return None
    path = base_dir / f"{name}.png"
    if not path.is_file():
        _MASK_CACHE[cache_key] = None
        return None
    try:
        with Image.open(path) as raw:
            alpha = raw.convert("RGBA").getchannel("A").copy()
        _MASK_CACHE[cache_key] = alpha
        return alpha
    except Exception:
        _MASK_CACHE[cache_key] = None
        return None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = str(hex_color).strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        return (16, 15, 15)
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return (16, 15, 15)


def _normalize_color_pair(color: ColorSpec) -> tuple[str, str]:
    if isinstance(color, (tuple, list)):
        if len(color) >= 2:
            return (str(color[0]), str(color[1]))
        if len(color) == 1:
            return (str(color[0]), str(color[0]))
    c = str(color)
    return (c, c)


def _tint_mask(subdir: str, name: str, render_px: int, hex_color: str) -> Optional[Image.Image]:
    key = (subdir, name, render_px, hex_color.upper())
    cached = _TINTED_PIL_CACHE.get(key)
    if cached is not None:
        return cached
    alpha = _load_mask(subdir, name)
    if alpha is None:
        return None
    if alpha.size != (render_px, render_px):
        alpha = alpha.resize((render_px, render_px), Image.Resampling.LANCZOS)
    rgb = _hex_to_rgb(hex_color)
    img = Image.new("RGBA", (render_px, render_px), (*rgb, 255))
    img.putalpha(alpha)
    _TINTED_PIL_CACHE[key] = img
    return img


def get_icon(
    name: str,
    size: int = 16,
    color: ColorSpec = theme.TEXT_PRIMARY,
    subdir: str = "png",
) -> Optional[object]:
    """取得支援亮／暗雙模式自動切換的高 DPI `CTkImage` 圖示。"""
    light_hex, dark_hex = _normalize_color_pair(color)
    cache_key = (subdir, name, int(size), light_hex.upper(), dark_hex.upper())
    if cache_key in _CTK_IMAGE_CACHE:
        return _CTK_IMAGE_CACHE[cache_key]

    # 以 2x 解析度保留高 DPI 縮放清晰度（最高不超過 96px 原始遮罩）
    render_px = min(96, max(24, int(size) * 2))
    light_img = _tint_mask(subdir, name, render_px, light_hex)
    dark_img = _tint_mask(subdir, name, render_px, dark_hex)
    if light_img is None or dark_img is None:
        return None

    import customtkinter as ctk

    ctk_img = ctk.CTkImage(light_image=light_img, dark_image=dark_img, size=(int(size), int(size)))
    _CTK_IMAGE_CACHE[cache_key] = ctk_img
    return ctk_img


def resolve_game_key(game: str = "", catalog_id: str = "") -> str:
    """依 catalog_id 或遊戲名稱解析對應的遊戲徽章鍵值。"""
    cid = (catalog_id or "").strip().lower()
    if cid in _CATALOG_TO_GAME_KEY:
        return _CATALOG_TO_GAME_KEY[cid]

    g = (game or "").strip().lower()
    if "終末地" in g or "endfield" in g or "end-field" in g or "maaend" in g:
        return "endfield"
    if "明日方舟" in g or "arknights" in g or g == "maa":
        return "arknights"
    if "原神" in g or "genshin" in g or "bettergi" in g:
        return "genshin"
    if "星穹鐵道" in g or "星鐵" in g or "star rail" in g or "starrail" in g or "hsr" in g or "march7th" in g:
        return "hsr"
    if "絕區零" in g or "zenless" in g or "zzz" in g or "onedragon" in g:
        return "zzz"
    if "鳴潮" in g or "wuthering" in g or "wuwa" in g or "ok-ww" in g:
        return "wuwa"
    if "異環" in g or "nte" in g or "neverness" in g:
        return "nte"
    return "generic"


def get_game_visual(game: str = "", catalog_id: str = "") -> GameVisual:
    """取得遊戲專屬徽章與 Flexoki 協調色組（未知自訂工具沿用目前主題強調色）。"""
    key = resolve_game_key(game, catalog_id)
    vis = GAME_VISUALS.get(key)
    if vis is not None:
        return vis
    return GameVisual(key="generic", accent=theme.ACCENT, soft_bg=theme.ACCENT_SOFT)


def _apply_rounded_corners(img: Image.Image, radius_ratio: float = 0.22) -> Image.Image:
    """以 2x 超取樣圓角遮罩裁切應用程式圖示，確保高 DPI 邊緣平滑抗鋸齒。"""
    w, h = img.size
    scale = 2
    mw, mh = w * scale, h * scale
    radius = max(2, int(round(min(mw, mh) * radius_ratio)))
    mask_hi = Image.new("L", (mw, mh), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle((0, 0, mw - 1, mh - 1), radius=radius, fill=255)
    mask = mask_hi.resize((w, h), Image.Resampling.LANCZOS)

    out = img.convert("RGBA").copy()
    existing_alpha = out.getchannel("A")
    # 結合原圖透明度與圓角遮罩，保留既有透明邊緣
    combined = Image.composite(existing_alpha, Image.new("L", (w, h), 0), mask)
    out.putalpha(combined)
    return out


def _load_app_icon_image(key: str, render_px: int, rounded: bool = True) -> Optional[Image.Image]:
    """載入內建於 assets/icons/games_app/<key>.png 的官方遊戲應用程式圖示。"""
    cache_key = (key, render_px, rounded)
    if cache_key in _APP_ICON_PIL_CACHE:
        return _APP_ICON_PIL_CACHE[cache_key]

    base_dir = _resolve_icons_dir("games_app")
    if base_dir is None:
        _APP_ICON_PIL_CACHE[cache_key] = None
        return None
    path = base_dir / f"{key}.png"
    if not path.is_file():
        _APP_ICON_PIL_CACHE[cache_key] = None
        return None
    try:
        with Image.open(path) as raw:
            img = raw.convert("RGBA")
            if img.size != (render_px, render_px):
                img = img.resize((render_px, render_px), Image.Resampling.LANCZOS)
            else:
                img = img.copy()
        if rounded:
            img = _apply_rounded_corners(img)
        _APP_ICON_PIL_CACHE[cache_key] = img
        return img
    except Exception:
        _APP_ICON_PIL_CACHE[cache_key] = None
        return None


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


_WIN32_ICON_DLLS: Optional[tuple[object, object, object]] = None


def _get_win32_icon_dlls() -> tuple[object, object, object]:
    """回傳具備完整 64 位元 argtypes/restype 宣告的模組專屬 user32 / gdi32 / shell32。"""
    global _WIN32_ICON_DLLS
    if _WIN32_ICON_DLLS is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
        user32.GetIconInfo.restype = wintypes.BOOL
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.PrivateExtractIconsW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HICON),
            ctypes.POINTER(wintypes.UINT),
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.PrivateExtractIconsW.restype = wintypes.UINT

        gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
        gdi32.GetObjectW.restype = ctypes.c_int
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC,
            wintypes.HBITMAP,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL

        shell32.ExtractIconExW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HICON),
            ctypes.POINTER(wintypes.HICON),
            wintypes.UINT,
        ]
        shell32.ExtractIconExW.restype = wintypes.UINT

        _WIN32_ICON_DLLS = (user32, gdi32, shell32)
    return _WIN32_ICON_DLLS


def _extract_hicon_to_pil(hicon: int) -> Optional[Image.Image]:
    """將 Windows HICON 轉為含完整透明通道之 Pillow RGBA 影像。"""
    user32, gdi32, _shell32 = _get_win32_icon_dlls()

    info = _ICONINFO()
    if not user32.GetIconInfo(hicon, ctypes.byref(info)):  # type: ignore[attr-defined]
        return None

    hdc = None
    try:
        if not info.hbmColor:
            return None
        bm = _BITMAP()
        if gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(_BITMAP), ctypes.byref(bm)) == 0:  # type: ignore[attr-defined]
            return None
        w = int(bm.bmWidth)
        h = abs(int(bm.bmHeight))
        if w <= 0 or h <= 0:
            return None

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        buf = ctypes.create_string_buffer(w * h * 4)
        hdc = user32.GetDC(None)  # type: ignore[attr-defined]
        if not hdc:
            return None
        rows = gdi32.GetDIBits(  # type: ignore[attr-defined]
            hdc,
            info.hbmColor,
            0,
            h,
            buf,
            ctypes.byref(bmi),
            0,
        )
        if rows == 0:
            return None

        raw_bytes = bytearray(buf.raw)
        # 舊版 24-bit 圖示不含 Alpha 通道時，改由 hbmMask 還原透明度
        has_alpha = any(raw_bytes[3::4])
        if not has_alpha and info.hbmMask:
            mask_buf = ctypes.create_string_buffer(w * h * 4)
            m_rows = gdi32.GetDIBits(  # type: ignore[attr-defined]
                hdc,
                info.hbmMask,
                0,
                h,
                mask_buf,
                ctypes.byref(bmi),
                0,
            )
            if m_rows:
                m_raw = mask_buf.raw
                for i in range(0, len(raw_bytes), 4):
                    raw_bytes[i + 3] = 0 if m_raw[i] > 127 else 255
            else:
                for i in range(3, len(raw_bytes), 4):
                    raw_bytes[i] = 255

        return Image.frombuffer("RGBA", (w, h), bytes(raw_bytes), "raw", "BGRA", 0, 1).copy()
    finally:
        if hdc:
            user32.ReleaseDC(None, hdc)  # type: ignore[attr-defined]
        if info.hbmColor:
            gdi32.DeleteObject(info.hbmColor)  # type: ignore[attr-defined]
        if info.hbmMask:
            gdi32.DeleteObject(info.hbmMask)  # type: ignore[attr-defined]


def extract_exe_icon_image(
    exe_path: Optional[Union[str, Path]],
    render_px: int = 64,
    rounded: bool = True,
) -> Optional[Image.Image]:
    """從 Windows `.exe` / `.ico` 檔案擷取原生應用程式圖示並快取。"""
    if not exe_path:
        return None
    p = Path(exe_path)
    if not p.is_file():
        return None
    suffix = p.suffix.lower()
    if suffix not in {".exe", ".ico", ".png"}:
        return None
    try:
        mtime_ns = p.stat().st_mtime_ns
    except OSError:
        return None

    cache_key = (str(p).lower(), mtime_ns, int(render_px), rounded)
    if cache_key in _EXE_ICON_PIL_CACHE:
        return _EXE_ICON_PIL_CACHE[cache_key]

    img: Optional[Image.Image] = None
    if suffix in {".ico", ".png"}:
        try:
            with Image.open(p) as raw:
                img = raw.convert("RGBA").copy()
        except Exception:
            img = None
    elif os.name == "nt":
        user32, _gdi32, shell32 = _get_win32_icon_dlls()
        hicon = wintypes.HICON()
        extracted = 0
        try:
            extracted = int(
                user32.PrivateExtractIconsW(  # type: ignore[attr-defined]
                    str(p),
                    0,
                    int(render_px),
                    int(render_px),
                    ctypes.byref(hicon),
                    None,
                    1,
                    0,
                )
            )
        except Exception:
            extracted = 0

        if (extracted <= 0 or not hicon.value):
            try:
                large = wintypes.HICON()
                cnt = int(shell32.ExtractIconExW(str(p), 0, ctypes.byref(large), None, 1))  # type: ignore[attr-defined]
                if cnt > 0 and large.value:
                    hicon = large
            except Exception:
                pass

        if hicon.value:
            try:
                img = _extract_hicon_to_pil(int(hicon.value))
            finally:
                try:
                    user32.DestroyIcon(hicon)  # type: ignore[attr-defined]
                except Exception:
                    pass

    if img is not None:
        if img.size != (render_px, render_px):
            img = img.resize((render_px, render_px), Image.Resampling.LANCZOS)
        if rounded:
            img = _apply_rounded_corners(img)

    _EXE_ICON_PIL_CACHE[cache_key] = img
    return img


def has_game_app_icon(
    game: str = "",
    catalog_id: str = "",
    executable_path: Optional[Union[str, Path]] = None,
) -> bool:
    """檢查該遊戲／工具是否具備全彩應用程式圖示（內建官方 App 圖示或有效 `.exe` 原生圖示）。"""
    key = resolve_game_key(game, catalog_id)
    if key != "generic" and _load_app_icon_image(key, 64, rounded=True) is not None:
        return True
    if executable_path and extract_exe_icon_image(executable_path, 64, rounded=True) is not None:
        return True
    return False


def get_game_icon(
    game: str = "",
    catalog_id: str = "",
    size: int = 16,
    color: Optional[ColorSpec] = None,
    executable_path: Optional[Union[str, Path]] = None,
    rounded: bool = True,
) -> Optional[object]:
    """取得遊戲應用程式圖示 `CTkImage`：優先內建官方 App 圖示 → 自訂 `.exe` 原生圖示 → 線性備援徽章。"""
    import customtkinter as ctk

    vis = get_game_visual(game, catalog_id)
    render_px = min(128, max(32, int(size) * 2))

    # 1) 內建 7 款官方遊戲 App 圖示（跨電腦、未安裝遊戲與模擬器遊戲皆完整顯示）
    if vis.key != "generic":
        app_cache_key = ("games_app", vis.key, int(size), bool(rounded))
        if app_cache_key in _CTK_IMAGE_CACHE:
            return _CTK_IMAGE_CACHE[app_cache_key]
        app_img = _load_app_icon_image(vis.key, render_px, rounded=rounded)
        if app_img is not None:
            ctk_img = ctk.CTkImage(light_image=app_img, dark_image=app_img, size=(int(size), int(size)))
            _CTK_IMAGE_CACHE[app_cache_key] = ctk_img
            return ctk_img

    # 2) 自訂遊戲／工具：自動擷取目標 `.exe` / `.ico` 原生應用程式圖示
    if executable_path:
        p = Path(executable_path)
        if p.is_file():
            try:
                mtime_ns = p.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            exe_cache_key = ("exe_app", str(p).lower(), mtime_ns, int(size), bool(rounded))
            if exe_cache_key in _CTK_IMAGE_CACHE:
                return _CTK_IMAGE_CACHE[exe_cache_key]
            exe_img = extract_exe_icon_image(p, render_px=render_px, rounded=rounded)
            if exe_img is not None:
                ctk_img = ctk.CTkImage(light_image=exe_img, dark_image=exe_img, size=(int(size), int(size)))
                _CTK_IMAGE_CACHE[exe_cache_key] = ctk_img
                return ctk_img

    # 3) 備援：既有限定色線性徽章
    use_color = color if color is not None else vis.accent
    return get_icon(vis.key, size=size, color=use_color, subdir="games_png")


def clear_cache() -> None:
    """清除快取（供測試或資源重載使用）。"""
    _MASK_CACHE.clear()
    _TINTED_PIL_CACHE.clear()
    _APP_ICON_PIL_CACHE.clear()
    _EXE_ICON_PIL_CACHE.clear()
    _CTK_IMAGE_CACHE.clear()
