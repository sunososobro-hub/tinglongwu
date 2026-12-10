"""#2212 PR 5: the history page (v2 look): pill filters + search box + one card per saved transcript.
Tk only (stdlib). The data comes from history.py; the card click opens the saved file with the system viewer."""
from . import history, theme
from .pills import make_pill

CARD_H = 56


def icon_color(s):
    """Stable icon colour per transcript (same file, same colour)."""
    return theme.V2_ICONS[sum(map(ord, s.path.name)) % len(theme.V2_ICONS)]


def open_file(path):
    import os
    import subprocess
    import sys

    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - the user's own saved transcript
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def card_colors(selected, hover):
    """(fill, outline) of a history card: the selected row gets the highlight fill and the accent outline."""
    v2 = theme.V2
    return (v2["card_hi"] if selected or hover else v2["card"]), (v2["accent"] if selected else v2["border"])


class HistoryPage:
    def __init__(self, master, folder, t, opener=open_file):
        import tkinter as tk

        self.folder, self.t, self.opener, self.mode = folder, t, opener, "all"
        self.selected = None  # path of the highlighted card
        self.win = w = tk.Toplevel(master)
        w.title(t("gui_menu_history"))
        w.configure(background=theme.V2["bg"])
        w.geometry("560x520")
        bar = tk.Frame(w, background=theme.V2["bg"])
        bar.pack(fill="x", padx=16, pady=(16, 8))
        for mode in history.FILTERS:
            make_pill(bar, t("gui_hist_" + mode), command=lambda m=mode: self.set_mode(m)).pack(side="left", padx=(0, 8))
        self.q = tk.StringVar()
        self.q.trace_add("write", lambda *_: self.render())
        tk.Entry(bar, textvariable=self.q, width=18, relief="flat", background=theme.V2["card"],
                 foreground=theme.V2["text"], insertbackground=theme.V2["text"]).pack(side="right")
        self.body = tk.Frame(w, background=theme.V2["bg"])
        self.body.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.sessions = history.scan(folder)
        self.render()

    def set_mode(self, mode):
        self.mode = mode
        self.render()

    def render(self):
        import tkinter as tk

        v2 = theme.V2
        for child in self.body.winfo_children():
            child.destroy()
        shown = history.select(self.sessions, self.mode, self.q.get())
        if not shown:
            tk.Label(self.body, text=self.t("gui_hist_empty"), background=v2["bg"], foreground=v2["muted"],
                     font=theme.font("body")).pack(pady=40)
            return
        for s in shown[:50]:
            card = tk.Canvas(self.body, height=CARD_H, highlightthickness=0, bd=0, background=v2["bg"], cursor="hand2")
            card.pack(fill="x", pady=4)
            card.bind("<Configure>", lambda e, c=card, s=s: self._draw(c, s, False))
            card.bind("<Enter>", lambda e, c=card, s=s: self._draw(c, s, True))
            card.bind("<Leave>", lambda e, c=card, s=s: self._draw(c, s, False))
            card.bind("<Button-1>", lambda e, s=s: self.select(s))

    def select(self, s):
        """Highlight the clicked row and open its saved transcript."""
        self.selected = s.path
        self.render()
        self.opener(s.path)

    def _draw(self, c, s, hover):
        v2 = theme.V2
        w = max(c.winfo_width(), 200)
        c.delete("all")
        fill, line = card_colors(s.path == self.selected, hover)
        c.create_polygon(theme.round_rect_points(1, 1, w - 1, CARD_H - 1, theme.V2_RADIUS), smooth=True,
                         fill=fill, outline=line)
        c.create_oval(14, 14, 42, 42, fill=icon_color(s), outline="")
        c.create_text(56, 18, text=s.title, anchor="w", fill=v2["text"], font=theme.font("body", bold=True))
        c.create_text(56, 38, text=history.subtitle(s), anchor="w", fill=v2["muted"], font=theme.font("caption"))
        c.create_text(w - 14, 28, text=s.when.strftime("%m-%d %H:%M"), anchor="e", fill=v2["muted"],
                      font=theme.font("caption"))
