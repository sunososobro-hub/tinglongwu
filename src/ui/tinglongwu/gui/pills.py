"""#2212 PR 2: rounded pill buttons for the live page's second row (v2 look). Canvas smooth polygon, stdlib Tk only.
The width always comes from the measured label, so a pill is never clipped (the old ttk buttons had fixed widths)."""
from . import theme

PAD_X, PAD_Y = 14, 5  # px around the label


def pill_size(text_w: int, text_h: int, pad_x: int = PAD_X, pad_y: int = PAD_Y, check: bool = False):
    """(width, height) of a pill for a label of text_w x text_h px; a check pill adds room for the tick."""
    tick = text_h if check else 0
    return text_w + 2 * pad_x + tick, text_h + 2 * pad_y


def pill_colors(active: bool, hover: bool):
    """(fill, text, outline) from the v2 palette: active = selected / on, hover lifts the card colour."""
    v2 = theme.V2
    if active:
        return v2["accent"], v2["bg"], v2["accent"]
    return (v2["card_hi"] if hover else v2["card"]), v2["text"], v2["border"]


def label_text(text: str, on, check: bool = False) -> str:
    """Label with a tick in front when a check pill is on (the tick is text, so the width follows the measure)."""
    return ("✓ " if check and on else "") + text


def make_pill(parent, text, command=None, variable=None, bg=None):
    """A Canvas pill; with a BooleanVar it toggles and shows the tick, otherwise it is a plain button."""
    import tkinter as tk
    import tkinter.font as tkfont

    fnt = tkfont.Font(family=theme.FONT_FAMILY, size=theme.TYPE["caption"])
    check = variable is not None
    cv = tk.Canvas(parent, highlightthickness=0, bd=0, bg=bg or theme.V2["bg"], cursor="hand2")
    state = {"hover": False}

    def draw(*_):
        on = bool(variable.get()) if check else False
        shown = label_text(text, on, check)
        w, h = pill_size(max(fnt.measure(shown), fnt.measure("✓ " + text) if check else 0), fnt.metrics("linespace"))
        fill, fg, line = pill_colors(on, state["hover"])
        cv.delete("all")
        cv.configure(width=w, height=h)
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
    draw()
    return cv
