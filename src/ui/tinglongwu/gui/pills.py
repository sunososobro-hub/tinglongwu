"""#2212 (GUI v2, PR 2): rounded "pill" button drawn on a Canvas (Tkinter only, no new dependency). Its size comes from the
measured text, so a label is never clipped, whatever the language or font. Colours come from theme.V2."""
import tkinter as tk
import tkinter.font as tkfont

from . import theme

PAD_X, PAD_Y = theme.SPACE["xs"], theme.SPACE["xs"]  # compact: the main window stays narrow (#1028)
CHECK = "\u2713"  # a checked toggle pill shows this before its text


def pill_size(text_w: int, text_h: int) -> tuple:
    """(width, height) of a pill around text of the measured size."""
    return text_w + 2 * PAD_X, text_h + 2 * PAD_Y


class Pill(tk.Canvas):
    """A button (command) or, with variable (a tk.BooleanVar), a toggle that shows a check mark while it is on."""

    def __init__(self, master, text, command=None, variable=None, **kw):
        kw.setdefault("bg", theme.V2["bg"])  # the corners show the parent's colour: pass it with bg=
        super().__init__(master, highlightthickness=0, bd=0, cursor="hand2", takefocus=1, **kw)
        self._text, self._command, self._var, self._hover = text, command, variable, False
        self._font = tkfont.nametofont("TkSmallCaptionFont", root=self)  # small: Russian / Linux fonts run wide (#1632), the row stays narrow
        if variable is not None:
            variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Button-1>", self._click)
        self.bind("<Key-space>", self._click)
        self.bind("<Key-Return>", self._click)
        self._draw()

    @property
    def checked(self) -> bool:
        return bool(self._var.get()) if self._var is not None else False

    def shown_text(self) -> str:
        return (CHECK + " " if self.checked else "") + self._text

    def configure(self, cnf=None, **kw):
        """text= relabels the pill (App._tx / relabel() call configure(text=...) on every language switch)."""
        if "text" in kw:
            self._text = kw.pop("text")
            self._draw()
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    def set_text(self, text: str):
        self._text = text
        self._draw()

    def _set_hover(self, on: bool):
        self._hover = on
        self._draw()

    def _click(self, _e=None):
        if self._var is not None:
            self._var.set(not self._var.get())
        if self._command:
            self._command()

    def _draw(self):
        txt = self.shown_text()
        # reserve the width of the checked text, so toggling never moves the pills next to it
        w, h = pill_size(max(self._font.measure(txt), self._font.measure(CHECK + " " + self._text)), self._font.metrics("linespace"))
        self.configure(width=w, height=h)
        self.delete("all")
        fill = theme.V2["card_hi"] if (self._hover or self.checked) else theme.V2["card"]
        edge = theme.V2["accent"] if self.checked else theme.V2["border"]
        self.create_polygon(theme.round_rect_points(1, 1, w - 1, h - 1, theme.V2_RADIUS), smooth=True, fill=fill,
                            outline=edge)
        self.create_text(w // 2, h // 2, text=txt, font=self._font, fill=theme.V2["text"])
