"""#2212 PR 2: rounded pill buttons for the live page's second row (v2 look). Canvas smooth polygon, stdlib Tk only.
The width always comes from the measured label, so a pill is never clipped (the old ttk buttons had fixed widths)."""
from . import theme

PAD_X, PAD_Y = 8, 4  # px around the label
ICON_PAD_X = 6  # px at each end of a pill that carries an icon (the icon takes the room, #2329)


ICON_GAP = 2  # px between a pill's icon and its label
ICON_NAMES = ("copy", "topics")
# #2329: characters for the ttk buttons (Freeze / Start / Stop); every system font has them, no image file
ICON_CHARS = {"start": "\u25b6", "stop": "\u25a0", "freeze": "\u2016", "resume": "\u25b6"}


def icon_label(icon: str, text: str) -> str:
    """Button label with its icon character in front; the text stays the translated label (#2329)."""
    return ICON_CHARS[icon] + " " + text


def plain_label(text: str) -> str:
    """Inverse of `icon_label`: the label without a leading icon character (for tests and accessible names)."""
    first = text[:1]
    return text[2:] if first in ICON_CHARS.values() and text[1:2] == " " else text


def icon_px(text_h: int) -> int:
    """Side of the square a pill icon is drawn in: the label's line height."""
    return max(8, text_h - 6)


def pill_size(text_w: int, text_h: int, pad_x: int = PAD_X, pad_y: int = PAD_Y, check: bool = False, icon: bool = False):
    """(width, height) of a pill for a label of text_w x text_h px; a check pill adds room for the tick,
    an icon pill for the icon and its gap."""
    tick = text_h if check else 0
    ico = icon_px(text_h) + ICON_GAP if icon else 0
    if icon:
        pad_x = min(pad_x, ICON_PAD_X)
    return text_w + 2 * pad_x + tick + ico, text_h + 2 * pad_y


def draw_icon(cv, name: str, x: int, y: int, size: int, color: str, tag: str = "icon"):
    """Draw icon `name` in the square (x, y, x + size, y + size) on Canvas `cv` with lines / rectangles in `color`."""
    if name == "copy":  # two overlapping sheets
        s = max(4, size * 2 // 3)
        cv.create_rectangle(x + size - s, y, x + size - 1, y + s - 1, outline=color, tags=tag)
        cv.create_rectangle(x, y + size - s, x + s - 1, y + size - 1, outline=color, fill=cv.cget("bg"), tags=tag)
    elif name == "topics":  # a bulleted list: three dots with three lines
        for i in range(3):
            cy = y + (2 * i + 1) * size // 6
            cv.create_rectangle(x, cy - 1, x + 1, cy, outline=color, fill=color, tags=tag)
            cv.create_line(x + 4, cy, x + size - 1, cy, fill=color, tags=tag)
    else:
        raise ValueError(f"unknown pill icon: {name}")


def pill_colors(active: bool, hover: bool, name=None):
    """(fill, text, outline) from the v2 palette of the resolved theme: active = selected / on, hover lifts the card."""
    v2 = theme.v2_palette(name)
    if active:
        return v2["accent"], v2["bg"], v2["accent"]
    return (v2["card_hi"] if hover else v2["card"]), v2["text"], v2["border"]


def label_text(text: str, on, check: bool = False) -> str:
    """Label with a tick in front when a check pill is on (the tick is text, so the width follows the measure)."""
    return ("✓ " if check and on else "") + text


def parent_bg(parent):
    """Background of `parent` (tk or ttk), so the canvas corners outside the round shape match it (#2321)."""
    import tkinter as tk
    from tkinter import ttk

    try:
        return parent.cget("background")
    except tk.TclError:
        pass
    try:
        style = parent.cget("style") or parent.winfo_class()
        return ttk.Style(parent).lookup(style, "background") or theme.v2_palette()["bg"]
    except tk.TclError:
        return theme.v2_palette()["bg"]


def make_pill(parent, text, command=None, variable=None, bg=None, icon=None):
    """A Canvas pill; with a BooleanVar it toggles and shows the tick, otherwise it is a plain button.
    `icon` ("copy" / "topics", #2329) draws a small line icon in front of the label, in the label's colour.
    It redraws itself when the app switches theme (#2321)."""
    import tkinter as tk
    import tkinter.font as tkfont

    fnt = tkfont.Font(family=theme.FONT_FAMILY, size=theme.TYPE["caption"])
    check = variable is not None
    cv = tk.Canvas(parent, highlightthickness=0, bd=0, bg=bg or parent_bg(parent), cursor="hand2")
    state = {"hover": False}

    def draw(*_):
        on = bool(variable.get()) if check else False
        shown = label_text(text, on, check)
        lh = fnt.metrics("linespace")
        w, h = pill_size(max(fnt.measure(shown), fnt.measure("✓ " + text) if check else 0), lh, icon=bool(icon))
        fill, fg, line = pill_colors(on, state["hover"])
        cv.delete("all")
        cv.configure(width=w, height=h, bg=bg or parent_bg(parent))
        cv.create_polygon(theme.round_rect_points(1, 1, w - 1, h - 1, h // 2), smooth=True, fill=fill, outline=line)
        if icon:
            ip = icon_px(lh)
            x0 = ICON_PAD_X
            draw_icon(cv, icon, x0, (h - ip) // 2, ip, fg)
            cv.create_text(x0 + ip + ICON_GAP + (w - 2 * x0 - ip - ICON_GAP) // 2, h // 2, text=shown, fill=fg, font=fnt)
        else:
            cv.create_text(w // 2, h // 2, text=shown, fill=fg, font=fnt)

    def click(_e=None):
        if check:
            variable.set(not variable.get())
        if command:
            command()

    cv.bind("<Button-1>", click)
    cv.bind("<Enter>", lambda e: (state.update(hover=True), draw()))
    cv.bind("<Leave>", lambda e: (state.update(hover=False), draw()))
    if check:
        variable.trace_add("write", draw)
    cv.bind("<Destroy>", lambda e: e.widget is cv and off(), add="+")
    off = theme.on_v2_change(lambda: cv.winfo_exists() and draw())
    draw()
    return cv


TAG_PAD_X, TAG_PAD_Y = 6, 2  # px around a tag's text (smaller than a pill: a tag is a state, not a button)


def tag_colors(token: str, name=None):
    """(fill, text, outline) of a state tag: the text and outline take the colour of the token `token`
    (warning / success / error / text_muted), the fill is the card colour of the resolved theme (#2328)."""
    return theme.v2_palette(name)["card"], theme.tokens(name)[token], theme.tokens(name)[token]


def speed_token(on_gpu: bool, load_pct) -> str:
    """Token of the speed tag: error at a load of 85 % or more, else warning while a GPU (NVIDIA or Vulkan) works, else muted."""
    if load_pct is not None and load_pct >= 85:
        return "error"
    return "warning" if on_gpu else "text_muted"


def make_tag(parent, text, token, bg=None):
    """#2328: a small rounded, text-only state tag (Canvas, sized from its text). `cv.set_tag(text, token)` changes
    it; it redraws on a theme switch like a pill."""
    import tkinter as tk
    import tkinter.font as tkfont

    fnt = tkfont.Font(family=theme.FONT_FAMILY, size=theme.TYPE["caption"] - 1)  # one step under a pill: Linux fonts run wide (#1632)
    cv = tk.Canvas(parent, highlightthickness=0, bd=0, bg=bg or parent_bg(parent))
    state = {"text": text, "token": token}

    def draw(*_):
        w, h = pill_size(fnt.measure(state["text"]), fnt.metrics("linespace"), TAG_PAD_X, TAG_PAD_Y)
        fill, fg, line = tag_colors(state["token"])
        cv.delete("all")
        cv.configure(width=w, height=h, bg=bg or parent_bg(parent))
        cv.create_polygon(theme.round_rect_points(1, 1, w - 1, h - 1, h // 2), smooth=True, fill=fill, outline=line)
        cv.create_text(w // 2, h // 2, text=state["text"], fill=fg, font=fnt)

    def set_tag(new_text=None, new_token=None):
        if new_text is not None:
            state["text"] = new_text
        if new_token is not None:
            state["token"] = new_token
        draw()

    cv.set_tag = set_tag
    cv.tag_state = state
    cv.bind("<Destroy>", lambda e: e.widget is cv and off(), add="+")
    off = theme.on_v2_change(lambda: cv.winfo_exists() and draw())
    draw()
    return cv


AVATAR_PX = 22  # #2212: diameter of the round speaker avatar next to a speaker's first line


def avatar_box(size: int = AVATAR_PX, pad: int = 1):
    """(x0, y0, x1, y1) of the avatar circle inside a square Canvas of `size` px (a `pad` px margin keeps the edge crisp)."""
    return pad, pad, size - pad, size - pad


def make_avatar(parent, text, color, fg, bg, size: int = AVATAR_PX, command=None):
    """#2212: a round, coloured avatar with the speaker number / first letter inside. Canvas oval, stdlib Tk only; the
    caller embeds it in the log with Text.window_create (deleting the log text destroys it with the rows)."""
    import tkinter as tk

    cv = tk.Canvas(parent, width=size, height=size, highlightthickness=0, bd=0, bg=bg,
                   cursor="hand2" if command else "")
    cv.create_oval(*avatar_box(size), fill=color, outline=color, tags="avatar")
    cv.create_text(size // 2, size // 2, text=text, fill=fg, font=theme.font("caption", bold=True), tags="avatar")
    if command is not None:
        cv.bind("<Button-1>", lambda _e: command())
    return cv
