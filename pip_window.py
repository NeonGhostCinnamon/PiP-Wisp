"""
PiP-Wisp - Windows picture-in-picture (PiP) tool.

Look: the Will o' Cinnamon palette from the FFXIV plugins (grey-violet panes, glass cards,
pink accent, Nunito Black headings with one pink word). Themes can be switched or made by hand.

Windows:
  - Panel: one control window with three tabs (Picture, Settings, Theme). It has no taskbar button;
    it lives in the notification area (tray). Minimise hides it to the tray; the X asks first.
  - PiP windows: borderless, always-on-top live mirrors. You can open as many as you like.

The mirror uses the Desktop Window Manager (DWM) thumbnail API, so it is drawn by the GPU
and costs very little CPU. Cropping only changes the source rectangle; the original window
is not touched.

Using it
  Select window : pick the window for the active PiP (double-click, search or Enter).
  New PiP       : open another picture; it gets its own window.
  Move the PiP  : drag the picture.
  Resize        : drag a corner. Shift keeps the aspect ratio, Alt resizes from the centre,
                  Ctrl crops instead of scaling.
  Zoom          : -10% / +10%, Ctrl + mouse wheel, or type a size and press Apply.
  Crop          : press "Crop", drag a box over the picture, then "Apply crop" (Enter).
                  Esc cancels.
  Right-click   : a menu for that PiP (crop, zoom, settings, close).

Requires Windows 10/11. Run with Python 3 (tkinter included), or use the packaged PiP-Wisp.exe.
"""

import ctypes
import json
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from ctypes import wintypes
import tkinter as tk
from tkinter import colorchooser
from tkinter import font as tkfont
from tkinter import messagebox

try:  # the notification-area icon; the app still runs without it
    import pystray
    from PIL import Image as PILImage
except ImportError:
    pystray = None

VERSION = "2.1"
WEBSITE_URL = "https://will-o-cinnamon.com"
GITHUB_URL = "https://github.com/NeonGhostCinnamon/PiP-Wisp"
UPDATE_API = "https://api.github.com/repos/NeonGhostCinnamon/PiP-Wisp/releases/latest"


def version_tuple(text):
    """'v2.10.1' -> (2, 10, 1), so 2.10 is newer than 2.9."""
    parts = []
    for part in text.lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)

# ---------------------------------------------------------------- settings

SETTINGS_FILE = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "PiP-Wisp", "settings.json")

DEFAULT_SETTINGS = {
    "theme": "Cinnamon",
    "custom_themes": {},
    "default_width": 480,
    "default_on_top": True,
    "auto_close_pip": False,
    "start_hidden": False,
    "confirm_exit": True,
    "start_with_windows": False,
    "ctrl_aspect": "Shift",     # keep aspect while resizing
    "ctrl_centre": "Alt",       # resize from the centre
    "ctrl_crop": "Ctrl",        # crop instead of scale while resizing
    "ctrl_zoom": "Ctrl",        # wheel zooms only while this key is held
}


def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            settings.update(data)
    except (OSError, ValueError):
        pass
    return settings


def save_settings(settings):
    try:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass  # not being able to save a choice should never stop the app


def save_setting(key, value):
    settings = load_settings()
    settings[key] = value
    save_settings(settings)


# ---------------------------------------------------------------- Win32 setup

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("rcDestination", RECT),
        ("rcSource", RECT),
        ("opacity", ctypes.c_ubyte),
        ("fVisible", wintypes.BOOL),
        ("fSourceClientAreaOnly", wintypes.BOOL),
    ]


DWM_TNP_RECTDESTINATION = 0x1
DWM_TNP_RECTSOURCE = 0x2
DWM_TNP_OPACITY = 0x4
DWM_TNP_VISIBLE = 0x8
DWMWA_CLOAKED = 14
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR = 35

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]

gdi32.AddFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
gdi32.AddFontResourceExW.restype = ctypes.c_int

dwmapi.DwmRegisterThumbnail.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)]
dwmapi.DwmRegisterThumbnail.restype = ctypes.c_long
dwmapi.DwmUnregisterThumbnail.argtypes = [ctypes.c_void_p]
dwmapi.DwmUnregisterThumbnail.restype = ctypes.c_long
dwmapi.DwmUpdateThumbnailProperties.argtypes = [ctypes.c_void_p, ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES)]
dwmapi.DwmUpdateThumbnailProperties.restype = ctypes.c_long
dwmapi.DwmQueryThumbnailSourceSize.argtypes = [ctypes.c_void_p, ctypes.POINTER(SIZE)]
dwmapi.DwmQueryThumbnailSourceSize.restype = ctypes.c_long
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
SW_MINIMIZE = 6
WS_EX_APPWINDOW = 0x00040000
LWA_ALPHA = 0x2
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


def check_hr(hr, what):
    if hr < 0:
        raise OSError(f"{what} failed: 0x{hr & 0xFFFFFFFF:08X}")


def top_level_hwnd(hwnd):
    """Walk up to the real top-level window. DWM rejects Tk's inner child windows.

    GA_ROOT walks parent windows only. GetParent would also climb to the owner of an
    owned dialog (such as the Theme window), styling the panel instead of the dialog."""
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    return user32.GetAncestor(hwnd, 2) or hwnd   # 2 = GA_ROOT


def list_windows(exclude):
    """Return [(hwnd, title)] for visible, titled, non-cloaked top-level windows."""
    results = []

    @WNDENUMPROC
    def callback(hwnd, _lparam):
        if hwnd in exclude or not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        cloaked = wintypes.DWORD(0)
        dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:  # hidden UWP / virtual-desktop ghosts
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if buf.value in ("PiP-Wisp", ""):
            return True
        results.append((hwnd, buf.value))
        return True

    user32.EnumWindows(callback, 0)
    return results


def dark_titlebar(window, bar_colour):
    """Dark title bar in the theme's colours (Windows 11; ignored elsewhere)."""
    try:
        window.update_idletasks()             # the window must exist on screen before DWM styles it
        hwnd = top_level_hwnd(window.winfo_id())
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark))
        rgb = int(bar_colour[1:], 16)
        bgr = ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)  # COLORREF
        caption = ctypes.c_int(bgr)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(caption), ctypes.sizeof(caption))
    except Exception:
        pass


# ---------------------------------------------------------------- themes

def _rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def mix(a, b, t):
    """Blend two #RRGGBB colours: t=0 gives a, t=1 gives b."""
    return "#%02X%02X%02X" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def is_light(colour):
    r, g, b = (x / 255 for x in _rgb(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5


# The Cinnamon palette is the Will o' Cinnamon look from the FFXIV plugins.
BUILTIN_THEMES = {
    "Cinnamon": {
        "bg": "#2B2B34", "bar": "#22222A", "card": "#2F2F39", "btn": "#393944", "btn_hover": "#45454F",
        "btn_pressed": "#50505B", "input": "#24242C", "border": "#4A4A55", "text": "#DCD8D8",
        "muted": "#B5B3BA", "dim": "#8C8A96", "accent": "#FF7EB6", "accent_hover": "#FFA0CD",
        "accent_pressed": "#F069A5", "on_accent": "#261E2A", "spark": "#FFD1E8", "bad": "#E0655F",
    },
}

# Theme names in the order they are listed.
BUILTIN_NAMES = ("Cinnamon", "Dark", "Light")

# Base colours behind Cinnamon, used when someone starts a new theme from it.
BUILTIN_BASE = {
    "Cinnamon": {"bg": "#2B2B34", "card": "#2F2F39", "text": "#DCD8D8", "muted": "#B5B3BA", "accent": "#FF7EB6", "border": "#4A4A55"},
}

# The six colours a custom theme is built from, with the names shown in the editor.
BASE_KEYS = (("bg", "Background"), ("card", "Cards"), ("text", "Text"),
             ("muted", "Secondary text"), ("accent", "Accent"), ("border", "Borders"))


def windows_accent():
    """The accent colour set in Windows (Settings > Personalisation > Colours)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            value, _ = winreg.QueryValueEx(key, "ColorizationColor")
        return "#%06X" % (value & 0xFFFFFF)     # the top byte is alpha; the rest is RGB
    except Exception:
        return "#0078D4"


def windows_base(name):
    """Surface colours for Dark and Light, with the accent taken from Windows."""
    accent = windows_accent()
    if name == "Dark":
        return {"bg": "#202020", "card": "#2B2B2B", "text": "#FFFFFF", "muted": "#C5C5C5",
                "accent": accent, "border": "#3A3A3A"}
    return {"bg": "#F3F3F3", "card": "#FFFFFF", "text": "#1A1A1A", "muted": "#5C5C5C",
            "accent": accent, "border": "#D1D1D1"}


def derive(base):
    """Full palette from the six base colours."""
    bg, card, text = base["bg"], base["card"], base["text"]
    muted, accent, border = base["muted"], base["accent"], base["border"]
    return {
        "bg": bg, "bar": mix(bg, "#000000", 0.12), "card": card,
        "btn": mix(card, text, 0.07), "btn_hover": mix(card, text, 0.13), "btn_pressed": mix(card, text, 0.20),
        "input": mix(card, "#000000", 0.12), "border": border, "text": text, "muted": muted,
        "dim": mix(muted, bg, 0.35), "accent": accent,
        "accent_hover": mix(accent, "#FFFFFF", 0.25), "accent_pressed": mix(accent, "#000000", 0.12),
        "on_accent": "#261E2A" if is_light(accent) else "#FFFFFF",
        "spark": mix(accent, "#FFFFFF", 0.6), "bad": "#E0655F",
    }


def palette_for(name, settings):
    if name in ("Dark", "Light"):
        return derive(windows_base(name))
    if name == "Cinnamon":
        return BUILTIN_THEMES["Cinnamon"]
    custom = settings.get("custom_themes", {})
    if name in custom:
        return derive(custom[name])
    return BUILTIN_THEMES["Cinnamon"]


def base_for(name, settings):
    """Starting colours when editing a theme."""
    if name in ("Dark", "Light"):
        return windows_base(name)
    if name == "Cinnamon":
        return dict(BUILTIN_BASE["Cinnamon"])
    return dict(settings.get("custom_themes", {}).get(name, BUILTIN_BASE["Cinnamon"]))


# Palette key -> the module-level colour name the widgets use.
PALETTE_GLOBALS = (
    ("bg", "BG"), ("bar", "BAR_BG"), ("card", "CARD_BG"), ("btn", "BTN_BG"), ("btn_hover", "BTN_HOVER"),
    ("btn_pressed", "BTN_PRESSED"), ("input", "INPUT_BG"), ("border", "BORDER"), ("text", "TEXT"),
    ("muted", "TEXT_MUTED"), ("dim", "TEXT_DIM"), ("accent", "PINK"), ("accent_hover", "PINK_HOVER"),
    ("accent_pressed", "PINK_PRESSED"), ("on_accent", "ON_PINK"), ("spark", "SPARK"), ("bad", "BAD"),
)


def apply_palette(palette):
    for key, name in PALETTE_GLOBALS:
        globals()[name] = palette[key]


apply_palette(BUILTIN_THEMES["Cinnamon"])

CORNER = 18               # px from a PiP corner that counts as a resize grab
MODIFIER_KEYS = ("Shift", "Ctrl", "Alt", "None")
MODIFIER_BITS = {"Shift": (0x0001,), "Ctrl": (0x0004,), "Alt": (0x0008, 0x20000)}


def mod_on(state, name):
    """True when the key chosen for an action is held. 'None' means the action has no key."""
    return any(state & bit for bit in MODIFIER_BITS.get(name, ()))
DRAG_THRESHOLD = 4        # px a press must move before it counts as a drag, not a click

XBTN = 26                 # size of the close button that appears on a PiP when hovered
WIN_W = 440               # panel width (fixed, like a tool window)
CARD_PAD = 14
CARD_RADIUS = 0           # square corners: small curves step visibly on screen
BTN_RADIUS = 0

# Fonts. Replaced by Nunito Black for headings and buttons once the bundled font loads.
FAM = "Segoe UI"
HEAD_FAM = "Segoe UI"
UI = (FAM, 9)
UI_BOLD = (FAM, 9, "bold")
SMALL = (FAM, 8)
SECTION = (FAM, 8, "bold")
HEAD = (HEAD_FAM, 16)
HEAD_SMALL = (HEAD_FAM, 12)
BTN = (HEAD_FAM, 9)


def resource_path(name):
    """Find a bundled file: next to this script, or inside the PyInstaller exe."""
    import sys
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def load_wisp_font():
    """Load Nunito-Black.ttf for this process only and point the heading/button fonts at it."""
    global HEAD_FAM, HEAD, HEAD_SMALL, BTN
    path = resource_path("Nunito-Black.ttf")
    if os.path.exists(path) and gdi32.AddFontResourceExW(path, 0x10, None) > 0:  # FR_PRIVATE
        HEAD_FAM = "Nunito Black"
    HEAD = (HEAD_FAM, 16)
    HEAD_SMALL = (HEAD_FAM, 12)
    BTN = (HEAD_FAM, 9)


# ---------------------------------------------------------------- drawing helpers

def rrect(canvas, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle: a plain polygon whose corners are sampled arcs.

    tkinter has no native rounded rectangle, and its smoothed polygons leave stray
    fragments along straight edges, so the corners are drawn explicitly instead."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    if r < 1:
        return canvas.create_rectangle(x1, y1, x2, y2, **kw)   # square corners: the cleanest edge
    steps = 8
    pts = []
    for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                          (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return canvas.create_polygon(pts, **kw)


def star_points(cx, cy, r, angle=0.0):
    """Four-point star outline, turned by angle (radians). Used for the sparkles."""
    rw = r * 0.22
    pts = []
    for i in range(8):
        a = angle + i * math.pi / 4
        rad = r if i % 2 == 0 else rw
        pts += [cx + rad * math.cos(a), cy + rad * math.sin(a)]
    return pts


# ---------------------------------------------------------------- widgets

def draw_theme_icon(canvas, name, cx, cy, r, bg):
    """Small picture for a built-in theme: a cinnamon roll, a moon or a sun. bg is the colour behind it."""
    if name == "Dark":
        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=TEXT, outline="")
        canvas.create_oval(cx - r + 0.45 * r, cy - r - 0.25 * r, cx + r + 0.45 * r, cy + r - 0.25 * r,
                           fill=bg, outline="")          # the bite that makes the crescent
    elif name == "Light":
        canvas.create_oval(cx - 0.5 * r, cy - 0.5 * r, cx + 0.5 * r, cy + 0.5 * r, fill="#FFC24A", outline="")
        for i in range(8):
            a = i * math.pi / 4
            canvas.create_line(cx + 0.75 * r * math.cos(a), cy + 0.75 * r * math.sin(a),
                               cx + r * math.cos(a), cy + r * math.sin(a), fill="#FFC24A", width=2)
    else:  # Cinnamon: the website icon
        draw_site_icon(canvas, cx, cy)


_site_icon = None   # kept alive here, or Tk drops the picture


def draw_site_icon(canvas, cx, cy):
    global _site_icon
    if _site_icon is None:
        _site_icon = tk.PhotoImage(file=resource_path("site-icon.png"))
    canvas.create_image(cx, cy, image=_site_icon)


def theme_icon(name):
    """The icon for a theme name, ready to pass to Button(icon=...)."""
    return lambda canvas, cx, cy, r, bg: draw_theme_icon(canvas, name, cx, cy, r, bg)


class Button(tk.Canvas):
    """Flat button. primary = accent fill with dark text; otherwise a secondary button.
    icon, if given, is drawn at the left of the text (see theme_icon)."""

    def __init__(self, parent, text, command, primary=False, bg=None, height=34, width=None, icon=None):
        super().__init__(parent, height=height, width=width or 1, bg=bg or CARD_BG,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.text = text
        self.command = command
        self.primary = primary
        self.icon = icon
        self.hover = False
        self.down = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    def set_text(self, text):
        self.text = text
        self._draw()

    def _enter(self, _e):
        self.hover = True
        self._draw()

    def _leave(self, _e):
        self.hover = False
        self.down = False
        self._draw()

    def _press(self, _e):
        self.down = True
        self._draw()

    def _release(self, _e):
        was_down = self.down
        self.down = False
        self._draw()
        if was_down and self.hover and self.command:
            self.command()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        if self.primary:
            fill = PINK_PRESSED if self.down else PINK_HOVER if self.hover else PINK
            edge, fg = fill, ON_PINK
        else:
            fill = BTN_PRESSED if self.down else BTN_HOVER if self.hover else BTN_BG
            edge, fg = (PINK if self.hover else BORDER), TEXT
        rrect(self, 0, 0, w - 1, h - 1, BTN_RADIUS, fill=fill, outline=edge)
        if self.icon:
            self.icon(self, 20, h / 2, 7, fill)
            self.create_text(w / 2 + 12, h / 2, text=self.text, fill=fg, font=BTN)
        else:
            self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=BTN)


class Switch(tk.Canvas):
    """Pill toggle that is tied to a BooleanVar."""

    WIDTH, HEIGHT = 40, 22

    def __init__(self, parent, var, command=None, bg=None):
        super().__init__(parent, width=self.WIDTH, height=self.HEIGHT, bg=bg or CARD_BG,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.var = var
        self.command = command
        self.bind("<Button-1>", lambda e: self.toggle())
        self._trace = var.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", self._forget, add="+")
        self._draw()

    def _forget(self, e):
        if e.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except Exception:
                pass

    def toggle(self):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _draw(self):
        self.delete("all")
        on = self.var.get()
        w, h = self.WIDTH, self.HEIGHT
        rrect(self, 1, 1, w - 1, h - 1, h / 2 - 1, fill=PINK if on else BTN_BG,
              outline=PINK if on else BORDER)
        kx = w - h + 3 if on else 3
        self.create_oval(kx, 3, kx + h - 6, h - 3, fill=ON_PINK if on else TEXT_MUTED, outline="")


class Check(tk.Frame):
    """Square checkbox with a label, tied to a BooleanVar. Clicking either part flips it."""

    SIZE = 16

    def __init__(self, parent, var, text, bg=None):
        super().__init__(parent, bg=bg or BG)
        self.var = var
        self.box = tk.Canvas(self, width=self.SIZE, height=self.SIZE, bg=bg or BG,
                             highlightthickness=0, bd=0, cursor="hand2")
        self.box.pack(side="left")
        self.label = tk.Label(self, text=text, font=SMALL, fg=TEXT_MUTED, bg=bg or BG, cursor="hand2")
        self.label.pack(side="left", padx=(8, 0))
        for w in (self.box, self.label):
            w.bind("<Button-1>", lambda e: self.toggle())
        self._trace = var.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", self._forget, add="+")
        self._draw()

    def _forget(self, e):
        if e.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except Exception:
                pass

    def toggle(self):
        self.var.set(not self.var.get())

    def _draw(self):
        self.box.delete("all")
        s = self.SIZE
        on = self.var.get()
        self.box.create_rectangle(0, 0, s - 1, s - 1, fill=PINK if on else BTN_BG,
                                  outline=PINK if on else BORDER)
        if on:  # check mark
            self.box.create_line(4, 8, 7, 11, fill=ON_PINK, width=2)
            self.box.create_line(7, 11, 12, 5, fill=ON_PINK, width=2)


class Card(tk.Frame):
    """A glass panel with a small caps title. Put widgets in .body.

    The border is drawn on a canvas that fills the card, behind the body, so it always matches the card's size."""

    def __init__(self, parent, title):
        super().__init__(parent, bg=BG)
        self.border = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.border.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=CARD_BG)
        self.body.pack(fill="x", padx=CARD_PAD, pady=CARD_PAD)
        if title:
            tk.Label(self.body, text=title.upper(), font=SECTION, fg=PINK, bg=CARD_BG,
                     anchor="w").pack(fill="x", pady=(0, 10))
        self.bind("<Configure>", self._draw)

    def _draw(self, e):
        self.border.delete("all")
        # Whole-pixel coordinates: half-pixel edges can round away on scaled displays.
        rrect(self.border, 0, 0, e.width - 1, e.height - 1, CARD_RADIUS, fill=CARD_BG, outline=BORDER)


class StatusBar(tk.Canvas):
    """Status line with a dot. When a window is attached, a few sparkles twinkle beside the text."""

    def __init__(self, parent):
        super().__init__(parent, height=28, bg=BG, highlightthickness=0, bd=0)
        self.text = ""
        self.on = False
        self.sparks = []
        self.t0 = 0.0
        self._after = None
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, text, on):
        was_on = self.on
        self.text, self.on = text, on
        self._draw()
        if on and not was_on:
            self._burst()

    def _draw(self, elapsed=None):
        self.delete("all")
        cy = self.winfo_height() / 2
        self.create_oval(2, cy - 4, 10, cy + 4, fill=PINK if self.on else TEXT_DIM, outline="")
        self.create_text(18, cy, text=self.text, anchor="w", fill=TEXT if self.on else TEXT_MUTED, font=UI)
        if elapsed is None:
            return
        for x, y, size, delay, turn in self.sparks:
            phase = (elapsed - delay) / 0.9
            if not 0 <= phase <= 1:
                continue
            fade = math.sin(math.pi * phase)
            r = (3 + 3 * fade) * size
            self.create_polygon(star_points(x, y, r, turn * phase), smooth=True,
                                fill=mix(BG, SPARK, fade), outline="")

    def _burst(self):
        w, h = self.winfo_width(), self.winfo_height()
        text_end = 18 + tkfont.Font(font=UI).measure(self.text)
        lo, hi = text_end + 14, w - 8
        self.sparks = []
        if hi > lo:
            for _ in range(6):
                self.sparks.append((random.uniform(lo, hi), random.uniform(4, h - 4),
                                    random.uniform(0.8, 1.4), random.uniform(0, 0.35),
                                    random.uniform(-0.6, 0.6)))
        self.t0 = time.monotonic()
        if self._after:
            self.after_cancel(self._after)
        self._tick()

    def _tick(self):
        if not self.winfo_exists():
            return
        elapsed = time.monotonic() - self.t0
        self._draw(elapsed)
        self._after = self.after(16, self._tick) if elapsed < 1.2 else None


class Title(tk.Canvas):
    """'PiP-' in the text colour and 'Wisp' in the accent, on one line with no gap between them."""

    def __init__(self, parent):
        self.font = (HEAD_FAM, 16)
        width = tkfont.Font(font=self.font).measure("PiP-Wisp") + 4
        height = tkfont.Font(font=self.font).metrics("linespace") + 4
        super().__init__(parent, width=width, height=height, bg=BG, highlightthickness=0, bd=0)
        self.bind("<Configure>", lambda e: self._draw())

    def _draw(self):
        self.delete("all")
        cy = self.winfo_height() / 2
        first = "PiP-"
        self.create_text(0, cy, text=first, anchor="w", fill=TEXT, font=self.font)
        x = tkfont.Font(font=self.font).measure(first)
        self.create_text(x, cy, text="Wisp", anchor="w", fill=PINK, font=self.font)


class ChevronButton(tk.Canvas):
    """Title-bar button with a down-chevron: hides the panel to the tray. It lights up on hover."""

    def __init__(self, parent, command):
        super().__init__(parent, width=46, height=36, bg=BAR_BG, highlightthickness=0, bd=0, cursor="hand2")
        self.command = command
        self._draw(False)
        self.bind("<Enter>", lambda e: self._draw(True))
        self.bind("<Leave>", lambda e: self._draw(False))
        self.bind("<ButtonRelease-1>", lambda e: self.command())

    def _draw(self, hot):
        self.delete("all")
        self.config(bg=BTN_HOVER if hot else BAR_BG)
        cx, cy = 23, 18
        self.create_line(cx - 6, cy - 3, cx, cy + 3, cx + 6, cy - 3, fill=TEXT if hot else TEXT_MUTED,
                         width=2, capstyle="round", joinstyle="round")


def entry(parent, var, width):
    return tk.Entry(parent, textvariable=var, width=width, font=UI, bg=INPUT_BG, fg=TEXT,
                    insertbackground=TEXT, relief="flat", bd=0, highlightthickness=1,
                    highlightbackground=BORDER, highlightcolor=PINK)


def switch_row(parent, title, desc, var, command):
    row = tk.Frame(parent, bg=CARD_BG)
    row.pack(fill="x", pady=4)
    text = tk.Frame(row, bg=CARD_BG)
    text.pack(side="left", fill="x", expand=True)
    sw = Switch(row, var, command)
    sw.pack(side="right", padx=(12, 0))
    # Clicking the words flips the switch too.
    for label in (tk.Label(text, text=title, font=UI_BOLD, fg=TEXT, bg=CARD_BG, anchor="w"),
                  tk.Label(text, text=desc, font=SMALL, fg=TEXT_DIM, bg=CARD_BG, anchor="w")):
        label.pack(fill="x")
        label.configure(cursor="hand2")
        label.bind("<Button-1>", lambda e: sw.toggle())
    return sw


def link_button(parent, text, url, bg=None):
    """Small text link that opens a web page in the default browser."""
    label = tk.Label(parent, text=text, font=SMALL, fg=TEXT_MUTED, bg=bg or BG, cursor="hand2")
    label.bind("<Enter>", lambda e: label.config(fg=PINK))
    label.bind("<Leave>", lambda e: label.config(fg=TEXT_MUTED))
    label.bind("<Button-1>", lambda e: webbrowser.open(url))
    return label


# ---------------------------------------------------------------- start with Windows

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "PiP-Wisp"

# The controls a person can change in Settings: (setting key, title, when it applies).
CONTROL_ROWS = (
    ("ctrl_aspect", "Keep aspect ratio", "Hold while dragging a corner"),
    ("ctrl_centre", "Resize from centre", "Hold while dragging a corner"),
    ("ctrl_crop", "Crop instead of scale", "Hold while dragging a corner"),
    ("ctrl_zoom", "Zoom with the wheel", "Hold while scrolling"),
)


def startup_command():
    """What Windows runs at sign-in: straight to the tray."""
    import sys
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return f'"{exe}" "{os.path.abspath(__file__)}" --tray'


def set_start_with_windows(on):
    """Adds or removes this app from the current user's sign-in list (no admin rights needed)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


# ---------------------------------------------------------------- popup menu

class StyledMenu:
    """A small popup menu in the panel's style: dark card, accent highlight, check marks.

    Each item is (label, command, var) with var a BooleanVar (for a check mark) or None; None is a separator.
    Closes on Escape, on a click anywhere outside it, or after an item is picked."""

    def __init__(self, parent, x, y, items):
        self.top = tk.Toplevel(parent)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.configure(bg=BORDER)              # 1 px outline around the card
        inner = tk.Frame(self.top, bg=CARD_BG)
        inner.pack(padx=1, pady=1, fill="both", expand=True)
        for item in items:
            if item is None:
                tk.Frame(inner, bg=BORDER, height=1).pack(fill="x", padx=10, pady=5)
                continue
            label, command, var = item
            # A fixed-width column for the check mark keeps the labels lined up.
            row = tk.Frame(inner, bg=CARD_BG, cursor="hand2")
            row.pack(fill="x")
            on = var is not None and var.get()
            mark = tk.Label(row, text="\u2713" if on else "", width=2, anchor="e", font=BTN,
                            bg=CARD_BG, fg=TEXT, padx=0, pady=7)
            mark.pack(side="left", padx=(12, 0))
            text = tk.Label(row, text=label, anchor="w", font=BTN, bg=CARD_BG, fg=TEXT,
                            padx=8, pady=7)
            text.pack(side="left", fill="x", expand=True, padx=(0, 16))
            widgets = (row, mark, text)
            for w in widgets:
                w.bind("<Enter>", lambda e, ws=widgets: self._highlight(ws, True))
                w.bind("<Leave>", lambda e, ws=widgets: self._highlight(ws, False))
                w.bind("<ButtonRelease-1>", lambda e, c=command: self._run(c))

        self.top.update_idletasks()
        w, h = self.top.winfo_reqwidth(), self.top.winfo_reqheight()
        x = min(x, self.top.winfo_screenwidth() - w)
        y = min(y, self.top.winfo_screenheight() - h)
        self.top.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.top.bind("<Escape>", lambda e: self.close())
        self._bound = True
        parent.bind_all("<Button-1>", self._outside_click, add="+")
        self._parent = parent
        self.top.focus_force()

    def _highlight(self, widgets, on):
        bg, fg = (PINK, ON_PINK) if on else (CARD_BG, TEXT)
        for w in widgets:
            w.config(bg=bg, fg=fg)

    def _outside_click(self, e):
        try:
            if e.widget.winfo_toplevel() is self.top:
                return
        except tk.TclError:
            pass
        self.close()

    def _run(self, command):
        self.close()
        command()

    def close(self):
        if self._bound:
            self._bound = False
            try:
                self._parent.unbind_all("<Button-1>")
            except tk.TclError:
                pass
        if self.top.winfo_exists():
            self.top.destroy()


class Tooltip:
    """Small hint that appears under a control after a short pause, and goes when the pointer leaves or it is clicked."""

    DELAY = 600   # milliseconds

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.job = None
        self.top = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress-1>", self._hide, add="+")

    def _schedule(self, e=None):
        self._cancel()
        self.job = self.widget.after(self.DELAY, self._show)

    def _cancel(self):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None

    def _show(self):
        self.job = None
        if not self.widget.winfo_exists():
            return
        self.top = tk.Toplevel(self.widget)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.configure(bg=BORDER)
        tk.Label(self.top, text=self.text, font=SMALL, fg=TEXT, bg=CARD_BG,
                 padx=8, pady=4).pack(padx=1, pady=1)
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.top.geometry(f"+{x}+{y}")

    def _hide(self, e=None):
        self._cancel()
        if self.top is not None:
            self.top.destroy()
            self.top = None


class CaptionButton(tk.Label):
    """Minimise / close button for the panel's own title bar. It lights up on hover."""

    def __init__(self, parent, text, command, hover_bg, hover_fg):
        super().__init__(parent, text=text, font=UI, bg=BAR_BG, fg=TEXT_MUTED, width=5, cursor="hand2")
        self.command = command
        self.hover_bg = hover_bg
        self.hover_fg = hover_fg
        self.bind("<Enter>", lambda e: self.config(bg=self.hover_bg, fg=self.hover_fg))
        self.bind("<Leave>", lambda e: self.config(bg=BAR_BG, fg=TEXT_MUTED))
        self.bind("<ButtonRelease-1>", lambda e: self.command())


class ExitDialog:
    """'Are you sure?' box shown when the panel's X is pressed. Cancel is the default."""

    def __init__(self, parent):
        self.result = False          # True only when the user chooses Exit
        self.dont_ask = tk.BooleanVar(value=False)

        top = tk.Toplevel(parent)
        self.top = top
        top.title("Exit PiP-Wisp?")
        top.configure(bg=BG)
        top.resizable(False, False)
        top.transient(parent)
        top.attributes("-topmost", True)
        top.protocol("WM_DELETE_WINDOW", self._cancel)
        top.bind("<Escape>", lambda e: self._cancel())

        body = tk.Frame(top, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(body, text="Exit PiP-Wisp?", font=HEAD_SMALL, fg=TEXT, bg=BG,
                 anchor="w").pack(fill="x")
        tk.Label(body, text="The picture-in-picture will close. Are you sure you want to exit?",
                 font=UI, fg=TEXT_MUTED, bg=BG, anchor="w", justify="left",
                 wraplength=330).pack(fill="x", pady=(6, 14))
        Check(body, self.dont_ask, "Don't show this message again", bg=BG).pack(anchor="w", pady=(0, 16))

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        Button(row, "Exit", self._exit, primary=True, bg=BG, width=110).pack(side="right")
        Button(row, "Cancel", self._cancel, bg=BG, width=110).pack(side="right", padx=(0, 8))

        top.update_idletasks()
        dark_titlebar(top, BAR_BG)
        w, h = top.winfo_reqwidth(), top.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        top.grab_set()
        top.focus_force()
        top.wait_window()

    def _exit(self):
        self.result = True
        self.top.destroy()

    def _cancel(self):
        self.result = False
        self.top.destroy()


class UpdateDialog:
    """'Update available' box, styled like the Exit box. Later is the default."""

    def __init__(self, parent, version):
        self.result = False          # True only when the user chooses Update now

        top = tk.Toplevel(parent)
        self.top = top
        top.title("Update available")
        top.configure(bg=BG)
        top.resizable(False, False)
        top.transient(parent)
        top.attributes("-topmost", True)
        top.protocol("WM_DELETE_WINDOW", self._later)
        top.bind("<Escape>", lambda e: self._later())

        body = tk.Frame(top, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(body, text="Update available", font=HEAD_SMALL, fg=TEXT, bg=BG,
                 anchor="w").pack(fill="x")
        tk.Label(body, text=f"PiP-Wisp {version} is ready. You have v{VERSION}.",
                 font=UI, fg=TEXT_MUTED, bg=BG, anchor="w", justify="left",
                 wraplength=330).pack(fill="x", pady=(6, 4))
        tk.Label(body, text="It will download, then PiP-Wisp closes and reopens with the new version.",
                 font=UI, fg=TEXT_MUTED, bg=BG, anchor="w", justify="left",
                 wraplength=330).pack(fill="x", pady=(0, 16))

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        Button(row, "Update now", self._update, primary=True, bg=BG, width=130).pack(side="right")
        Button(row, "Later", self._later, bg=BG, width=110).pack(side="right", padx=(0, 8))

        top.update_idletasks()
        dark_titlebar(top, BAR_BG)
        w, h = top.winfo_reqwidth(), top.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        top.grab_set()
        top.focus_force()
        top.wait_window()

    def _update(self):
        self.result = True
        self.top.destroy()

    def _later(self):
        self.result = False
        self.top.destroy()


# ---------------------------------------------------------------- one PiP window

class PipView:
    """One picture-in-picture: its own borderless window, its own source window and its own settings."""

    MIN_W, MIN_H = 160, 90

    def __init__(self, app, number):
        self.app = app
        self.root = app.root
        self.number = number
        self.name = f"PiP {number}"
        self.title = None
        self.src = None
        self.thumb = None
        self.src_size = (0, 0)
        self.crop = None          # (left, top, right, bottom) in source pixels, None = full
        self.area_w = int(app.settings["default_width"])
        self.area_h = max(self.MIN_H, round(self.area_w * 9 / 16))
        self.crop_win = None
        self.canvas = None
        self.sel_rect = None
        self.sel = None
        self.visible = False      # shown once a window is attached
        self.on_top = bool(app.settings["default_on_top"])
        self.click_through = False
        self.forward = False
        self._rz = None
        self._moved = False
        self._press_root = (0, 0)
        self._press_local = None

        self.pip = tk.Toplevel(self.root)
        self.pip.overrideredirect(True)          # no title bar: the PiP is just the picture
        self.pip.attributes("-topmost", self.on_top)
        self.pip.configure(bg="black")
        self.video = tk.Frame(self.pip, bg="black", width=self.area_w, height=self.area_h, cursor="fleur")
        self.video.pack_propagate(False)
        self.video.pack()
        self.video.bind("<ButtonPress-1>", self._press)
        self.video.bind("<B1-Motion>", self._drag)
        self.video.bind("<ButtonRelease-1>", self._release)
        self.video.bind("<Motion>", self._hover)
        self.video.bind("<MouseWheel>", self._wheel)
        self.video.bind("<Button-3>", self._context)
        offset = 60 + 30 * ((number - 1) % 8)     # new PiPs step across the screen
        self.pip.geometry(f"{self.area_w}x{self.area_h}+{offset}+{offset}")
        self.pip.withdraw()                        # nothing to show until a window is attached
        self._make_close_button()

    # ----------------------------------------------------------- close button on hover

    def _make_close_button(self):
        """A small X that appears over the top-right corner while the pointer is on this PiP.

        It is its own window, so it can fade without fading the picture. It fades out one
        second after the pointer leaves."""
        self.xwin = tk.Toplevel(self.root)
        self.xwin.overrideredirect(True)
        self.xwin.attributes("-topmost", True)
        self.xwin.attributes("-alpha", 0.0)
        self.xbtn = tk.Canvas(self.xwin, width=XBTN, height=XBTN, bg=BAR_BG, highlightthickness=0, bd=0,
                              cursor="hand2")
        self.xbtn.pack()
        self.xbtn.bind("<Enter>", lambda e: self._x_draw(True))
        self.xbtn.bind("<Leave>", lambda e: self._x_draw(False))
        self.xbtn.bind("<ButtonRelease-1>", lambda e: self.app.close_pip(self))
        self._x_draw(False)
        self.xwin.withdraw()
        self._x_visible = False
        self._x_leave = None
        self._x_anim = None
        self._closed = False
        self.root.after(100, self._hover_tick)

    def _x_draw(self, hot):
        self.xbtn.delete("all")
        self.xbtn.create_rectangle(0, 0, XBTN - 1, XBTN - 1, fill=PINK if hot else BAR_BG, outline=BORDER)
        self.xbtn.create_text(XBTN / 2, XBTN / 2, text="\u2715", fill=ON_PINK if hot else TEXT, font=UI_BOLD)

    def _pointer_over(self):
        px, py = self.root.winfo_pointerxy()
        x, y = self.pip.winfo_x(), self.pip.winfo_y()
        return x <= px < x + self.area_w and y <= py < y + self.area_h

    def _x_place(self):
        self.xwin.geometry(f"+{self.pip.winfo_x() + self.area_w - XBTN - 6}+{self.pip.winfo_y() + 6}")

    def _x_show(self):
        if self._x_leave is not None:            # pointer came back: keep it
            self.root.after_cancel(self._x_leave)
            self._x_leave = None
        if not self._x_visible:
            self._x_visible = True
            self._x_place()
            self.xwin.deiconify()
            self._x_animate(0.92)

    def _x_fade_out(self):
        self._x_leave = None
        if self._x_visible:
            self._x_visible = False
            self._x_animate(0.0, done=self.xwin.withdraw)

    def _x_animate(self, target, done=None):
        """Fade the close button to target over about 200 ms."""
        if self._x_anim is not None:
            self.root.after_cancel(self._x_anim)
            self._x_anim = None
        start = float(self.xwin.attributes("-alpha"))
        frames = 8

        def frame(i):
            self.xwin.attributes("-alpha", start + (target - start) * i / frames)
            if i < frames:
                self._x_anim = self.root.after(25, frame, i + 1)
            else:
                self._x_anim = None
                if done:
                    done()

        frame(1)

    def _hover_tick(self):
        if self._closed:
            return
        try:
            if not self.visible or not self.thumb:
                if self._x_visible:
                    self._x_visible = False
                    self.xwin.withdraw()
            elif self._pointer_over():
                self._x_show()
            elif self._x_visible and self._x_leave is None:
                self._x_leave = self.root.after(1000, self._x_fade_out)
            if self._x_visible:
                self._x_place()
            self.root.after(100, self._hover_tick)
        except tk.TclError:
            pass

    def label(self):
        return self.name

    @property
    def dest_hwnd(self):
        # DWM needs the real top-level window of the PiP (Tk's child frames are rejected).
        return top_level_hwnd(self.pip.winfo_id())

    # ----------------------------------------------------------- attaching

    def attach(self, hwnd, title):
        self.detach()
        self.visible = True
        self.pip.deiconify()
        self.root.update()                        # make sure the PiP window exists before DWM sees it
        thumb = ctypes.c_void_p()
        check_hr(dwmapi.DwmRegisterThumbnail(self.dest_hwnd, hwnd, ctypes.byref(thumb)),
                 "DwmRegisterThumbnail")
        self.thumb = thumb
        self.src = hwnd
        self.title = title
        self.crop = None
        self._round_pip()
        self.src_size = self._query_source_size()
        sw, sh = self.src_size
        if sw and sh:
            self.set_area_size(self.area_w, max(self.MIN_H, round(self.area_w * sh / sw)))
        else:
            self.update_thumbnail()
        self.app.refresh()

    def _round_pip(self):
        """Soft corners on Windows 11 (ignored on older systems)."""
        try:
            pref = ctypes.c_int(DWMWCP_ROUND)
            dwmapi.DwmSetWindowAttribute(self.dest_hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                         ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    def detach(self):
        if self.thumb:
            dwmapi.DwmUnregisterThumbnail(self.thumb)
            self.thumb = None

    def _query_source_size(self):
        sz = SIZE()
        if dwmapi.DwmQueryThumbnailSourceSize(self.thumb, ctypes.byref(sz)) < 0:
            return (0, 0)
        return (sz.cx, sz.cy)

    def close(self):
        self._closed = True
        for job in (self._x_leave, self._x_anim):
            if job is not None:
                self.root.after_cancel(job)
        if self.crop_win is not None:
            self.crop_win.destroy()
            self.crop_win = None
        self.detach()
        self.xwin.destroy()
        self.pip.destroy()

    # ----------------------------------------------------------- mirror drawing

    def update_thumbnail(self):
        if not self.thumb:
            return
        l, t, r, b = self.crop if self.crop else (0, 0, *self.src_size)
        props = DWM_THUMBNAIL_PROPERTIES()
        props.dwFlags = DWM_TNP_RECTDESTINATION | DWM_TNP_RECTSOURCE | DWM_TNP_OPACITY | DWM_TNP_VISIBLE
        props.rcDestination = RECT(0, 0, self.area_w, self.area_h)
        props.rcSource = RECT(l, t, r, b)
        props.opacity = 255
        props.fVisible = True
        check_hr(dwmapi.DwmUpdateThumbnailProperties(self.thumb, ctypes.byref(props)),
                 "DwmUpdateThumbnailProperties")

    def set_area_size(self, w, h):
        self.apply_size(max(self.MIN_W, int(w)), max(self.MIN_H, int(h)))

    def apply_size(self, w, h, x=None, y=None):
        """Resize the PiP picture; (x, y) moves it too when given."""
        if self.crop_win:
            self.end_crop()
        self.area_w, self.area_h = int(w), int(h)
        self.video.configure(width=self.area_w, height=self.area_h)
        if x is None:
            self.pip.geometry(f"{self.area_w}x{self.area_h}")   # keeps the current position
        else:
            self.pip.geometry(f"{self.area_w}x{self.area_h}+{int(x)}+{int(y)}")
        self.root.update_idletasks()
        self.update_thumbnail()
        if self is self.app.active:
            self.app.refresh_size()

    def scale(self, factor):
        self.set_area_size(round(self.area_w * factor), round(self.area_h * factor))

    # ----------------------------------------------------------- moving and resizing

    def _corner(self, x, y):
        """(left, top) if the point is inside a corner grab zone, else None."""
        near_l, near_r = x < CORNER, x > self.area_w - CORNER
        near_t, near_b = y < CORNER, y > self.area_h - CORNER
        if (near_l or near_r) and (near_t or near_b):
            return (near_l, near_t)
        return None

    def _hover(self, e):
        c = self._corner(e.x, e.y)
        if c is None:
            cur = "fleur"
        elif c[0] == c[1]:
            cur = "size_nw_se"
        else:
            cur = "size_ne_sw"
        self.video.configure(cursor=cur)

    def _press(self, e):
        # Record where the window and the pointer started, so a drag moves by the pointer's offset.
        self._origin = (self.pip.winfo_x(), self.pip.winfo_y())
        self._rz = None
        self._moved = False
        self._press_root = (e.x_root, e.y_root)
        if self.app.active is not self:
            self.app.set_active(self)
        self._press_local = (e.x, e.y)
        c = self._corner(e.x, e.y)
        if c is None or not self.thumb or not self.src_size[0]:
            return
        base = self.crop if self.crop else (0, 0, *self.src_size)
        self._rz = {
            "left": c[0], "top": c[1],
            "mx": e.x_root, "my": e.y_root,
            "px": self.pip.winfo_x(), "py": self.pip.winfo_y(),
            "w": self.area_w, "h": self.area_h,
            "aspect": self.area_w / self.area_h,
            "base": base,
            "sx": (base[2] - base[0]) / self.area_w,   # source px per picture px
            "sy": (base[3] - base[1]) / self.area_h,
        }

    def _drag(self, e):
        rz = self._rz
        if rz is None:                       # not on a corner: move the PiP
            if (abs(e.x_root - self._press_root[0]) > DRAG_THRESHOLD
                    or abs(e.y_root - self._press_root[1]) > DRAG_THRESHOLD):
                self._moved = True
            ox, oy = self._origin
            self.pip.geometry(f"+{ox + e.x_root - self._press_root[0]}+{oy + e.y_root - self._press_root[1]}")
            self.place_crop_win()
            return

        self._moved = True
        keys = self.app.settings
        shift = mod_on(e.state, keys["ctrl_aspect"])
        ctrl = mod_on(e.state, keys["ctrl_crop"])
        dx = e.x_root - rz["mx"]
        dy = e.y_root - rz["my"]
        alt = mod_on(e.state, keys["ctrl_centre"])
        k = 2 if alt else 1
        w = max(self.MIN_W, rz["w"] + k * (-dx if rz["left"] else dx))
        h = max(self.MIN_H, rz["h"] + k * (-dy if rz["top"] else dy))
        if shift:
            a = rz["aspect"]
            w = max(w, h * a)
            h = w / a
            if h < self.MIN_H:
                h = self.MIN_H
                w = h * a

        crop = self.crop
        if ctrl:
            w, h, crop = self._crop_fit(rz, w, h)

        if alt and not ctrl:
            # resize from the centre: the middle of the picture stays put
            x = rz["px"] + (rz["w"] - round(w)) / 2
            y = rz["py"] + (rz["h"] - round(h)) / 2
        else:
            # the corner opposite the one being dragged stays where it is
            ax = rz["px"] + rz["w"] if rz["left"] else rz["px"]
            ay = rz["py"] + rz["h"] if rz["top"] else rz["py"]
            x = ax - round(w) if rz["left"] else ax
            y = ay - round(h) if rz["top"] else ay
        self.crop = crop
        self.apply_size(round(w), round(h), x, y)

    def _crop_fit(self, rz, w, h):
        """Crop mode: keep the source scale, move the source edge that is being dragged.

        Returns the new picture size and source rectangle (None = whole window)."""
        bl, bt, br, bb = rz["base"]
        full_w, full_h = self.src_size
        sw, sh = w * rz["sx"], h * rz["sy"]
        if rz["left"]:
            r = br
            l = max(0, r - sw)
        else:
            l = bl
            r = min(full_w, l + sw)
        if rz["top"]:
            b = bb
            t = max(0, b - sh)
        else:
            t = bt
            b = min(full_h, t + sh)
        new_w = max(self.MIN_W, (r - l) / rz["sx"])
        new_h = max(self.MIN_H, (b - t) / rz["sy"])
        crop = (round(l), round(t), round(r), round(b))
        if crop == (0, 0, full_w, full_h):
            crop = None
        return new_w, new_h, crop

    def _wheel(self, e):
        """Ctrl + mouse wheel zooms the picture, keeping the point under the cursor still."""
        zoom_key = self.app.settings["ctrl_zoom"]
        if not self.thumb or (zoom_key != "None" and not mod_on(e.state, zoom_key)):
            return
        f = 1.1 if e.delta > 0 else 0.9
        w = max(self.MIN_W, round(self.area_w * f))
        h = max(self.MIN_H, round(self.area_h * f))
        px, py = self.pip.winfo_x(), self.pip.winfo_y()
        rx = (e.x_root - px) / self.area_w
        ry = (e.y_root - py) / self.area_h
        self.apply_size(w, h, round(e.x_root - rx * w), round(e.y_root - ry * h))

    def _zoom_center(self, f):
        if not self.thumb:
            return
        w = max(self.MIN_W, round(self.area_w * f))
        h = max(self.MIN_H, round(self.area_h * f))
        x = self.pip.winfo_x() + (self.area_w - w) / 2
        y = self.pip.winfo_y() + (self.area_h - h) / 2
        self.apply_size(w, h, round(x), round(y))

    # ----------------------------------------------------------- settings of this PiP

    def set_visible(self, on):
        """Show or hide this picture. The selection is kept either way."""
        self.visible = on
        if on:
            if self.thumb:
                self.pip.deiconify()
        else:
            self.end_crop()
            self.pip.withdraw()
        self.app.refresh()

    def set_top(self, on):
        self.on_top = on
        self.pip.attributes("-topmost", on)
        self.app.refresh()

    def _set_pass_through(self, on):
        """Make the PiP ignore the mouse, so clicks reach whatever is underneath."""
        hwnd = self.dest_hwnd
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED                       # needed for WS_EX_TRANSPARENT to take effect
        ex = (ex | WS_EX_TRANSPARENT) if on else (ex & ~WS_EX_TRANSPARENT)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)

    def set_click_through(self, on):
        self.click_through = on
        self._set_pass_through(on)
        self.app.refresh()

    def set_forward(self, on):
        self.forward = on
        self.app.refresh()

    def _forward_click(self, ax, ay):
        """Click the program at the spot under (ax, ay) on the PiP picture."""
        if not self.thumb or not self.src or not user32.IsWindow(self.src):
            return
        W, H = self.src_size
        l, t, r, b = self.crop or (0, 0, W, H)
        sx = l + ax * (r - l) / self.area_w          # source pixel under the click
        sy = t + ay * (b - t) / self.area_h
        frame = RECT()
        dwmapi.DwmGetWindowAttribute(self.src, DWMWA_EXTENDED_FRAME_BOUNDS,
                                     ctypes.byref(frame), ctypes.sizeof(frame))
        fw, fh = frame.right - frame.left, frame.bottom - frame.top
        screen_x = frame.left + sx * fw / W           # source pixel -> screen pixel
        screen_y = frame.top + sy * fh / H
        was_pass = self.click_through
        self._set_pass_through(True)                  # let the click reach the program under the PiP
        try:
            user32.SetCursorPos(int(screen_x), int(screen_y))
            user32.SetForegroundWindow(self.src)
            self.root.update()
            time.sleep(0.05)
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
        finally:
            self._set_pass_through(was_pass)

    def _release(self, e):
        rz = self._rz
        self._rz = None
        if rz is None and self.forward and not self._moved and self._press_local:
            self._forward_click(*self._press_local)

    # ----------------------------------------------------------- crop / cut

    def toggle_crop(self):
        if self.crop_win:
            self.apply_crop()
        else:
            self.start_crop()

    def start_crop(self):
        if not self.thumb:
            messagebox.showinfo("PiP-Wisp", "Select a window first.", parent=self.root)
            return
        if not self.visible:
            self.set_visible(True)
        self.sel = None
        # selection overlay sits exactly over the PiP picture
        self.crop_win = tk.Toplevel(self.root)
        self.crop_win.overrideredirect(True)
        self.crop_win.attributes("-topmost", True)
        self.crop_win.attributes("-alpha", 0.3)   # dims the picture so the box is visible
        self.crop_win.configure(bg="black")
        self.canvas = tk.Canvas(self.crop_win, bg="black", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._sel_start)
        self.canvas.bind("<B1-Motion>", self._sel_move)
        self.canvas.bind("<ButtonRelease-1>", self._sel_end)
        self.crop_win.bind("<Return>", lambda e: self.apply_crop())
        self.crop_win.bind("<Escape>", lambda e: self.end_crop())
        self.place_crop_win()
        self.crop_win.focus_force()
        self.app.refresh()

    def place_crop_win(self):
        if not self.crop_win:
            return
        x = self.video.winfo_rootx()
        y = self.video.winfo_rooty()
        self.crop_win.geometry(f"{self.area_w}x{self.area_h}+{x}+{y}")

    def _sel_start(self, e):
        self.sel = [e.x, e.y, e.x, e.y]
        if self.sel_rect:
            self.canvas.delete(self.sel_rect)
        self.sel_rect = self.canvas.create_rectangle(e.x, e.y, e.x, e.y, outline=PINK, width=2, dash=(6, 3))

    def _sel_move(self, e):
        if not self.sel:
            return
        self.sel[2], self.sel[3] = e.x, e.y
        self.canvas.coords(self.sel_rect, *self.sel)

    def _sel_end(self, e):
        self._sel_move(e)

    def apply_crop(self):
        if not self.crop_win:
            return
        if not self.sel:
            self.end_crop()
            return
        x0, x1 = sorted((self.sel[0], self.sel[2]))
        y0, y1 = sorted((self.sel[1], self.sel[3]))
        if (x1 - x0) < 8 or (y1 - y0) < 8:      # too small to be a real selection
            self.end_crop()
            return
        # map picture pixels -> source pixels, relative to the current crop
        l, t, r, b = self.crop if self.crop else (0, 0, *self.src_size)
        sx = (r - l) / self.area_w
        sy = (b - t) / self.area_h
        nl = l + round(x0 * sx)
        nr = l + round(x1 * sx)
        nt = t + round(y0 * sy)
        nb = t + round(y1 * sy)
        self.crop = (nl, nt, nr, nb)
        # make the picture match the cut's shape
        new_h = round(self.area_w * (nb - nt) / (nr - nl))
        self.end_crop()
        self.set_area_size(self.area_w, new_h)

    def end_crop(self):
        if self.crop_win:
            self.crop_win.destroy()
        self.crop_win = None
        self.canvas = None
        self.sel_rect = None
        self.sel = None
        self.app.refresh()

    def reset_crop(self):
        if not self.thumb:
            return
        self.end_crop()
        self.crop = None
        sw, sh = self.src_size
        if sw and sh:
            self.set_area_size(self.area_w, max(self.MIN_H, round(self.area_w * sh / sw)))
        else:
            self.update_thumbnail()

    # ----------------------------------------------------------- menu and housekeeping

    def _context(self, e):
        self.open_menu(e.x_root, e.y_root)

    def open_menu(self, x, y):
        self.app.set_active(self)
        items = [
            ("Apply crop" if self.crop_win else "Crop (cut)", self.toggle_crop, None),
            ("Reset crop", self.reset_crop, None),
            None,
            ("Zoom in", lambda: self._zoom_center(1.1), None),
            ("Zoom out", lambda: self._zoom_center(0.9), None),
            None,
            ("Show picture", lambda: self.set_visible(not self.visible),
             tk.BooleanVar(value=self.visible)),
            ("Always on top", lambda: self.set_top(not self.on_top), tk.BooleanVar(value=self.on_top)),
            ("Click-through", lambda: self.set_click_through(not self.click_through),
             tk.BooleanVar(value=self.click_through)),
            ("Forward clicks", lambda: self.set_forward(not self.forward), tk.BooleanVar(value=self.forward)),
            None,
            ("Select window...", lambda: self.app.select_window(self), None),
            ("Close this PiP", lambda: self.app.close_pip(self), None),
            ("Quit PiP-Wisp", self.app.close, None),
        ]
        StyledMenu(self.pip, x, y, items)

    def watch(self):
        """Detect a closed source window and pick up size changes."""
        if self.src and not user32.IsWindow(self.src):
            self.detach()
            self.src = None
            self.title = None
            self.crop = None
            self.end_crop()
            if self.app.settings.get("auto_close_pip"):
                self.app.close_pip(self)
            else:
                self.app.refresh()
        elif self.thumb:
            size = self._query_source_size()
            if size != (0, 0) and size != self.src_size:
                self.src_size = size
                self.crop = None
                self.update_thumbnail()


# ---------------------------------------------------------------- the panel

class PipWindow:
    def __init__(self):
        self.settings = load_settings()
        apply_palette(palette_for(self.settings["theme"], self.settings))
        load_wisp_font()

        self.root = tk.Tk()
        self.root.title("PiP-Wisp")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.bind("<Escape>", lambda e: self.active and self.active.end_crop())
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_request)
        self.brand_img = None
        self.panel = None
        self._set_icon()

        self.pips = []
        self.active = None
        self.tab = "picture"
        self.editing = None          # None, or the theme name being edited ("" for a new one)
        self.edit_base = {}
        self.edit_name = tk.StringVar(value="")
        self.crop_btn = None
        self.name_var = tk.StringVar(value="")
        self.visible_var = tk.BooleanVar(value=False)
        self.top_var = tk.BooleanVar(value=True)
        self.click_var = tk.BooleanVar(value=False)
        self.fwd_var = tk.BooleanVar(value=False)
        self.w_var = tk.StringVar(value=str(self.settings["default_width"]))
        self.h_var = tk.StringVar(value=str(round(self.settings["default_width"] * 9 / 16)))
        self.width_var = tk.StringVar(value=str(self.settings["default_width"]))

        self._cmds = queue.Queue()   # tray actions run on another thread and queue work here
        self.tray = None

        self.root.overrideredirect(True)      # no Windows title bar: the panel draws its own
        self._build_titlebar()
        self._build_ui()
        self.root.geometry("+120+120")
        self._show_on_taskbar()
        self._start_tray()
        self.root.after(100, self._poll_tray)
        self.root.after(500, self.watch)
        threading.Thread(target=self._check_for_update, daemon=True).start()
        if (self.settings.get("start_hidden") or "--tray" in sys.argv) and self.tray:
            self.root.withdraw()

    # ----------------------------------------------------------- window setup

    def _set_icon(self):
        """Brand image for the panel header. No title-bar or taskbar icon is set."""
        small = resource_path("icon-64.png")
        if os.path.exists(small):
            self.brand_img = tk.PhotoImage(file=small)

    def _show_on_taskbar(self):
        """The panel gets its own taskbar button while it is open, and the app icon on it."""
        self.root.update()
        try:
            hwnd = top_level_hwnd(self.root.winfo_id())
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            ex = (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
            self.root.withdraw()                  # Windows applies the style on the next show
            self.root.deiconify()
        except Exception:
            pass
        try:
            self.root.iconbitmap(resource_path("PiP-Wisp.ico"))
        except tk.TclError:
            pass

    # ----------------------------------------------------------- panel layout

    def _build_ui(self):
        """Builds the whole panel for the current tab and theme."""
        # Only the panel's own frame is rebuilt: the PiP windows are children of root too.
        if self.panel is not None:
            self.panel.destroy()
        self.panel = tk.Frame(self.root, bg=BG)
        self.panel.pack(fill="both", expand=True)
        self.root.configure(bg=BG)
        self.crop_btn = None
        main = tk.Frame(self.panel, bg=BG)
        main.pack(fill="both", expand=True, padx=18, pady=(16, 14))

        header = tk.Frame(main, bg=BG)
        header.pack(fill="x")
        if self.brand_img:
            tk.Label(header, image=self.brand_img, bg=BG, bd=0).pack(side="left", padx=(0, 12))
        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", fill="x", expand=True)
        Title(titles).pack(anchor="w")
        tk.Label(titles, text="Picture-in-picture for any window", font=UI, fg=TEXT_MUTED,
                 bg=BG, anchor="w").pack(fill="x")
        tk.Label(header, text=f"v{VERSION}", font=SMALL, fg=TEXT_DIM, bg=BG).pack(side="right", anchor="n", pady=(4, 0))

        self.status = StatusBar(main)
        self.status.pack(fill="x", pady=(14, 10))

        tabs = tk.Frame(main, bg=BG)
        tabs.pack(fill="x", pady=(0, 12))
        for i, (key, label) in enumerate((("picture", "Picture"), ("settings", "Settings"), ("theme", "Theme"))):
            icon = self.current_theme_icon() if key == "theme" else None
            Button(tabs, label, lambda k=key: self.show_tab(k), primary=(self.tab == key), bg=BG, icon=icon).pack(
                side="left", fill="x", expand=True, padx=(0 if i == 0 else 6, 0))

        page = tk.Frame(main, bg=BG)
        page.pack(fill="x")
        {"picture": self._picture_page, "settings": self._settings_page, "theme": self._theme_page}[self.tab](page)
        self._footer(main)

        self.refresh()
        dark_titlebar(self.root, BAR_BG)
        self.root.update()
        self.root.geometry(f"{WIN_W}x{self.root.winfo_reqheight()}")

    def _build_titlebar(self):
        """The panel's own title bar: dark, with a styled minimise and close button. Drag it to move the panel."""
        self.titlebar = tk.Frame(self.root, bg=BAR_BG, height=36)
        self.titlebar.pack(fill="x", side="top")
        self.titlebar.pack_propagate(False)
        title = tk.Label(self.titlebar, text="PiP-Wisp", font=UI_BOLD, fg=TEXT_MUTED, bg=BAR_BG)
        title.pack(side="left", padx=12)
        close = CaptionButton(self.titlebar, "\u2715", self.on_close_request, BAD, "#FFFFFF")
        close.pack(side="right", fill="y")
        Tooltip(close, "Exit PiP-Wisp")
        dash = CaptionButton(self.titlebar, "\u2013", self.minimise_to_taskbar, BTN_HOVER, TEXT)
        dash.pack(side="right", fill="y")
        Tooltip(dash, "Minimise to taskbar")
        chevron = ChevronButton(self.titlebar, self.minimise_panel)
        chevron.pack(side="right", fill="y")
        Tooltip(chevron, "Minimise to tray")
        for w in (self.titlebar, title):
            w.bind("<ButtonPress-1>", self._bar_press)
            w.bind("<B1-Motion>", self._bar_drag)

    def _bar_press(self, e):
        self._bar_off = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _bar_drag(self, e):
        ox, oy = self._bar_off
        self.root.geometry(f"+{e.x_root - ox}+{e.y_root - oy}")

    def minimise_to_taskbar(self):
        """The "–" button: minimise to the taskbar, like any other program. Click its button to bring it back."""
        hwnd = top_level_hwnd(self.root.winfo_id())
        user32.ShowWindow(hwnd, SW_MINIMIZE)

    def minimise_panel(self):
        """The "↓" button: hide the panel to the tray. Without a tray icon there is nowhere to bring it back from, so it stays."""
        if self.tray:
            self.hide_panel()

    def _footer(self, parent):
        links = tk.Frame(parent, bg=BG)
        links.pack(fill="x", pady=(14, 0))
        inner = tk.Frame(links, bg=BG)
        inner.pack()
        update = tk.Label(inner, text="Check for updates", font=SMALL, fg=TEXT_MUTED, bg=BG, cursor="hand2")
        update.bind("<Enter>", lambda e: update.config(fg=PINK))
        update.bind("<Leave>", lambda e: update.config(fg=TEXT_MUTED))
        update.bind("<Button-1>", lambda e: self.check_for_updates())
        update.pack(side="left")
        Tooltip(update, "Look for a newer version on GitHub")
        tk.Label(inner, text="\u00b7", font=SMALL, fg=TEXT_DIM, bg=BG).pack(side="left", padx=8)
        link_button(inner, "GitHub", GITHUB_URL).pack(side="left")
        tk.Label(inner, text="\u00b7", font=SMALL, fg=TEXT_DIM, bg=BG).pack(side="left", padx=8)
        link_button(inner, "will-o-cinnamon.com", WEBSITE_URL).pack(side="left")

    def _picture_page(self, parent):
        self.name_var.set(self.active.name if self.active is not None else "")
        pips = Card(parent, "PiPs")
        pips.pack(fill="x")
        row = tk.Frame(pips.body, bg=CARD_BG)
        row.pack(fill="x")
        for pip in self.pips:
            Button(row, pip.label(), lambda p=pip: self.set_active(p), primary=(pip is self.active),
                   bg=CARD_BG).pack(side="left", fill="x", expand=True, padx=(0, 6))
        Button(row, "+ New PiP", self.new_pip, bg=CARD_BG).pack(side="left", fill="x", expand=True)
        if self.active is not None:
            name_row = tk.Frame(pips.body, bg=CARD_BG)
            name_row.pack(fill="x", pady=(8, 0))
            tk.Label(name_row, text="Name", font=SMALL, fg=TEXT_MUTED, bg=CARD_BG).pack(side="left")
            field = entry(name_row, self.name_var, 20)
            field.pack(side="left", fill="x", expand=True, ipady=4, padx=(8, 0))
            field.bind("<Return>", lambda e: self._rename_active())
            field.bind("<FocusOut>", lambda e: self._rename_active())
            tk.Frame(pips.body, bg=CARD_BG, height=8).pack(fill="x")
            Button(pips.body, "Close this PiP", lambda: self.close_pip(self.active), bg=CARD_BG).pack(fill="x")

        src = Card(parent, "Source")
        src.pack(fill="x", pady=(10, 0))
        row = tk.Frame(src.body, bg=CARD_BG)
        row.pack(fill="x")
        Button(row, "Select window", self.select_window, primary=True, bg=CARD_BG).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        self.crop_btn = Button(row, "Crop", self.toggle_crop, bg=CARD_BG)
        self.crop_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        Button(row, "Reset", self.reset_crop, bg=CARD_BG).pack(side="left", fill="x", expand=True)

        size = Card(parent, "Size")
        size.pack(fill="x", pady=(10, 0))
        row1 = tk.Frame(size.body, bg=CARD_BG)
        row1.pack(fill="x")
        Button(row1, "\u2212  10%", lambda: self._act("scale", 0.9), bg=CARD_BG).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        Button(row1, "+  10%", lambda: self._act("scale", 1.1), bg=CARD_BG).pack(side="left", fill="x", expand=True)
        row2 = tk.Frame(size.body, bg=CARD_BG)
        row2.pack(fill="x", pady=(10, 0))
        tk.Label(row2, text="Width", font=SMALL, fg=TEXT_MUTED, bg=CARD_BG).pack(side="left")
        entry(row2, self.w_var, 6).pack(side="left", ipady=4, padx=(8, 16))
        tk.Label(row2, text="Height", font=SMALL, fg=TEXT_MUTED, bg=CARD_BG).pack(side="left")
        entry(row2, self.h_var, 6).pack(side="left", ipady=4, padx=(8, 0))
        Button(row2, "Apply", self.apply_typed_size, primary=True, bg=CARD_BG, width=92).pack(side="right")

        disp = Card(parent, "Display")
        disp.pack(fill="x", pady=(10, 0))
        switch_row(disp.body, "Show picture", "Hide this PiP without losing its selection",
                   self.visible_var, lambda: self._act("set_visible", self.visible_var.get()))
        switch_row(disp.body, "Always on top", "Keep this picture above other windows",
                   self.top_var, lambda: self._act("set_top", self.top_var.get()))
        switch_row(disp.body, "Click-through", "Clicks pass through the picture to what is below",
                   self.click_var, lambda: self._act("set_click_through", self.click_var.get()))
        switch_row(disp.body, "Forward clicks", "Clicks on the picture are sent to the program",
                   self.fwd_var, lambda: self._act("set_forward", self.fwd_var.get()))

    def _control_row(self, parent, key, title, desc):
        row = tk.Frame(parent, bg=CARD_BG)
        row.pack(fill="x", pady=4)
        text = tk.Frame(row, bg=CARD_BG)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text=title, font=UI_BOLD, fg=TEXT, bg=CARD_BG, anchor="w").pack(fill="x")
        tk.Label(text, text=desc, font=SMALL, fg=TEXT_DIM, bg=CARD_BG, anchor="w").pack(fill="x")
        Button(row, self.settings[key], lambda: self._cycle_control(key), bg=CARD_BG, width=92).pack(
            side="right", padx=(12, 0))

    def _cycle_control(self, key):
        """Next key for this action. A key another action already uses is skipped ('None' can repeat)."""
        used = {self.settings[k] for k, _, _ in CONTROL_ROWS if k != key}
        options = [k for k in MODIFIER_KEYS if k == "None" or k not in used]
        current = self.settings[key]
        nxt = options[(options.index(current) + 1) % len(options)] if current in options else options[0]
        self._set_setting(key, nxt)
        self._build_ui()

    def _setting_switch(self, parent, title, desc, key):
        var = tk.BooleanVar(value=bool(self.settings.get(key)))
        switch_row(parent, title, desc, var, lambda: self._set_setting(key, var.get()))

    def _settings_page(self, parent):
        pic = Card(parent, "New PiPs")
        pic.pack(fill="x")
        row = tk.Frame(pic.body, bg=CARD_BG)
        row.pack(fill="x", pady=(0, 6))
        text = tk.Frame(row, bg=CARD_BG)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text="Default width", font=UI_BOLD, fg=TEXT, bg=CARD_BG, anchor="w").pack(fill="x")
        tk.Label(text, text="Width of a new PiP, in pixels (160 to 3840)", font=SMALL, fg=TEXT_DIM,
                 bg=CARD_BG, anchor="w").pack(fill="x")
        field = entry(row, self.width_var, 6)
        field.pack(side="right", ipady=4)
        field.bind("<Return>", lambda e: self._save_width())
        field.bind("<FocusOut>", lambda e: self._save_width())
        self._setting_switch(pic.body, "Keep new PiPs on top", "New PiP windows start above other windows",
                             "default_on_top")
        self._setting_switch(pic.body, "Close a PiP when its window closes",
                             "Otherwise the PiP stays open and waits for a new window", "auto_close_pip")

        panel = Card(parent, "Panel")
        panel.pack(fill="x", pady=(10, 0))
        self._setting_switch(panel.body, "Start hidden in the tray", "Open straight to the tray icon",
                             "start_hidden")
        self._setting_switch(panel.body, "Ask before exiting", "Confirm when the X button is pressed",
                             "confirm_exit")
        self._setting_switch(panel.body, "Start with Windows", "Open PiP-Wisp in the tray when you sign in",
                             "start_with_windows")

        keys = Card(parent, "Controls")
        keys.pack(fill="x", pady=(10, 0))
        tk.Label(keys.body, text="Drag the picture to move it and a corner to resize it. Right-click for the menu. "
                                 "Click a key to change it.",
                 font=SMALL, fg=TEXT_DIM, bg=CARD_BG, anchor="w", justify="left", wraplength=360).pack(fill="x", pady=(0, 6))
        for key, title, desc in CONTROL_ROWS:
            self._control_row(keys.body, key, title, desc)

        data = Card(parent, "Reset")
        data.pack(fill="x", pady=(10, 0))
        tk.Label(data.body, text="Puts every setting back to its default. Custom themes are removed.",
                 font=SMALL, fg=TEXT_DIM, bg=CARD_BG, anchor="w", justify="left", wraplength=360).pack(fill="x", pady=(0, 8))
        Button(data.body, "Reset all settings", self.reset_settings, bg=CARD_BG).pack(fill="x")

    def _theme_page(self, parent):
        current = self.settings["theme"]
        custom = self.settings["custom_themes"]
        themes = Card(parent, "Themes")
        themes.pack(fill="x")
        for name in list(BUILTIN_NAMES) + sorted(custom):
            label = name + ("  (custom)" if name in custom else "")
            Button(themes.body, label, lambda n=name: self.apply_theme(n), primary=(name == current),
                   bg=CARD_BG, icon=theme_icon(name) if name in BUILTIN_NAMES else None).pack(fill="x", pady=(0, 6))
        row = tk.Frame(themes.body, bg=CARD_BG)
        row.pack(fill="x", pady=(4, 0))
        Button(row, "New theme", self.new_theme, bg=CARD_BG).pack(side="left", fill="x", expand=True, padx=(0, 6))
        if current in custom:
            Button(row, "Edit", lambda: self.edit_theme(current), bg=CARD_BG).pack(
                side="left", fill="x", expand=True, padx=(0, 6))
            Button(row, "Delete", lambda: self.delete_theme(current), bg=CARD_BG).pack(
                side="left", fill="x", expand=True)
        tk.Label(parent, text="Dark and Light use the accent colour set in your Windows settings.",
                 font=SMALL, fg=TEXT_DIM, bg=BG, anchor="w", justify="left", wraplength=WIN_W - 60).pack(fill="x", pady=(8, 0))
        if self.editing is not None:
            self._theme_editor(parent)

    def _theme_editor(self, parent):
        card = Card(parent, "Edit theme")
        card.pack(fill="x", pady=(10, 0))
        name_row = tk.Frame(card.body, bg=CARD_BG)
        name_row.pack(fill="x", pady=(0, 8))
        tk.Label(name_row, text="Name", font=UI, fg=TEXT_MUTED, bg=CARD_BG).pack(side="left")
        entry(name_row, self.edit_name, 18).pack(side="left", fill="x", expand=True, ipady=3, padx=(8, 0))
        for key, label in BASE_KEYS:
            row = tk.Frame(card.body, bg=CARD_BG)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=label, font=UI, fg=TEXT, bg=CARD_BG, anchor="w").pack(side="left", fill="x", expand=True)
            swatch = tk.Canvas(row, width=64, height=20, bg=CARD_BG, highlightthickness=0, bd=0, cursor="hand2")
            swatch.pack(side="right")
            self._paint_swatch(swatch, self.edit_base[key])
            swatch.bind("<Button-1>", lambda e, k=key: self._pick_colour(k))
        row = tk.Frame(card.body, bg=CARD_BG)
        row.pack(fill="x", pady=(12, 0))
        Button(row, "Save theme", self.save_theme, primary=True, bg=CARD_BG).pack(side="right", fill="x", expand=True)
        Button(row, "Cancel", self.cancel_theme, bg=CARD_BG).pack(side="right", fill="x", expand=True, padx=(0, 6))

    def _paint_swatch(self, canvas, colour):
        canvas.delete("all")
        canvas.create_rectangle(0, 0, 63, 19, fill=colour, outline=BORDER)

    # ----------------------------------------------------------- tabs and state

    def show_tab(self, key):
        if self.editing is not None and key != "theme":
            self.cancel_theme()
        self.tab = key
        self._build_ui()

    def refresh(self):
        """Brings the controls and status in line with the active PiP. Cheap; safe to call often."""
        p = self.active
        if p is not None:
            self.visible_var.set(p.visible)
            self.top_var.set(p.on_top)
            self.click_var.set(p.click_through)
            self.fwd_var.set(p.forward)
            self.w_var.set(str(p.area_w))
            self.h_var.set(str(p.area_h))
        if self.crop_btn is not None:
            self.crop_btn.set_text("Apply crop" if p is not None and p.crop_win else "Crop")
        if p is None:
            self.status.set("No PiP open", False)
        elif p.src and p.title:
            self.status.set(f"{p.label()}  \u00b7  {p.title[:48]}", True)
        else:
            self.status.set(f"{p.label()}  \u00b7  no window selected", False)

    def refresh_size(self):
        if self.active is not None:
            self.w_var.set(str(self.active.area_w))
            self.h_var.set(str(self.active.area_h))

    def set_active(self, pip):
        self.active = pip
        if self.root.state() != "withdrawn":
            self._build_ui()
        else:
            self.refresh()

    def _act(self, method, *args):
        if self.active is not None:
            getattr(self.active, method)(*args)

    def _rename_active(self):
        """Applies the name typed in the PiPs card to the active PiP. Empty names are ignored."""
        if self.active is None:
            return
        name = self.name_var.get().strip()[:32]
        if name and name != self.active.name:
            self.active.name = name
            self._build_ui()

    def toggle_crop(self):
        self._act("toggle_crop")

    def reset_crop(self):
        self._act("reset_crop")

    def apply_typed_size(self):
        """Width/Height boxes -> the active PiP. Values are kept within the allowed range."""
        if self.active is None:
            return
        try:
            w = int(self.w_var.get())
            h = int(self.h_var.get())
        except ValueError:
            self.refresh()
            return
        w = min(max(w, PipView.MIN_W), 3840)
        h = min(max(h, PipView.MIN_H), 2160)
        self.active.set_area_size(w, h)
        self.refresh()

    def _set_setting(self, key, value):
        self.settings[key] = value
        save_setting(key, value)
        if key == "start_with_windows":
            set_start_with_windows(value)

    def _save_width(self):
        try:
            value = int(self.width_var.get())
        except ValueError:
            value = None
        if value is not None and 160 <= value <= 3840:
            self._set_setting("default_width", value)
        self.width_var.set(str(self.settings["default_width"]))

    def reset_settings(self):
        if not messagebox.askyesno("PiP-Wisp", "Reset all settings to their defaults? Custom themes will be removed.",
                                   parent=self.root):
            return
        save_settings(dict(DEFAULT_SETTINGS))
        self.settings = load_settings()
        self.width_var.set(str(self.settings["default_width"]))
        self.editing = None
        apply_palette(palette_for(self.settings["theme"], self.settings))
        self._theme_changed()

    # ----------------------------------------------------------- themes

    def current_theme_icon(self):
        """Icon for the Theme button: the active built-in theme's picture (none for custom themes)."""
        name = self.settings["theme"]
        return theme_icon(name) if name in BUILTIN_NAMES else None

    def _theme_changed(self):
        """Redraws the panel in the new colours."""
        self._build_ui()

    def apply_theme(self, name):
        self.editing = None
        self._set_setting("theme", name)
        apply_palette(palette_for(name, self.settings))
        self._theme_changed()

    def new_theme(self):
        self.editing = ""
        self.edit_base = base_for(self.settings["theme"], self.settings)
        self.edit_name.set("My theme")
        self._preview_edit()

    def edit_theme(self, name):
        self.editing = name
        self.edit_base = dict(self.settings["custom_themes"][name])
        self.edit_name.set(name)
        self._preview_edit()

    def _preview_edit(self):
        apply_palette(derive(self.edit_base))
        self.root.after_idle(self._theme_changed)

    def _pick_colour(self, key):
        result = colorchooser.askcolor(color=self.edit_base[key], title="Pick a colour", parent=self.root)
        if result and result[1]:
            self.edit_base[key] = result[1]
            self._preview_edit()

    def save_theme(self):
        name = self.edit_name.get().strip() or "My theme"
        if name in BUILTIN_NAMES:
            name = f"{name} (custom)"
        custom = dict(self.settings["custom_themes"])
        if self.editing and self.editing != name:
            custom.pop(self.editing, None)
        custom[name] = dict(self.edit_base)
        self.settings["custom_themes"] = custom
        save_setting("custom_themes", custom)
        self.editing = None
        self.apply_theme(name)

    def cancel_theme(self):
        self.editing = None
        apply_palette(palette_for(self.settings["theme"], self.settings))
        self._theme_changed()

    def delete_theme(self, name):
        if not messagebox.askyesno("PiP-Wisp", f"Delete the theme '{name}'?", parent=self.root):
            return
        custom = dict(self.settings["custom_themes"])
        custom.pop(name, None)
        self.settings["custom_themes"] = custom
        save_setting("custom_themes", custom)
        self.apply_theme("Cinnamon")

    # ----------------------------------------------------------- PiP windows

    def _make_pip(self):
        number = 1 + max([p.number for p in self.pips] or [0])
        pip = PipView(self, number)
        self.pips.append(pip)
        return pip

    def new_pip(self):
        pip = self._make_pip()
        self.set_active(pip)
        self.select_window(pip)

    def close_pip(self, pip):
        if pip not in self.pips:
            return
        self.pips.remove(pip)
        pip.close()
        if self.active is pip:
            self.active = self.pips[-1] if self.pips else None
        self._build_ui() if self.root.state() != "withdrawn" else self.refresh()

    def select_window(self, target=None):
        """Pick the window to show. Goes to the active PiP, or to a new one when there is none."""
        if target is None:
            target = self.active or self._make_pip()
            self.set_active(target)
        self.root.update_idletasks()
        wins = list_windows({top_level_hwnd(self.root.winfo_id())})

        dlg = tk.Toplevel(self.root)
        dlg.title("Select a window")
        dlg.configure(bg=BG)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        body = tk.Frame(dlg, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=16)
        tk.Label(body, text="Select a window", font=HEAD_SMALL, fg=TEXT, bg=BG, anchor="w").pack(fill="x")
        tk.Label(body, text=f"Choose the window to show in {target.label()}.", font=SMALL,
                 fg=TEXT_MUTED, bg=BG, anchor="w").pack(fill="x", pady=(2, 10))

        query = tk.StringVar()
        search = entry(body, query, 40)
        search.pack(fill="x", ipady=5, pady=(0, 10))

        listwrap = tk.Frame(body, bg=CARD_BG)
        listwrap.pack(fill="both", expand=True)
        lb = tk.Listbox(listwrap, width=64, height=14, font=UI, bg=CARD_BG, fg=TEXT,
                        selectbackground=PINK, selectforeground=ON_PINK, relief="flat",
                        highlightthickness=0, bd=0, activestyle="none")
        sb = tk.Scrollbar(listwrap, command=lb.yview, bg=CARD_BG, troughcolor=CARD_BG,
                          activebackground=PINK, bd=0, relief="flat", width=10)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)

        shown = []

        def fill(*_):
            needle = query.get().strip().lower()
            lb.delete(0, "end")
            shown.clear()
            for hwnd, title in wins:
                if needle in title.lower():
                    shown.append((hwnd, title))
                    lb.insert("end", title)
            if shown:
                lb.selection_set(0)

        def choose(_event=None):
            sel = lb.curselection()
            if not sel:
                return
            hwnd, title = shown[sel[0]]
            dlg.destroy()
            target.attach(hwnd, title)

        query.trace_add("write", fill)
        fill()
        lb.bind("<Double-Button-1>", choose)
        lb.bind("<Return>", choose)
        search.bind("<Return>", choose)
        search.bind("<Down>", lambda e: (lb.focus_set(), "break")[1])

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        Button(row, "Select", choose, primary=True, bg=BG, width=110).pack(side="right")
        Button(row, "Cancel", dlg.destroy, bg=BG, width=96).pack(side="right", padx=(0, 8))
        search.focus_set()

    # ----------------------------------------------------------- housekeeping

    def watch(self):
        for pip in list(self.pips):
            pip.watch()
        self.root.after(500, self.watch)

    def show_panel(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._show_on_taskbar()
        self._build_ui()

    def hide_panel(self):
        self.root.withdraw()

    def on_close_request(self):
        """The X button: quit, but only after the user confirms (unless they chose not to be asked)."""
        if not self.settings.get("confirm_exit", True):
            self.close()
            return
        dialog = ExitDialog(self.root)
        if dialog.result:
            if dialog.dont_ask.get():
                self._set_setting("confirm_exit", False)
            self.close()

    # ----------------------------------------------------------- tray icon

    def _start_tray(self):
        """Notification-area icon: click it to open the panel, right-click for the menu."""
        if pystray is None:
            return
        icon_path = resource_path("tray-icon.png")
        if not os.path.exists(icon_path):
            icon_path = resource_path("icon-256.png")
        if not os.path.exists(icon_path):
            icon_path = resource_path("icon-64.png")
        if not os.path.exists(icon_path):
            return
        menu = pystray.Menu(
            pystray.MenuItem("Show panel", lambda i, it: self._cmds.put(self.show_panel), default=True),
            pystray.MenuItem("Show / hide pictures", lambda i, it: self._cmds.put(self.tray_toggle_pictures)),
            pystray.MenuItem("New PiP", lambda i, it: self._cmds.put(self.tray_new_pip)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit PiP-Wisp", lambda i, it: self._cmds.put(self.close)),
        )
        self.tray = pystray.Icon("PiP-Wisp", PILImage.open(icon_path), "PiP-Wisp", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _poll_tray(self):
        """Runs on the Tk thread: carries out the tray actions queued from the tray thread."""
        try:
            while True:
                self._cmds.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_tray)

    def tray_toggle_pictures(self):
        shown = [p for p in self.pips if p.thumb]
        if not shown:
            return
        any_visible = any(p.visible for p in shown)
        for p in shown:
            p.set_visible(not any_visible)

    def tray_new_pip(self):
        self.show_panel()
        self.new_pip()

    # ----------------------------------------------------------- quitting

    def close(self):
        for pip in list(self.pips):
            pip.close()
        self.pips.clear()
        self.active = None
        if self.tray:
            self.tray.stop()
            self.tray = None
        self.root.destroy()

    def check_for_updates(self):
        """The Check for updates link: looks now and says so when there is nothing new."""
        self.status.set("Checking for updates...", False)
        threading.Thread(target=self._check_for_update, kwargs={"manual": True}, daemon=True).start()

    def _check_for_update(self, manual=False):
        """Runs on a background thread. At startup it stays quiet unless there is an update.
        When asked from the panel it also reports that you are up to date, or that GitHub can't be reached."""
        try:
            req = urllib.request.Request(UPDATE_API, headers={"Accept": "application/vnd.github+json",
                                                              "User-Agent": "PiP-Wisp"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                release = json.loads(resp.read().decode("utf-8"))
            latest = release.get("tag_name", "")
            setup = next((a.get("browser_download_url") for a in release.get("assets", [])
                          if a.get("name") == "PiP-Wisp-Setup.exe"), None)
            if setup and version_tuple(latest) > version_tuple(VERSION):
                self._cmds.put(lambda: self._offer_update(latest, setup))
            elif manual:
                self._cmds.put(lambda: self.status.set(f"You have the latest version (v{VERSION})", True))
        except Exception:
            if manual:
                self._cmds.put(lambda: self.status.set("Couldn't reach GitHub to check for updates", False))

    def _offer_update(self, version, url):
        """Runs on the Tk thread. Nothing changes unless the person says yes."""
        if UpdateDialog(self.root, version).result:
            self._install_update(url)

    def _install_update(self, url):
        path = os.path.join(tempfile.gettempdir(), "PiP-Wisp-Setup.exe")
        try:
            with urllib.request.urlopen(url, timeout=60) as resp, open(path, "wb") as out:
                shutil.copyfileobj(resp, out)
        except Exception:
            messagebox.showerror("Update failed", "Could not download the update. Check your internet connection and try again.",
                                 parent=self.root)
            return
        subprocess.Popen([path])
        self.close()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    PipWindow().run()
