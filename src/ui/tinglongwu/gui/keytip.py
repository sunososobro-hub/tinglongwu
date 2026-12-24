"""#2292: a small hover tip that shows a control's key hint (text only, so the main window keeps its #1028 width)."""
from . import theme


def attach_tip(widget, text_fn):
    """Show `text_fn()` in a borderless tip under `widget` while the pointer is on it; returns the show/hide pair."""
    import tkinter as tk

    state = {"w": None}

    def hide(_e=None):
        w, state["w"] = state["w"], None
        if w is not None:
            w.destroy()

    def show(_e=None):
        text = text_fn()
        if not text or state["w"] is not None:
            return
        tw = tk.Toplevel(widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 4}")
        v2 = theme.v2_palette()
        tk.Label(tw, text=text, bg=v2["card"], fg=v2["text"], bd=1, relief="solid", padx=6, pady=2,
                 font=(theme.FONT_FAMILY, theme.TYPE["caption"])).pack()
        state["w"] = tw

    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")
    return show, hide
