"""Flexoki（Steph Ango, MIT）紙墨色系多主題配色系統（8 色 × 亮/暗雙模式，支援即時切換）。

- 亮色模式基底：溫潤紙底 (#FFFCF0 / #F2F0E5) 配深墨字 (#100F0F)
- 暗色模式基底：溫潤黑墨底 (#100F0F / #1C1B1A / #282726) 配柔和紙白字 (#CECDC3)
- 內建 8 套 Flexoki 語意強調色系：暖橘 / 墨藍 / 青綠 / 橄欖綠 / 暮紫 / 緋紅 / 磚紅 / 琥珀金
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
import tkinter
from typing import Any, Optional, Tuple, Union
import unicodedata

from src.models import LogLevel, TaskStatus


FONT_FAMILY = "Microsoft JhengHei UI"
MONO_FONT_FAMILY = "Consolas"


@dataclass(frozen=True)
class ColorScheme:
    id: str
    label: str
    short_label: str
    swatch_hex: str  # 色票圓點預覽色
    accent: tuple[str, str]
    accent_hover: tuple[str, str]
    accent_soft: tuple[str, str]
    row_selected: tuple[str, str]


COLOR_SCHEMES: tuple[ColorScheme, ...] = (
    ColorScheme(
        id="orange",
        label="Flexoki 暖橘（預設）",
        short_label="暖橘",
        swatch_hex="#DA702C",
        accent=("#BC5215", "#DA702C"),
        accent_hover=("#9E4411", "#BC5215"),
        accent_soft=("#F6E4D2", "#382315"),
        row_selected=("#F6E4D2", "#3A281C"),
    ),
    ColorScheme(
        id="blue",
        label="Flexoki 墨藍（星芒）",
        short_label="墨藍",
        swatch_hex="#4385BE",
        accent=("#205EA6", "#4385BE"),
        accent_hover=("#1A4D88", "#205EA6"),
        accent_soft=("#DDEAF6", "#18293A"),
        row_selected=("#E1ECF7", "#1D2D3F"),
    ),
    ColorScheme(
        id="cyan",
        label="Flexoki 青綠（青瓷）",
        short_label="青綠",
        swatch_hex="#3AA99F",
        accent=("#24837B", "#3AA99F"),
        accent_hover=("#1C6B64", "#24837B"),
        accent_soft=("#DCF0ED", "#162E2C"),
        row_selected=("#DFEFEC", "#1A3330"),
    ),
    ColorScheme(
        id="green",
        label="Flexoki 橄欖綠（護眼）",
        short_label="橄欖綠",
        swatch_hex="#879A39",
        accent=("#66800B", "#879A39"),
        accent_hover=("#536809", "#66800B"),
        accent_soft=("#EAEFD7", "#262D16"),
        row_selected=("#EDF2DC", "#2A311A"),
    ),
    ColorScheme(
        id="purple",
        label="Flexoki 暮紫（莫蘭迪）",
        short_label="暮紫",
        swatch_hex="#8B7EC8",
        accent=("#5E409D", "#8B7EC8"),
        accent_hover=("#4C3380", "#5E409D"),
        accent_soft=("#E8E2F4", "#272038"),
        row_selected=("#EBE5F5", "#2C2440"),
    ),
    ColorScheme(
        id="magenta",
        label="Flexoki 緋紅（玫瑰）",
        short_label="緋紅",
        swatch_hex="#CE5D97",
        accent=("#A02F6F", "#CE5D97"),
        accent_hover=("#83255B", "#A02F6F"),
        accent_soft=("#F4E0EC", "#361C2B"),
        row_selected=("#F5E3EE", "#3B2030"),
    ),
    ColorScheme(
        id="red",
        label="Flexoki 磚紅（朱砂）",
        short_label="磚紅",
        swatch_hex="#D14D41",
        accent=("#AF3029", "#D14D41"),
        accent_hover=("#8E241E", "#AF3029"),
        accent_soft=("#F6DFDC", "#381C1A"),
        row_selected=("#F7E2DF", "#3D201E"),
    ),
    ColorScheme(
        id="yellow",
        label="Flexoki 琥珀金（暖金）",
        short_label="琥珀金",
        swatch_hex="#D0A215",
        accent=("#AD8301", "#D0A215"),
        accent_hover=("#8E6A01", "#AD8301"),
        accent_soft=("#F6EDD0", "#362D14"),
        row_selected=("#F7EED4", "#3B3118"),
    ),
)

SCHEME_BY_ID: dict[str, ColorScheme] = {s.id: s for s in COLOR_SCHEMES}
SCHEME_BY_LABEL: dict[str, ColorScheme] = {s.label: s for s in COLOR_SCHEMES}
CURRENT_SCHEME_ID: str = "orange"

# Flexoki 基底雙主題色票：(Light Paper, Dark Ink)
BG_SIDEBAR = ("#F2F0E5", "#100F0F")
BG_MAIN = ("#FFFCF0", "#1C1B1A")
BG_CARD = ("#F2F0E5", "#282726")
BG_CARD_ALT = ("#E6E4D9", "#343331")
BG_ROW_SELECTED = SCHEME_BY_ID["orange"].row_selected
BORDER_CARD = ("#DAD8CE", "#403E3C")

TEXT_PRIMARY = ("#100F0F", "#CECDC3")
TEXT_SECONDARY = ("#575653", "#878580")
TEXT_MUTED = ("#6F6E69", "#878580")

# 主強調色（會隨 apply_color_scheme 動態更新）
ACCENT = SCHEME_BY_ID["orange"].accent
ACCENT_HOVER = SCHEME_BY_ID["orange"].accent_hover
ACCENT_SOFT = SCHEME_BY_ID["orange"].accent_soft

# 固定語意功能色（維持 Flexoki 一致性：綠=執行/成功、紅=停止/失敗、黃=警告）
SUCCESS = ("#66800B", "#879A39")
SUCCESS_HOVER = ("#536809", "#66800B")

DANGER = ("#AF3029", "#D14D41")
DANGER_HOVER = ("#8E241E", "#AF3029")

WARNING = ("#AD8301", "#D0A215")
WARNING_HOVER = ("#8E6A01", "#AD8301")

CYAN = ("#24837B", "#3AA99F")
INFO_BLUE = ("#205EA6", "#4385BE")

# 中性次要按鈕（Flexoki Base 100/150 vs 850/800）
NEUTRAL_BTN = ("#E6E4D9", "#343331")
NEUTRAL_BTN_HOVER = ("#DAD8CE", "#403E3C")

# 終端日誌區：Flexoki Black 墨底
LOG_BG = "#100F0F"

STATUS_COLORS: dict[TaskStatus, str] = {
    TaskStatus.IDLE: "#878580",      # Flexoki Base 500
    TaskStatus.QUEUED: "#4385BE",    # Flexoki Blue 400
    TaskStatus.RUNNING: "#879A39",   # Flexoki Green 400
    TaskStatus.STOPPING: "#D0A215",  # Flexoki Yellow 400
    TaskStatus.SUCCESS: "#3AA99F",   # Flexoki Cyan 400
    TaskStatus.FAILED: "#D14D41",    # Flexoki Red 400
    TaskStatus.TIMEOUT: "#DA702C",   # Flexoki Orange 400
    TaskStatus.STOPPED: "#878580",   # Flexoki Base 500
}

LOG_LEVEL_COLORS: dict[LogLevel, str] = {
    LogLevel.INFO: "#CECDC3",        # Flexoki Base 200
    LogLevel.WARNING: "#D0A215",     # Flexoki Yellow 400
    LogLevel.ERROR: "#D14D41",       # Flexoki Red 400
    LogLevel.SUCCESS: "#879A39",     # Flexoki Green 400
    LogLevel.SYSTEM: "#8B7EC8",      # Flexoki Purple 400
}


def get_scheme(scheme_id: str) -> ColorScheme:
    return SCHEME_BY_ID.get(scheme_id, SCHEME_BY_ID["orange"])


def build_ctk_theme_dict(scheme: ColorScheme) -> dict[str, Any]:
    """依指定 Flexoki 色系動態組裝 CustomTkinter 完整主題字典。"""
    acc = list(scheme.accent)
    hov = list(scheme.accent_hover)
    return {
        "CTk": {"fg_color": ["#FFFCF0", "#1C1B1A"]},
        "CTkToplevel": {"fg_color": ["#FFFCF0", "#1C1B1A"]},
        "CTkFrame": {
            "corner_radius": 8,
            "border_width": 0,
            "fg_color": ["#F2F0E5", "#282726"],
            "top_fg_color": ["#E6E4D9", "#343331"],
            "border_color": ["#DAD8CE", "#403E3C"],
        },
        "CTkButton": {
            "corner_radius": 7,
            "border_width": 0,
            "fg_color": acc,
            "hover_color": hov,
            "border_color": ["#DAD8CE", "#403E3C"],
            "text_color": ["#FFFCF0", "#FFFCF0"],
            "text_color_disabled": ["#878580", "#6F6E69"],
        },
        "CTkLabel": {
            "corner_radius": 0,
            "border_width": 0,
            "fg_color": "transparent",
            "border_color": ["#DAD8CE", "#403E3C"],
            "text_color": ["#100F0F", "#CECDC3"],
        },
        "CTkEntry": {
            "corner_radius": 6,
            "border_width": 1,
            "fg_color": ["#FFFCF0", "#100F0F"],
            "border_color": ["#CECDC3", "#403E3C"],
            "text_color": ["#100F0F", "#CECDC3"],
            "placeholder_text_color": ["#878580", "#6F6E69"],
        },
        "CTkCheckBox": {
            "corner_radius": 5,
            "border_width": 2,
            "fg_color": acc,
            "border_color": ["#878580", "#575653"],
            "hover_color": hov,
            "checkmark_color": ["#FFFCF0", "#100F0F"],
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#575653"],
        },
        "CTkSwitch": {
            "corner_radius": 1000,
            "border_width": 2,
            "button_length": 0,
            "fg_color": ["#DAD8CE", "#403E3C"],
            "progress_color": acc,
            "button_color": ["#575653", "#CECDC3"],
            "button_hover_color": ["#100F0F", "#FFFCF0"],
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#575653"],
        },
        "CTkRadioButton": {
            "corner_radius": 1000,
            "border_width_checked": 6,
            "border_width_unchecked": 2,
            "fg_color": acc,
            "border_color": ["#878580", "#575653"],
            "hover_color": hov,
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#575653"],
        },
        "CTkProgressBar": {
            "corner_radius": 1000,
            "border_width": 0,
            "fg_color": ["#E6E4D9", "#343331"],
            "progress_color": acc,
            "border_color": ["#DAD8CE", "#403E3C"],
        },
        "CTkSlider": {
            "corner_radius": 1000,
            "button_corner_radius": 1000,
            "border_width": 5,
            "button_length": 0,
            "fg_color": ["#DAD8CE", "#403E3C"],
            "progress_color": ["#878580", "#878580"],
            "button_color": acc,
            "button_hover_color": hov,
        },
        "CTkOptionMenu": {
            "corner_radius": 6,
            "fg_color": ["#E6E4D9", "#343331"],
            "button_color": ["#DAD8CE", "#403E3C"],
            "button_hover_color": ["#CECDC3", "#575653"],
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#6F6E69"],
        },
        "CTkComboBox": {
            "corner_radius": 6,
            "border_width": 1,
            "fg_color": ["#FFFCF0", "#100F0F"],
            "border_color": ["#CECDC3", "#403E3C"],
            "button_color": ["#E6E4D9", "#343331"],
            "button_hover_color": ["#DAD8CE", "#403E3C"],
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#6F6E69"],
        },
        "CTkScrollbar": {
            "corner_radius": 1000,
            "border_spacing": 4,
            "fg_color": "transparent",
            "button_color": ["#CECDC3", "#403E3C"],
            "button_hover_color": ["#878580", "#575653"],
        },
        "CTkSegmentedButton": {
            "corner_radius": 6,
            "border_width": 1,
            "fg_color": ["#E6E4D9", "#282726"],
            "selected_color": acc,
            "selected_hover_color": hov,
            "unselected_color": ["#E6E4D9", "#282726"],
            "unselected_hover_color": ["#DAD8CE", "#343331"],
            "text_color": ["#100F0F", "#CECDC3"],
            "text_color_disabled": ["#878580", "#6F6E69"],
        },
        "CTkTextbox": {
            "corner_radius": 6,
            "border_width": 1,
            "fg_color": ["#FFFCF0", "#100F0F"],
            "border_color": ["#DAD8CE", "#343331"],
            "text_color": ["#100F0F", "#CECDC3"],
            "scrollbar_button_color": ["#CECDC3", "#403E3C"],
            "scrollbar_button_hover_color": ["#878580", "#575653"],
        },
        "CTkScrollableFrame": {"label_fg_color": ["#E6E4D9", "#343331"]},
        "DropdownMenu": {
            "fg_color": ["#FFFCF0", "#282726"],
            "hover_color": ["#E6E4D9", "#343331"],
            "text_color": ["#100F0F", "#CECDC3"],
        },
        "CTkFont": {
            "macOS": {"family": "SF Display", "size": 13, "weight": "normal"},
            "Windows": {"family": "Microsoft JhengHei UI", "size": 13, "weight": "normal"},
            "Linux": {"family": "Noto Sans CJK TC", "size": 13, "weight": "normal"},
        },
    }


def apply_color_scheme(scheme_id: str) -> ColorScheme:
    """套用指定的 Flexoki 配色並同步更新 CustomTkinter ThemeManager。"""
    global CURRENT_SCHEME_ID, ACCENT, ACCENT_HOVER, ACCENT_SOFT, BG_ROW_SELECTED

    scheme = get_scheme(scheme_id)
    CURRENT_SCHEME_ID = scheme.id
    ACCENT = scheme.accent
    ACCENT_HOVER = scheme.accent_hover
    ACCENT_SOFT = scheme.accent_soft
    BG_ROW_SELECTED = scheme.row_selected

    try:
        import sys
        import customtkinter as ctk

        new_theme = build_ctk_theme_dict(scheme)
        font_map = new_theme.get("CTkFont")
        if isinstance(font_map, dict) and "size" not in font_map:
            if sys.platform == "darwin":
                platform_key = "macOS"
            elif sys.platform.startswith("win"):
                platform_key = "Windows"
            else:
                platform_key = "Linux"
            new_theme["CTkFont"] = font_map.get(platform_key, {"family": FONT_FAMILY, "size": 13, "weight": "normal"})
        ctk.ThemeManager.theme.clear()
        ctk.ThemeManager.theme.update(new_theme)
    except Exception:
        pass

    return scheme


def truncate_display_width(text: str, max_units: int) -> str:
    """依東亞字寬（中文字=2、ASCII=1）截斷文字，防止窄列表發生水平裁切。"""
    if max_units <= 2:
        return text
    units = 0
    out: list[str] = []
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if units + w > max_units:
            # 預留 1 單位給省略號
            while out and units > max_units - 1:
                removed = out.pop()
                units -= 2 if unicodedata.east_asian_width(removed) in ("W", "F") else 1
            return "".join(out) + "…"
        out.append(ch)
        units += w
    return text


def get_scroll_canvas(scrollable: Any) -> Optional[Any]:
    """集中封裝 CTkScrollableFrame 的內部 Canvas 存取，降低版本升級耦合。"""
    return getattr(scrollable, "_parent_canvas", None)


def get_inner_textbox(textbox: Any) -> Optional[Any]:
    """集中封裝 CTkTextbox 的內部 tk.Text 存取，降低版本升級耦合。"""
    return getattr(textbox, "_textbox", None)


def bind_scroll_resize(scrollable: Any, callback: Any) -> None:
    """綁定 CTkScrollableFrame 內部 Canvas 的尺寸變更事件。"""
    canvas = get_scroll_canvas(scrollable)
    if canvas is not None:
        canvas.bind("<Configure>", callback, add=True)


def attach_tooltip(widget: Any, text: Union[str, Any], delay_ms: int = 380) -> None:
    """為任意 Tk/CTk 元件掛載輕量 Flexoki 風格提示框（text 可為字串或無參函式）。"""
    state: dict[str, Any] = {"after_id": None, "tip": None}

    def _hide(_event: Any = None) -> None:
        aid = state["after_id"]
        if aid is not None:
            try:
                widget.after_cancel(aid)
            except Exception:
                pass
            state["after_id"] = None
        tip = state["tip"]
        if tip is not None:
            try:
                tip.destroy()
            except Exception:
                pass
            state["tip"] = None

    def _show() -> None:
        state["after_id"] = None
        if not widget.winfo_exists():
            return
        content = text() if callable(text) else str(text)
        if not content:
            return
        try:
            from customtkinter.windows.widgets.appearance_mode import AppearanceModeTracker

            mode = AppearanceModeTracker.get_mode()
        except Exception:
            mode = 1
        bg = BG_CARD_ALT[mode]
        fg = TEXT_PRIMARY[mode]
        border = BORDER_CARD[mode]

        tip = tkinter.Toplevel(widget)
        tip.wm_overrideredirect(True)
        try:
            tip.wm_attributes("-topmost", True)
        except Exception:
            pass
        lbl = tkinter.Label(
            tip,
            text=content,
            bg=bg,
            fg=fg,
            font=(FONT_FAMILY, 10),
            padx=8,
            pady=4,
            relief="solid",
            bd=1,
            highlightthickness=1,
            highlightbackground=border,
        )
        lbl.pack()
        tip.update_idletasks()
        tw = max(tip.winfo_reqwidth(), 40)
        th = max(tip.winfo_reqheight(), 24)
        sw = widget.winfo_screenwidth()
        sh = widget.winfo_screenheight()
        wx = widget.winfo_rootx()
        wy = widget.winfo_rooty()
        ww = widget.winfo_width()
        wh = widget.winfo_height()

        x = wx + ww + 8
        y = wy + max(0, (wh - th) // 2)
        if sw > 200 and x + tw > sw - 12:
            x = max(8, min(wx, sw - tw - 12))
            y = wy + wh + 6
        if sh > 200 and y + th > sh - 12:
            y = max(8, wy - th - 6)
        tip.wm_geometry(f"+{x}+{y}")
        state["tip"] = tip

    def _on_enter(_event: Any) -> None:
        _hide()
        state["after_id"] = widget.after(delay_ms, _show)

    widget.bind("<Enter>", _on_enter, add=True)
    widget.bind("<Leave>", _hide, add=True)
    widget.bind("<ButtonPress>", _hide, add=True)
    widget.bind("<Destroy>", _hide, add=True)


def setup_dialog_window(
    dialog: Any,
    parent: Any,
    default_w: int,
    default_h: int,
    min_w: int = 560,
    min_h: int = 500,
) -> None:
    """依螢幕解析度與高 DPI 縮放自適應設定對話框尺寸，並套用 Nexora 視窗圖示。"""
    sw = dialog.winfo_screenwidth()
    sh = dialog.winfo_screenheight()
    w = min(default_w, max(min_w, sw - 80)) if sw > 200 else default_w
    h = min(default_h, max(min_h, sh - 96)) if sh > 200 else default_h
    dialog.geometry(f"{w}x{h}")
    dialog.minsize(min_w, min_h)

    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "nexora.ico")
    parent_root = getattr(parent, "project_root", None)
    if isinstance(parent_root, Path):
        candidates.append(parent_root / "assets" / "nexora.ico")
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "nexora.ico")
    ico_path = next((p for p in candidates if p.is_file()), None)
    if ico_path is None:
        return

    ico_str = str(ico_path)

    def _apply_ico() -> None:
        if not dialog.winfo_exists():
            return
        try:
            dialog.iconbitmap(ico_str)
        except Exception:
            pass

    _apply_ico()
    dialog.after(200, _apply_ico)


ColorType = Union[str, Tuple[str, str]]


class FlatFrame(tkinter.Frame):
    """零 Canvas 的輕量容器與分隔線，自動跟隨 CustomTkinter 深／淺模式切換。"""

    def __init__(
        self,
        master: Any,
        fg_color: ColorType = BG_CARD,
        height: int = 0,
        width: int = 0,
        **kwargs: Any,
    ) -> None:
        from customtkinter.windows.widgets.appearance_mode import AppearanceModeTracker

        self._fg_color: ColorType = fg_color
        self._appearance_mode: int = AppearanceModeTracker.get_mode()
        tk_kwargs: dict[str, Any] = {
            "bg": self._resolve_color(fg_color),
            "highlightthickness": 0,
            "bd": 0,
        }
        if height > 0:
            tk_kwargs["height"] = height
        if width > 0:
            tk_kwargs["width"] = width
        tk_kwargs.update(kwargs)
        tkinter.Frame.__init__(self, master, **tk_kwargs)
        AppearanceModeTracker.add(self._set_appearance_mode, self)

    def _resolve_color(self, color: ColorType) -> str:
        if isinstance(color, (tuple, list)):
            return str(color[self._appearance_mode])
        return str(color)

    def _set_appearance_mode(self, mode_string: str) -> None:
        self._appearance_mode = 1 if mode_string.lower() == "dark" else 0
        if not self.winfo_exists():
            return
        tkinter.Frame.configure(self, bg=self._resolve_color(self._fg_color))
        try:
            from customtkinter.windows.widgets.core_widget_classes import CTkBaseClass

            for child in self.winfo_children():
                if isinstance(child, CTkBaseClass):
                    child.configure(bg_color=self._fg_color)
        except Exception:
            pass

    def configure(self, cnf: Optional[dict[str, Any]] = None, **kwargs: Any) -> Any:
        if "fg_color" in kwargs:
            self._fg_color = kwargs.pop("fg_color")
            kwargs["bg"] = self._resolve_color(self._fg_color)
        if cnf or kwargs:
            return tkinter.Frame.configure(self, cnf, **kwargs)
        return None

    def cget(self, key: str) -> Any:
        if key == "fg_color":
            return self._fg_color
        return tkinter.Frame.cget(self, key)

    def destroy(self) -> None:
        try:
            from customtkinter.windows.widgets.appearance_mode import AppearanceModeTracker

            AppearanceModeTracker.remove(self._set_appearance_mode)
        except Exception:
            pass
        tkinter.Frame.destroy(self)


class FlatLabel(tkinter.Label):
    """零 Canvas 的輕量文字標籤，支援 CustomTkinter 深／淺模式與高 DPI 字體／換行縮放。"""

    def __init__(
        self,
        master: Any,
        text: str = "",
        font: tuple[Any, ...] = (FONT_FAMILY, 13),
        fg_color: Optional[ColorType] = None,
        text_color: ColorType = TEXT_PRIMARY,
        anchor: str = "w",
        justify: str = "left",
        wraplength: int = 0,
        padx: int = 0,
        pady: int = 0,
        image: Any = None,
        compound: str = "left",
        **kwargs: Any,
    ) -> None:
        from customtkinter.windows.widgets.appearance_mode import AppearanceModeTracker
        from customtkinter.windows.widgets.scaling import ScalingTracker

        self._appearance_mode: int = AppearanceModeTracker.get_mode()
        self._widget_scaling: float = ScalingTracker.get_widget_scaling(master)
        self._font_spec: tuple[Any, ...] = font
        self._wraplength: int = int(wraplength)
        self._text_color: ColorType = text_color
        self._fg_color: ColorType = self._detect_fg(master, fg_color)
        self._ctk_image: Any = image
        self._compound: str = compound
        self._tk_photo: Any = None

        tk_kwargs: dict[str, Any] = {
            "text": text,
            "font": self._scale_font(font),
            "bg": self._resolve_color(self._fg_color),
            "fg": self._resolve_color(self._text_color),
            "anchor": anchor,
            "justify": justify,
            "wraplength": self._scale_px(self._wraplength) if self._wraplength > 0 else 0,
            "padx": padx,
            "pady": pady,
            "bd": 0,
            "highlightthickness": 0,
        }
        tk_kwargs.update(kwargs)
        tkinter.Label.__init__(self, master, **tk_kwargs)
        if self._ctk_image is not None:
            self._apply_image()
        AppearanceModeTracker.add(self._set_appearance_mode, self)
        ScalingTracker.add_widget(self._set_scaling, self)

    def _apply_image(self) -> None:
        if not self.winfo_exists():
            return
        if self._ctk_image is None:
            self._tk_photo = None
            tkinter.Label.configure(self, image="")
            return
        mode_str = "dark" if self._appearance_mode == 1 else "light"
        if hasattr(self._ctk_image, "create_scaled_photo_image"):
            self._tk_photo = self._ctk_image.create_scaled_photo_image(self._widget_scaling, mode_str)
        else:
            self._tk_photo = self._ctk_image
        tkinter.Label.configure(self, image=self._tk_photo, compound=self._compound)

    @staticmethod
    def _detect_fg(master: Any, fg_color: Optional[ColorType]) -> ColorType:
        if fg_color is not None and fg_color != "transparent":
            return fg_color
        try:
            parent_fg = master.cget("fg_color")
            if parent_fg and parent_fg != "transparent":
                return parent_fg
        except Exception:
            pass
        return BG_CARD

    def _resolve_color(self, color: ColorType) -> str:
        if isinstance(color, (tuple, list)):
            return str(color[self._appearance_mode])
        return str(color)

    def _scale_px(self, px: int) -> int:
        return max(0, int(round(px * self._widget_scaling)))

    def _scale_font(self, font: tuple[Any, ...]) -> tuple[Any, ...]:
        if len(font) == 1:
            return font
        size = -abs(round(int(font[1]) * self._widget_scaling))
        if len(font) == 2:
            return (font[0], size)
        return (font[0], size, *font[2:])

    def _set_appearance_mode(self, mode_string: str) -> None:
        self._appearance_mode = 1 if mode_string.lower() == "dark" else 0
        if not self.winfo_exists():
            return
        tkinter.Label.configure(
            self,
            bg=self._resolve_color(self._fg_color),
            fg=self._resolve_color(self._text_color),
        )
        if self._ctk_image is not None:
            self._apply_image()

    def _set_scaling(self, new_widget_scaling: float, _new_window_scaling: float) -> None:
        self._widget_scaling = new_widget_scaling
        if not self.winfo_exists():
            return
        tkinter.Label.configure(
            self,
            font=self._scale_font(self._font_spec),
            wraplength=self._scale_px(self._wraplength) if self._wraplength > 0 else 0,
        )
        if self._ctk_image is not None:
            self._apply_image()

    def configure(self, cnf: Optional[dict[str, Any]] = None, **kwargs: Any) -> Any:
        image_dirty = False
        if "image" in kwargs:
            self._ctk_image = kwargs.pop("image")
            image_dirty = True
        if "compound" in kwargs:
            self._compound = str(kwargs.pop("compound"))
            image_dirty = True
        if "fg_color" in kwargs:
            fg_val = kwargs.pop("fg_color")
            if fg_val is not None and fg_val != "transparent":
                self._fg_color = fg_val
                kwargs["bg"] = self._resolve_color(self._fg_color)
        if "text_color" in kwargs:
            self._text_color = kwargs.pop("text_color")
            kwargs["fg"] = self._resolve_color(self._text_color)
        if "font" in kwargs:
            self._font_spec = kwargs.pop("font")
            kwargs["font"] = self._scale_font(self._font_spec)
        if "wraplength" in kwargs:
            self._wraplength = int(kwargs.pop("wraplength"))
            kwargs["wraplength"] = self._scale_px(self._wraplength) if self._wraplength > 0 else 0
        res = tkinter.Label.configure(self, cnf, **kwargs) if (cnf or kwargs) else None
        if image_dirty:
            self._apply_image()
        return res

    def cget(self, key: str) -> Any:
        if key == "fg_color":
            return self._fg_color
        if key == "text_color":
            return self._text_color
        if key == "wraplength":
            return self._wraplength
        return tkinter.Label.cget(self, key)

    def destroy(self) -> None:
        try:
            from customtkinter.windows.widgets.appearance_mode import AppearanceModeTracker
            from customtkinter.windows.widgets.scaling import ScalingTracker

            AppearanceModeTracker.remove(self._set_appearance_mode)
            ScalingTracker.remove_widget(self._set_scaling, self)
        except Exception:
            pass
        tkinter.Label.destroy(self)


class FlatButton(FlatLabel):
    """零 Canvas 的輕量按鈕（單一 Win32 HWND），支援 Flexoki 深淺模式、懸停變色、邊框與停用狀態。"""

    def __init__(
        self,
        master: Any,
        text: str = "",
        command: Optional[Any] = None,
        font: tuple[Any, ...] = (FONT_FAMILY, 11),
        fg_color: ColorType = NEUTRAL_BTN,
        hover_color: ColorType = NEUTRAL_BTN_HOVER,
        text_color: ColorType = TEXT_PRIMARY,
        border_width: int = 0,
        border_color: ColorType = BORDER_CARD,
        padx: int = 10,
        pady: int = 4,
        state: str = "normal",
        anchor: str = "center",
        **kwargs: Any,
    ) -> None:
        self._command = command
        self._hover_color: ColorType = hover_color
        self._border_color: ColorType = border_color
        self._border_width: int = int(border_width)
        self._btn_state: str = state
        self._hovered: bool = False
        self._pressed: bool = False
        super().__init__(
            master,
            text=text,
            font=font,
            fg_color=fg_color,
            text_color=text_color,
            anchor=anchor,
            justify="center",
            padx=padx,
            pady=pady,
            cursor="hand2" if state == "normal" else "",
            **kwargs,
        )
        self._apply_button_visual()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _apply_button_visual(self) -> None:
        if not self.winfo_exists():
            return
        disabled = self._btn_state == "disabled"
        bg_src = self._hover_color if ((self._hovered or self._pressed) and not disabled) else self._fg_color
        fg_src = TEXT_MUTED if disabled else self._text_color
        bc = self._resolve_color(self._border_color)
        tkinter.Label.configure(
            self,
            bg=self._resolve_color(bg_src),
            fg=self._resolve_color(fg_src),
            highlightthickness=self._border_width,
            highlightbackground=bc,
            highlightcolor=bc,
            cursor="" if disabled else "hand2",
        )

    def _on_enter(self, _event: Any) -> None:
        if self._btn_state != "disabled":
            self._hovered = True
            self._apply_button_visual()

    def _on_leave(self, _event: Any) -> None:
        if self._hovered or self._pressed:
            self._hovered = False
            self._pressed = False
            self._apply_button_visual()

    def _on_press(self, _event: Any) -> None:
        if self._btn_state != "disabled":
            self._pressed = True
            self._apply_button_visual()

    def _on_release(self, event: Any) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._apply_button_visual()
        if not was_pressed or self._btn_state == "disabled" or self._command is None:
            return
        # 僅在放開游標仍位於按鈕範圍內時觸發，避免拖離誤點
        w = self.winfo_width()
        h = self.winfo_height()
        if 0 <= getattr(event, "x", 0) <= w and 0 <= getattr(event, "y", 0) <= h:
            self._command()

    def _set_appearance_mode(self, mode_string: str) -> None:
        self._appearance_mode = 1 if mode_string.lower() == "dark" else 0
        self._apply_button_visual()
        if self._ctk_image is not None:
            self._apply_image()

    def configure(self, cnf: Optional[dict[str, Any]] = None, **kwargs: Any) -> Any:
        visual_dirty = False
        if "hover_color" in kwargs:
            self._hover_color = kwargs.pop("hover_color")
            visual_dirty = True
        if "border_color" in kwargs:
            self._border_color = kwargs.pop("border_color")
            visual_dirty = True
        if "border_width" in kwargs:
            self._border_width = int(kwargs.pop("border_width"))
            visual_dirty = True
        if "state" in kwargs:
            self._btn_state = str(kwargs.pop("state"))
            if self._btn_state == "disabled":
                self._hovered = False
            visual_dirty = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "fg_color" in kwargs:
            self._fg_color = kwargs.pop("fg_color")
            visual_dirty = True
        if "text_color" in kwargs:
            self._text_color = kwargs.pop("text_color")
            visual_dirty = True
        res = super().configure(cnf, **kwargs)
        if visual_dirty:
            self._apply_button_visual()
        return res

    def cget(self, key: str) -> Any:
        if key == "state":
            return self._btn_state
        return super().cget(key)


class FlatCheckBox(FlatLabel):
    """零 Canvas 的輕量勾選方塊（單一 Win32 HWND），雙向同步 BooleanVar。"""

    def __init__(
        self,
        master: Any,
        variable: tkinter.BooleanVar,
        fg_color: ColorType = BG_CARD,
        accent_color: Optional[ColorType] = None,
        font_size: int = 16,
    ) -> None:
        self._var = variable
        self._accent_color: ColorType = accent_color if accent_color is not None else ACCENT
        super().__init__(
            master,
            text="☑" if bool(variable.get()) else "☐",
            font=(FONT_FAMILY, font_size),
            fg_color=fg_color,
            text_color=self._accent_color if bool(variable.get()) else TEXT_MUTED,
            anchor="center",
            padx=2,
            cursor="hand2",
        )
        self._trace_id = self._var.trace_add("write", self._on_var_changed)
        self.bind("<Button-1>", self._toggle)

    def _toggle(self, _event: Any) -> None:
        self._var.set(not bool(self._var.get()))

    def _on_var_changed(self, *_args: Any) -> None:
        if not self.winfo_exists():
            return
        checked = bool(self._var.get())
        self.configure(
            text="☑" if checked else "☐",
            text_color=self._accent_color if checked else TEXT_MUTED,
        )

    def set_accent_color(self, accent_color: ColorType) -> None:
        self._accent_color = accent_color
        self._on_var_changed()

    def destroy(self) -> None:
        try:
            self._var.trace_remove("write", self._trace_id)
        except Exception:
            pass
        super().destroy()
