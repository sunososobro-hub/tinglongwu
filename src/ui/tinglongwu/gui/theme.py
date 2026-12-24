"""Colour, type and spacing tokens for the desktop GUI (#1820, #1821). The GUI reads colours only from here (plus the speaker palette in
core.py); no raw hex anywhere else. Every token exists in both themes with the same names."""
import functools
import sys

# semantic tokens per theme: one warning, one error, one muted per theme
TOKENS = {
    "dark": {"bg": "#0c0d10", "surface": "#131418", "separator": "#272a31", "text": "#e8e9ed", "text_muted": "#8d919c",
             "accent": "#2f57d9", "warning": "#dba74a", "error": "#f58a82", "success": "#2ea043",
             "grip": "#555555", "grip_hover": "#2e86de"},
    "light": {"bg": "#ffffff", "surface": "#f6f7fa", "separator": "#dfe2ea", "text": "#1d2447", "text_muted": "#5b6390",
              "accent": "#3f5fe0", "warning": "#a85400", "error": "#c0392b", "success": "#2ea043",
              "grip": "#555555", "grip_hover": "#2e86de"},
}
GRIP, GRIP_HOVER = TOKENS["dark"]["grip"], TOKENS["dark"]["grip_hover"]
WARNING_LIGHT = TOKENS["light"]["warning"]
SIDE_ACTIVE_FG = "#ffffff"  # text on the accent pill / active menu entry
BAR_BTN, BAR_BTN_ACTIVE = "#2a2a2a", "#3a3a3a"  # floating-subtitle bar buttons


def _pal(t):
    return {"win": t["surface"], "bg": t["bg"], "sep": t["separator"], "fg": t["text"], "muted": t["text_muted"],
            "accent": t["accent"], "warn": t["warning"], "err": t["error"], "ok": t["success"]}


# #1662 Linear-style palette (see TOKENS); PAL keeps the short keys the GUI code uses
PAL = {k: _pal(v) for k, v in TOKENS.items()}
# #2183: no grey box behind the other side's translation (background = window); the newest line is brighter text
BUBBLE = {"dark": {"bg": "#0c0d10", "other": ("#0c0d10", "#c9ccd4"), "me": ("#2f57d9", "#ffffff"),
                   "latest": ("#0c0d10", "#ffffff"), "sub": "#8d919c", "head": "#8d919c"},
          "light": {"bg": "#ffffff", "other": ("#ffffff", "#333b61"), "me": ("#cfe0ff", "#10224d"),
                    "latest": ("#ffffff", "#05091f"), "sub": "#5b6390", "head": "#5b6390"}}
# #1644: notes (重點整理) window per theme: time range muted, bullets in the notes accent (violet)
NOTES = {"dark": {"bg": "#0e1015", "fg": "#e6e8ee", "title": "#ffffff", "when": "#8a90a0", "mark": "#b79cff"},
         "light": {"bg": "#ffffff", "fg": "#1d2447", "title": "#10224d", "when": "#5b6390", "mark": "#6b4fd8"}}
FG_FINAL, FG_DRAFT, FG_SRC, BG = "#ffffff", "#8a8a8a", "#b8c4d6", "#101010"
SIDE = {"dark": {"top": "#1d2447", "bottom": "#2c2350", "fg": "#eef0ff", "sub": "#a9b1d6", "pill": "#4a63d8",
                 "wave": "#3a3f72"},
        "light": {"top": "#e9eeff", "bottom": "#e3dcfa", "fg": "#1d2447", "sub": "#5b6390", "pill": "#4a63d8",
                  "wave": "#cfd3f3"}}
ACCENT_HOVER = "#4a70ee"  # #2183: the primary Start button under the pointer
# #455: control-bar status dot: idle / models loading / listening (fully offline) / stopped on an error
DOT = {"idle": "#8a8a8a", "loading": "#e0a000", "on": "#2ea043", "error": "#d0453a"}

# #2212 (GUI v2, owner-approved look): flat card layout, same names in both themes (#2321). `V2` stays the dark set
# (the sidebar reads it directly); pills, key hints and the history page ask `v2_palette()` for the resolved theme.
V2_SETS = {
    "dark": {"bg": "#0a1020", "sidebar": "#0d1526", "card": "#111a2e", "card_hi": "#16233f", "border": "#1d2a47",
             "text": "#e8eefc", "muted": "#8fa0c4", "accent": "#4aa3ff", "primary": "#2f7fe6"},
    "light": {"bg": "#ffffff", "sidebar": "#eef1f8", "card": "#eef1f8", "card_hi": "#dfe6f6", "border": "#c4cde4",
              "text": "#1d2447", "muted": "#4a5280", "accent": "#1f5fd0", "primary": "#2f7fe6"},
}
V2 = V2_SETS["dark"]
_v2_state = {"name": "dark", "listeners": []}


def v2_palette(name=None):
    """The v2 colour set for `name` ('dark' / 'light'), or for the theme the app resolved last (default dark)."""
    return V2_SETS["light" if (name or _v2_state["name"]) == "light" else "dark"]


def tokens(name=None):
    """The TOKENS set (warning, success, text_muted ...) of the resolved theme, same resolution as `v2_palette`."""
    return TOKENS["light" if (name or _v2_state["name"]) == "light" else "dark"]


def set_v2_theme(name):
    """The app calls this when the resolved theme changes; every registered redraw callback runs once if it did."""
    name = "light" if name == "light" else "dark"
    if name == _v2_state["name"]:
        return
    _v2_state["name"] = name
    for fn in list(_v2_state["listeners"]):
        try:
            fn()
        except Exception:  # noqa: BLE001 - a destroyed widget must not stop the others
            pass


def on_v2_change(fn):
    """Call `fn()` after a theme switch; returns a function that removes it (call it when the widget is destroyed)."""
    _v2_state["listeners"].append(fn)
    return lambda: fn in _v2_state["listeners"] and _v2_state["listeners"].remove(fn)


V2_ICONS = ("#4aa3ff", "#3ecf8e", "#f0a64a", "#c78bff", "#ff7a90")  # round history-card icons
V2_RADIUS = 10  # px, Canvas smooth-polygon corners (no gradients / glass / glow)
BRAND = ("聽攏有", "TingLongWu")  # name per #1020 (a test forbids 聽龍); issue #2212 wrote 聽龍


def round_rect_points(x0, y0, x1, y1, r):
    """Points of a rounded rectangle for Canvas.create_polygon(..., smooth=True); r is capped to half the short side."""
    r = max(0, min(r, (x1 - x0) // 2, (y1 - y0) // 2))
    return (x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
            x0, y1 - r, x0, y0 + r, x0, y0)


# #1821: type scale (points) and spacing scale (px). app.py takes every font size and gap from here; the user's subtitle
# size setting (settings["font_size"] / ["log_font_size"]) scales the transcript fonts through small_size / bump.
FONT_FAMILY = "Microsoft JhengHei UI" if sys.platform == "win32" else "TkDefaultFont"
TYPE = {"caption": 10, "body": 11, "title": 12, "heading": 14, "display": 15}
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}


def font(role, bold=False, family=None):
    """Tk font tuple for a type-scale role (caption, body, title, heading, display)."""
    fam = family or FONT_FAMILY
    return (fam, TYPE[role], "bold") if bold else (fam, TYPE[role])


def small_size(n, floor=8):
    """Secondary text next to subtitle size n (two thirds of it, never below floor)."""
    return max(floor, n * 2 // 3)


def bump(n, d=1):
    """Subtitle size n shifted by d points (emphasis next to the user-chosen size)."""
    return n + d


@functools.lru_cache(maxsize=1)  # read once per run: the GUI asks on every redraw
def system_appearance():
    """'dark' or 'light' from the OS setting (Windows AppsUseLightTheme, macOS AppleInterfaceStyle); 'dark' when unknown."""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
        if sys.platform == "darwin":
            import subprocess
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True,
                               timeout=2)
            return "dark" if r.stdout.strip().lower() == "dark" else "light"
    except Exception:  # noqa: BLE001
        pass
    return "dark"


def resolve_theme(setting, probe=None):
    """#1822: the theme to draw. 'dark' / 'light' force that theme; anything else ('auto', missing) follows the system."""
    if setting in ("dark", "light"):
        return setting
    return "light" if (probe or system_appearance)() == "light" else "dark"
