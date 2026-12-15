"""Nexora 統一圖示載入與即時著色引擎（零額外相依，支援高 DPI 與 Flexoki 亮／暗雙模式）。

- 所有圖示皆預先由 24x24 線性 SVG 轉繪為 96x96 抗鋸齒透明遮罩 PNG，執行期以 Pillow 即時著色與快取。
- 提供介面功能圖示 (`get_icon`) 與各款遊戲專屬識別徽章 (`get_game_icon` / `get_game_visual`)。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Optional, Union

from PIL import Image

from src.ui import theme

ColorSpec = Union[str, tuple[str, str], list[str]]

_MASK_CACHE: dict[tuple[str, str], Optional[Image.Image]] = {}
_TINTED_PIL_CACHE: dict[tuple[str, str, int, str], Image.Image] = {}
_CTK_IMAGE_CACHE: dict[tuple[str, str, int, str, str], object] = {}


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


def get_game_icon(
    game: str = "",
    catalog_id: str = "",
    size: int = 16,
    color: Optional[ColorSpec] = None,
) -> Optional[object]:
    """取得對應遊戲的專屬識別徽章 `CTkImage`（預設使用該遊戲專屬 Flexoki 色系）。"""
    vis = get_game_visual(game, catalog_id)
    use_color = color if color is not None else vis.accent
    return get_icon(vis.key, size=size, color=use_color, subdir="games_png")


def clear_cache() -> None:
    """清除快取（供測試或資源重載使用）。"""
    _MASK_CACHE.clear()
    _TINTED_PIL_CACHE.clear()
    _CTK_IMAGE_CACHE.clear()
