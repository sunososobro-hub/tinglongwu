"""#2212 PR 2: rounded pill buttons for the live page's second row (v2 look). Canvas smooth polygon, stdlib Tk only.
The width always comes from the measured label, so a pill is never clipped (the old ttk buttons had fixed widths)."""
from . import theme

PAD_X, PAD_Y = 8, 4  # px around the label


def pill_size(text_w: int, text_h: int, pad_x: int = PAD_X, pad_y: int = PAD_Y, check: bool = False):
    """(width, height) of a pill for a label of text_w x text_h px; a check pill adds room for the tick."""
    tick = text_h if check else 0
    return text_w + 2 * pad_x + tick, text_h + 2 * pad_y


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


def make_pill(parent, text, command=None, variable=None, bg=None):
    """A Canvas pill; with a BooleanVar it toggles and shows the tick, otherwise it is a plain button.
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
        w, h = pill_size(max(fnt.measure(shown), fnt.measure("✓ " + text) if check else 0), fnt.metrics("linespace"))
        fill, fg, line = pill_colors(on, state["hover"])
        cv.delete("all")
        cv.configure(width=w, height=h, bg=bg or parent_bg(parent))
        cv.create_polygon(theme.round_rect_points(1, 1, w - 1, h - 1, h // 2), smooth=True, fill=fill, outline=line)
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
