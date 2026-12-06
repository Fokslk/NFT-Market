from __future__ import annotations

import ctypes
import sys
from typing import Dict, Tuple

import customtkinter as ctk

APP_NAME = "Cheapest NFT Market"
APP_VERSION = "3.1"

# ── design tokens ──────────────────────────────────────────────────────────
# A restrained, graphite-based product palette. The content (gift art, Stars
# prices) owns the colour; the chrome stays quiet. Dark and light themes use
# the same role names so every component is written once.

DARK: Dict[str, str] = {
    "BG": "#0E1116",
    "TITLEBAR": "#0B0E12",
    "SIDEBAR": "#0B0E12",
    "SURFACE": "#141920",
    "SURFACE_ALT": "#191F28",
    "CARD": "#141920",
    "CARD_HOVER": "#1C2330",
    "CARD_SOFT": "#11161D",
    "BORDER": "#2A3340",
    "BORDER_SOFT": "#202833",
    "TEXT": "#E8EDF4",
    "TEXT_SOFT": "#C0C9D6",
    "MUTED": "#8A95A6",
    "MUTED_DARK": "#7E8898",
    "ACCENT": "#4C8DFF",
    "ACCENT_HOVER": "#6BA3FF",
    "ACCENT_PRESSED": "#3A78E8",
    "ACCENT_TEXT": "#FFFFFF",
    "ACCENT_SOFT": "#16263F",
    "PRICE": "#E3B65C",
    "PRICE_SOFT": "#2A2213",
    "SUCCESS": "#4CC38A",
    "SUCCESS_SOFT": "#12281E",
    "WARNING": "#D9A441",
    "WARNING_SOFT": "#2A2113",
    "DANGER": "#F26B6B",
    "DANGER_HOVER": "#FF8585",
    "DANGER_FILL": "#B23A3A",
    "DANGER_FILL_HOVER": "#C34747",
    "DANGER_BG": "#2B1619",
    "DANGER_SOFT": "#2B1619",
    "INFO": "#4C8DFF",
    "FOCUS": "#7AAEFF",
    "SELECTION": "#1B2B45",
    "SIDEBAR_ACTIVE": "#1A2230",
    "CONTROL_ACTIVE": "#232C3A",
    "TOAST_BG": "#191F28",
    "TOAST_BORDER": "#303A48",
    "SHADOW": "#090B0F",
}

LIGHT: Dict[str, str] = {
    "BG": "#F4F6F9",
    "TITLEBAR": "#EEF1F5",
    "SIDEBAR": "#EEF1F5",
    "SURFACE": "#FFFFFF",
    "SURFACE_ALT": "#F7F9FB",
    "CARD": "#FFFFFF",
    "CARD_HOVER": "#EDF1F6",
    "CARD_SOFT": "#F2F5F8",
    "BORDER": "#D7DDE5",
    "BORDER_SOFT": "#E4E9EF",
    "TEXT": "#151A21",
    "TEXT_SOFT": "#3C4654",
    "MUTED": "#677386",
    "MUTED_DARK": "#6B7585",
    "ACCENT": "#2563EB",
    "ACCENT_HOVER": "#1D4ED8",
    "ACCENT_PRESSED": "#1E40AF",
    "ACCENT_TEXT": "#FFFFFF",
    "ACCENT_SOFT": "#E8F0FE",
    "PRICE": "#8A5A00",
    "PRICE_SOFT": "#FBF3E2",
    "SUCCESS": "#197A43",
    "SUCCESS_SOFT": "#E7F5EC",
    "WARNING": "#8A5A00",
    "WARNING_SOFT": "#FCF3E0",
    "DANGER": "#C43D3D",
    "DANGER_HOVER": "#A92F2F",
    "DANGER_FILL": "#B83232",
    "DANGER_FILL_HOVER": "#A32A2A",
    "DANGER_BG": "#FCEBEB",
    "DANGER_SOFT": "#FCEBEB",
    "INFO": "#2563EB",
    "FOCUS": "#2563EB",
    "SELECTION": "#E8F0FE",
    "SIDEBAR_ACTIVE": "#E3E8EF",
    "CONTROL_ACTIVE": "#FFFFFF",
    "TOAST_BG": "#FFFFFF",
    "TOAST_BORDER": "#D7DDE5",
    "SHADOW": "#C9CFD8",
}

# Default (dark) bindings. apply_theme() replaces these module attributes, but
# declaring them keeps static analysis honest and makes the module usable even
# before a theme has been applied.
BG = DARK["BG"]
TITLEBAR = DARK["TITLEBAR"]
SIDEBAR = DARK["SIDEBAR"]
SURFACE = DARK["SURFACE"]
SURFACE_ALT = DARK["SURFACE_ALT"]
CARD = DARK["CARD"]
CARD_HOVER = DARK["CARD_HOVER"]
CARD_SOFT = DARK["CARD_SOFT"]
BORDER = DARK["BORDER"]
BORDER_SOFT = DARK["BORDER_SOFT"]
TEXT = DARK["TEXT"]
TEXT_SOFT = DARK["TEXT_SOFT"]
MUTED = DARK["MUTED"]
MUTED_DARK = DARK["MUTED_DARK"]
ACCENT = DARK["ACCENT"]
ACCENT_HOVER = DARK["ACCENT_HOVER"]
ACCENT_PRESSED = DARK["ACCENT_PRESSED"]
ACCENT_TEXT = DARK["ACCENT_TEXT"]
ACCENT_SOFT = DARK["ACCENT_SOFT"]
PRICE = DARK["PRICE"]
PRICE_SOFT = DARK["PRICE_SOFT"]
SUCCESS = DARK["SUCCESS"]
SUCCESS_SOFT = DARK["SUCCESS_SOFT"]
WARNING = DARK["WARNING"]
WARNING_SOFT = DARK["WARNING_SOFT"]
DANGER = DARK["DANGER"]
DANGER_HOVER = DARK["DANGER_HOVER"]
DANGER_FILL = DARK["DANGER_FILL"]
DANGER_FILL_HOVER = DARK["DANGER_FILL_HOVER"]
DANGER_BG = DARK["DANGER_BG"]
DANGER_SOFT = DARK["DANGER_SOFT"]
INFO = DARK["INFO"]
FOCUS = DARK["FOCUS"]
SELECTION = DARK["SELECTION"]
SIDEBAR_ACTIVE = DARK["SIDEBAR_ACTIVE"]
CONTROL_ACTIVE = DARK["CONTROL_ACTIVE"]
TOAST_BG = DARK["TOAST_BG"]
TOAST_BORDER = DARK["TOAST_BORDER"]
SHADOW = DARK["SHADOW"]

# Geometry. Four-pixel rhythm, small radii: Fluent-adjacent, not capsule UI.
RADIUS = 6
RADIUS_SM = 4
RADIUS_LG = 8
PAD = 16
SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 20
SPACE_6 = 24

FONT_FAMILY = "Segoe UI"
FONT_DISPLAY = "Segoe UI"
MONO_FAMILY = "Consolas"

THEME_MODE = "system"
RESOLVED_THEME = "dark"


def _detect_system_theme() -> str:
    if sys.platform != "win32":
        return "dark"
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            key.Close()
        return "light" if int(value) else "dark"
    except Exception:
        return "dark"


def resolve_theme(mode: str) -> str:
    if mode in ("dark", "light"):
        return mode
    return _detect_system_theme()


def apply_theme(mode: str = "system") -> str:
    """Apply a palette to module-level tokens. Rebuild widgets afterwards."""
    global THEME_MODE, RESOLVED_THEME
    mode = mode if mode in ("system", "dark", "light") else "system"
    resolved = resolve_theme(mode)
    palette = DARK if resolved == "dark" else LIGHT
    globals().update(palette)
    THEME_MODE = mode
    RESOLVED_THEME = resolved
    return resolved


def is_dark() -> bool:
    return RESOLVED_THEME == "dark"


def theme_label(mode: str) -> str:
    return {"system": "Системная", "dark": "Тёмная", "light": "Светлая"}.get(
        mode, "Системная"
    )


def configure_fonts(root) -> None:
    """Pick Segoe UI Variable / Cascadia when the OS has them."""
    global FONT_FAMILY, FONT_DISPLAY, MONO_FAMILY
    try:
        import tkinter.font as tkfont

        families = set(tkfont.families(root))
    except Exception:
        return

    def pick(*candidates: str) -> str | None:
        for name in candidates:
            if name in families:
                return name
        return None

    FONT_FAMILY = pick("Segoe UI Variable Text", "Segoe UI") or "Segoe UI"
    FONT_DISPLAY = pick("Segoe UI Variable Display", "Segoe UI") or "Segoe UI"
    MONO_FAMILY = pick("Cascadia Mono", "Cascadia Code", "Consolas") or "Consolas"
    _FONT_CACHE.clear()


_FONT_CACHE: Dict[Tuple[str, int, str], ctk.CTkFont] = {}


def _font(family: str, size: int, weight: str) -> ctk.CTkFont:
    key = (family, int(size), weight)
    cached = _FONT_CACHE.get(key)
    if cached is None:
        cached = ctk.CTkFont(family=family, size=int(size), weight=weight)
        _FONT_CACHE[key] = cached
    return cached


def font(size: int = 11, weight: str = "normal") -> ctk.CTkFont:
    return _font(FONT_FAMILY, size, weight)


def display_font(size: int = 20, weight: str = "bold") -> ctk.CTkFont:
    return _font(FONT_DISPLAY, size, weight)


def mono_font(size: int = 10, weight: str = "normal") -> ctk.CTkFont:
    return _font(MONO_FAMILY, size, weight)


def mix_color(first: str, second: str, amount: float) -> str:
    """Interpolate two #rrggbb colours; amount 0 = first, 1 = second."""
    amount = max(0.0, min(1.0, float(amount)))

    def channel(value: str, index: int) -> int:
        return int(value[index : index + 2], 16)

    a = first.lstrip("#")
    b = second.lstrip("#")
    if len(a) != 6 or len(b) != 6:
        return first
    parts = []
    for index in (0, 2, 4):
        left = channel(a, index)
        right = channel(b, index)
        parts.append(f"{round(left + (right - left) * amount):02x}")
    return "#" + "".join(parts)


# ── icons ──────────────────────────────────────────────────────────────────
_ICON_CACHE: Dict[Tuple[str, int, str, float], ctk.CTkImage] = {}


def _draw_icon(draw, name: str, size: int, color: str, stroke: float) -> None:
    scale = size / 24.0
    width = max(1, int(round(stroke * scale)))

    def pt(x: float, y: float) -> Tuple[float, float]:
        return (x * scale, y * scale)

    def line(points, fill=color):
        draw.line([pt(*p) for p in points], fill=fill, width=width, joint="curve")

    def rect(box, radius=0.0):
        draw.rounded_rectangle(
            [pt(box[0], box[1]), pt(box[2], box[3])],
            radius=radius * scale,
            outline=color,
            width=width,
        )

    def circle(box):
        draw.ellipse(
            [pt(box[0], box[1]), pt(box[2], box[3])],
            outline=color,
            width=width,
        )

    def arc(box, start, end):
        draw.arc(
            [pt(box[0], box[1]), pt(box[2], box[3])],
            start=start,
            end=end,
            fill=color,
            width=width,
        )

    if name == "grid":
        rect((4, 4, 10.5, 10.5), 1.2)
        rect((13.5, 4, 20, 10.5), 1.2)
        rect((4, 13.5, 10.5, 20), 1.2)
        rect((13.5, 13.5, 20, 20), 1.2)
    elif name == "market":
        line([(3.5, 9), (12, 3.5), (20.5, 9)])
        line([(5.5, 9), (5.5, 19.5), (18.5, 19.5), (18.5, 9)])
        line([(9.5, 19.5), (9.5, 13), (14.5, 13), (14.5, 19.5)])
    elif name == "accounts":
        circle((8.5, 4, 13.5, 9))
        arc((4.5, 10.5, 17.5, 21), 210, 330)
        circle((15.5, 6, 19, 9.5))
        arc((14, 11.5, 21, 18), 210, 320)
    elif name == "settings":
        for y, knob in ((6, 9), (12, 15), (18, 7)):
            line([(4, y), (20, y)])
            circle((knob - 2, y - 2, knob + 2, y + 2))
    elif name == "search":
        circle((4, 4, 14.5, 14.5))
        line([(14, 14), (20, 20)])
    elif name == "close":
        line([(6, 6), (18, 18)])
        line([(18, 6), (6, 18)])
    elif name == "refresh":
        arc((4, 4, 20, 20), 35, 315)
        line([(16.5, 3.5), (20, 4), (19.5, 7.5)])
    elif name == "external":
        rect((4, 9, 15, 20), 1.5)
        line([(12, 4), (20, 4), (20, 12)])
        line([(11, 13), (20, 4)])
    elif name == "chevron-down":
        line([(7, 10), (12, 15), (17, 10)])
    elif name == "chevron-up":
        line([(7, 14), (12, 9), (17, 14)])
    elif name == "chevron-right":
        line([(9.5, 6.5), (15, 12), (9.5, 17.5)])
    elif name == "plus":
        line([(12, 5), (12, 19)])
        line([(5, 12), (19, 12)])
    elif name == "trash":
        line([(5, 7), (19, 7)])
        line([(9, 7), (9, 4.5), (15, 4.5), (15, 7)])
        line([(7, 7), (8, 20), (16, 20), (17, 7)])
        line([(10.5, 10.5), (10.5, 16.5)])
        line([(13.5, 10.5), (13.5, 16.5)])
    elif name == "sun":
        circle((8, 8, 16, 16))
        for a, b in (
            ((12, 2.5), (12, 5)),
            ((12, 19), (12, 21.5)),
            ((2.5, 12), (5, 12)),
            ((19, 12), (21.5, 12)),
            ((5.3, 5.3), (7, 7)),
            ((17, 17), (18.7, 18.7)),
            ((18.7, 5.3), (17, 7)),
            ((7, 17), (5.3, 18.7)),
        ):
            line([a, b])
    elif name == "moon":
        draw.ellipse([pt(5.2, 4.2), pt(19.2, 20.2)], fill=color)
        draw.ellipse([pt(9.4, 1.2), pt(23.4, 16.2)], fill=(0, 0, 0, 0))
    elif name == "more":
        for x in (6, 12, 18):
            draw.ellipse(
                [pt(x - 1.3, 10.7), pt(x + 1.3, 13.3)],
                fill=color,
            )
    elif name == "check":
        line([(5, 12), (10, 17), (19, 7)])
    elif name == "minimize":
        line([(6, 12), (18, 12)])
    elif name == "maximize":
        rect((6, 6, 18, 18), 1.5)
    elif name == "restore":
        rect((4.5, 8, 15.5, 19), 1.5)
        line([(8.5, 8), (8.5, 5.5), (19.5, 5.5), (19.5, 16)])
    elif name == "stop":
        draw.rounded_rectangle(
            [pt(7, 7), pt(17, 17)],
            radius=1.4 * scale,
            fill=color,
        )
    elif name == "pause":
        line([(8, 5), (8, 19)])
        line([(16, 5), (16, 19)])
    elif name == "play":
        line([(7, 4.5), (19, 12), (7, 19.5), (7, 4.5)])
    elif name == "bolt":
        line([(13.5, 3.5), (6.5, 13.5), (11.5, 13.5), (10.5, 20.5), (17.5, 10.5), (12.5, 10.5), (13.5, 3.5)])
    elif name == "sliders":
        line([(4, 7), (20, 7)])
        line([(4, 12), (20, 12)])
        line([(4, 17), (20, 17)])
        for x, y in ((9, 7), (15, 12), (7, 17)):
            draw.ellipse([pt(x - 2.2, y - 2.2), pt(x + 2.2, y + 2.2)], fill=color)
    elif name == "folder":
        line([(3.5, 6.5), (10, 6.5), (12, 9), (20.5, 9)])
        rect((3.5, 6.5, 20.5, 19), 1.5)
    elif name == "key":
        circle((5, 8.5, 12, 15.5))
        line([(11, 13.5), (19.5, 5)])
        line([(16.5, 8), (19.5, 11)])
        line([(14.5, 10), (17, 12.5)])
    elif name == "shield":
        line([(12, 3.5), (20, 6.5), (20, 12), (17.5, 17), (12, 20.5), (6.5, 17), (4, 12), (4, 6.5), (12, 3.5)])
    elif name == "database":
        draw.ellipse([pt(4, 3.5), pt(20, 8)], outline=color, width=width)
        line([(4, 6), (4, 18)])
        line([(20, 6), (20, 18)])
        arc((4, 14, 20, 22), 0, 180)
        line([(4, 12), (20, 12)])
    elif name == "clock":
        circle((4, 4, 20, 20))
        line([(12, 7.5), (12, 12.5), (15.5, 14.5)])
    elif name == "star":
        line([(12, 3.5), (14.7, 9.2), (21, 10.1), (16.4, 14.6), (17.5, 21), (12, 18), (6.5, 21), (7.6, 14.6), (3, 10.1), (9.3, 9.2), (12, 3.5)])
    elif name == "tag":
        line([(4, 4), (12.5, 4), (20, 11.5), (11.5, 20), (4, 12.5), (4, 4)])
        draw.ellipse([pt(7.5, 7.5), pt(9.5, 9.5)], fill=color)
    elif name == "arrow-up-right":
        line([(7, 17), (17, 7)])
        line([(9.5, 7), (17, 7), (17, 14.5)])
    elif name == "info":
        circle((4, 4, 20, 20))
        line([(12, 10.5), (12, 17)])
        draw.ellipse([pt(11, 6.5), pt(13, 8.5)], fill=color)
    elif name == "check-circle":
        circle((4, 4, 20, 20))
        line([(7.5, 12), (10.8, 15.3), (16.5, 9)])
    elif name == "copy":
        rect((8, 8, 20, 20), 1.5)
        line([(5, 16), (4, 16), (4, 4), (16, 4), (16, 5)])
    elif name == "link":
        line([(9, 15), (15, 9)])
        arc((3, 8, 12, 17), 90, 270)
        arc((12, 7, 21, 16), 270, 90)
    elif name == "alert":
        line([(12, 3.5), (21, 20), (3, 20), (12, 3.5)])
        line([(12, 9), (12, 14.5)])
        circle((11, 16.5, 13, 18.5))
    elif name == "gift":
        rect((4, 10, 20, 20), 1.5)
        line([(4, 14), (20, 14)])
        line([(12, 10), (12, 20)])
        arc((3, 4, 11, 11), 300, 120)
        arc((13, 4, 21, 11), 60, 240)
    else:
        circle((5, 5, 19, 19))


def icon(name: str, size: int = 16, color: str | None = None, stroke: float = 1.6):
    """Return a crisp CTkImage line icon, cached per color/size."""
    from PIL import Image, ImageDraw

    color = color or TEXT_SOFT
    key = (name, int(size), color, round(float(stroke), 1))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    pixels = int(size) * scale
    image = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    _draw_icon(draw, name, pixels, color, float(stroke))
    image = image.resize((int(size), int(size)), Image.Resampling.LANCZOS)
    result = ctk.CTkImage(light_image=image, dark_image=image, size=(int(size), int(size)))
    _ICON_CACHE[key] = result
    return result


_MARK_CACHE: Dict[Tuple[int, str, str], ctk.CTkImage] = {}


def app_icon_pixels(size: int = 64):
    """Opaque app icon for the taskbar and Alt+Tab switcher."""
    from PIL import Image, ImageDraw

    pixels = int(size) * 4
    image = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (0, 0, pixels - 1, pixels - 1),
        radius=int(pixels * 0.22),
        fill=ACCENT,
    )

    def p(x, y):
        return (x * pixels / 24.0, y * pixels / 24.0)

    ink = ACCENT_TEXT
    width = max(1, int(round(1.7 * pixels / 24.0)))
    draw.rounded_rectangle(
        (*p(5, 10.5), *p(19, 19.5)),
        radius=1.5 * pixels / 24.0,
        outline=ink,
        width=width,
    )
    draw.line([p(5, 14), p(19, 14)], fill=ink, width=width)
    draw.line([p(12, 10.5), p(12, 19.5)], fill=ink, width=width)
    draw.arc((*p(3.5, 4.5), *p(11.5, 11.5)), start=300, end=120, fill=ink, width=width)
    draw.arc((*p(12.5, 4.5), *p(20.5, 11.5)), start=60, end=240, fill=ink, width=width)
    return image.resize((int(size), int(size)), Image.Resampling.LANCZOS)


def app_mark(size: int = 28, accent: str | None = None, ink: str | None = None):
    """Small rounded-square app mark with a gift glyph."""
    from PIL import Image, ImageDraw

    accent = accent or ACCENT
    ink = ink or ACCENT_TEXT
    key = (int(size), accent, ink)
    cached = _MARK_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    pixels = int(size) * scale
    image = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (0, 0, pixels - 1, pixels - 1),
        radius=int(pixels * 0.24),
        fill=accent,
    )

    def p(x, y):
        return (x * pixels / 24.0, y * pixels / 24.0)

    width = max(1, int(round(1.6 * scale)))
    draw.rounded_rectangle(
        (*p(5, 10.5), *p(19, 19.5)),
        radius=1.5 * scale,
        outline=ink,
        width=width,
    )
    draw.line([p(5, 14), p(19, 14)], fill=ink, width=width)
    draw.line([p(12, 10.5), p(12, 19.5)], fill=ink, width=width)
    draw.arc(
        (*p(3.5, 4.5), *p(11.5, 11.5)),
        start=300,
        end=120,
        fill=ink,
        width=width,
    )
    draw.arc(
        (*p(12.5, 4.5), *p(20.5, 11.5)),
        start=60,
        end=240,
        fill=ink,
        width=width,
    )

    image = image.resize((int(size), int(size)), Image.Resampling.LANCZOS)
    result = ctk.CTkImage(light_image=image, dark_image=image, size=(int(size), int(size)))
    _MARK_CACHE[key] = result
    return result


# ── Windows integration ────────────────────────────────────────────────────


def _colorref(hex_color: str) -> int:
    value = hex_color.lstrip("#")
    r = int(value[0:2], 16)
    g = int(value[2:4], 16)
    b = int(value[4:6], 16)
    return r | (g << 8) | (b << 16)


def apply_windows_chrome(window, dark: bool) -> None:
    """Theme the native Windows caption, corners and border. Safe on Win10."""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwm = ctypes.windll.dwmapi

        def set_int(attribute: int, value: int) -> None:
            data = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)
            )

        set_int(20, 1 if dark else 0)  # immersive dark mode
        set_int(33, 2)  # rounded corners
        set_int(34, _colorref(BORDER))
        set_int(35, _colorref(BG))
        set_int(36, _colorref(TEXT))
    except Exception:
        pass


def virtual_screen_bounds() -> Tuple[int, int, int, int]:
    if sys.platform == "win32":
        try:
            get = ctypes.windll.user32.GetSystemMetrics
            x, y = get(76), get(77)
            width, height = get(78), get(79)
            if width > 0 and height > 0:
                return x, y, width, height
        except Exception:
            pass
    return 0, 0, 1920, 1080


def primary_work_area() -> Tuple[int, int, int, int]:
    """Taskbar-aware work area of the primary monitor, in physical pixels."""
    if sys.platform == "win32":
        try:
            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = _RECT()
            if ctypes.windll.user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(rect), 0
            ):
                width = rect.right - rect.left
                height = rect.bottom - rect.top
                if width > 0 and height > 0:
                    return rect.left, rect.top, width, height
        except Exception:
            pass
    return virtual_screen_bounds()


class _WinRect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _WinRect),
        ("rcWork", _WinRect),
        ("dwFlags", ctypes.c_ulong),
    ]


def monitor_rects_for_hwnd(hwnd: int):
    """Return ``(rcMonitor, rcWork)`` for an HWND, or ``None``."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        user32.GetMonitorInfoW.restype = ctypes.c_bool
        user32.GetMonitorInfoW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_MonitorInfo),
        ]
        monitor = user32.MonitorFromWindow(ctypes.c_void_p(int(hwnd)), 2)
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if monitor and user32.GetMonitorInfoW(
            ctypes.c_void_p(monitor), ctypes.byref(info)
        ):
            return info.rcMonitor, info.rcWork
    except Exception:
        pass
    return None


def _monitor_rects_for_window(window):
    """Return ``(monitor, work)`` rectangles for the window's monitor."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        hwnd = int(user32.GetParent(window.winfo_id()) or window.winfo_id())
    except Exception:
        try:
            hwnd = int(window.winfo_id())
        except Exception:
            return None
    return monitor_rects_for_hwnd(hwnd)


def _rect_size(rect) -> Tuple[int, int, int, int]:
    return (
        int(rect.left),
        int(rect.top),
        int(rect.right - rect.left),
        int(rect.bottom - rect.top),
    )


def monitor_bounds_for_window(window) -> Tuple[int, int, int, int]:
    """Full bounds of the monitor that currently hosts ``window``."""
    rects = _monitor_rects_for_window(window)
    if rects is not None:
        bounds = _rect_size(rects[0])
        if bounds[2] > 0 and bounds[3] > 0:
            return bounds
    return virtual_screen_bounds()


def work_area_for_window(window) -> Tuple[int, int, int, int]:
    """Taskbar-aware work area of the monitor that hosts ``window``."""
    rects = _monitor_rects_for_window(window)
    if rects is not None:
        bounds = _rect_size(rects[1])
        if bounds[2] > 0 and bounds[3] > 0:
            return bounds
    return primary_work_area()


def clamp_position(
    x: int, y: int, width: int, height: int, margin: int = 12
) -> Tuple[int, int]:
    left, top, vw, vh = virtual_screen_bounds()
    right = left + vw
    bottom = top + vh
    x = max(left + margin, min(int(x), right - width - margin))
    y = max(top + margin, min(int(y), bottom - height - margin))
    return x, y


def add_focus_ring(widget, color: str | None = None) -> None:
    """Keyboard focus border for buttons and fields."""
    color = color or FOCUS
    try:
        base_width = int(widget.cget("border_width") or 0)
    except Exception:
        base_width = 0
    try:
        base_color = widget.cget("border_color")
    except Exception:
        base_color = BORDER_SOFT

    def on_focus(_event=None):
        focus_color = color
        try:
            variant = getattr(widget, "_variant", "")
            fg = widget.cget("fg_color")
            filled = variant in ("primary", "danger")
            if isinstance(fg, str):
                filled = filled or fg.upper() in {
                    ACCENT.upper(),
                    DANGER_FILL.upper(),
                    DANGER_FILL_HOVER.upper(),
                }
            if filled:
                focus_color = TEXT
        except Exception:
            pass
        try:
            widget.configure(
                border_width=max(2, base_width), border_color=focus_color
            )
        except Exception:
            pass

    def on_blur(_event=None):
        try:
            widget.configure(border_width=base_width, border_color=base_color)
        except Exception:
            pass

    targets = [widget]
    for attr in ("_canvas", "_entry"):
        child = getattr(widget, attr, None)
        if child is not None:
            targets.append(child)
    focus_target = targets[-1]

    for target in targets:
        try:
            target.bind("<FocusIn>", on_focus, add="+")
            target.bind("<FocusOut>", on_blur, add="+")
        except Exception:
            pass
    try:
        focus_target.bind("<Key-F6>", lambda _e: None, add="+")
    except Exception:
        pass
