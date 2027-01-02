"""#2424: the "which languages do you want to understand?" dialog of the main window (first run + Settings menu).

It only records the answer (tinglongwu/listen_langs.py): no download and no change of recognizer."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import listen_langs
from ..i18n import t
from ..langs import SOURCE_LANGS, label
from ..models import models_dir

CHOICES = tuple(c for c in SOURCE_LANGS if c != "auto")
COLUMNS = 2
ASK_DELAY_MS = 300


class ListenLangsMixin:
    listen_win = None

    def _ask_listen_soon(self):
        self.root.after(ASK_DELAY_MS, self._maybe_ask_listen)

    def _maybe_ask_listen(self):
        if self.listen_win is None and listen_langs.should_ask(self.settings["listen_asked"], models_dir()):
            self.ask_listen_langs()

    def ask_listen_langs(self):
        """Save stores the ticked languages; Skip (or closing) only records that we asked and keeps an older answer."""
        if self.listen_win is not None:  # one dialog at a time
            self.listen_win.lift()
            return
        win = self.listen_win = tk.Toplevel(self.root)
        win.title(t("gui_listen_title"))
        win.transient(self.root)
        ttk.Label(win, text=t("gui_listen_title")).pack(padx=14, pady=(12, 6), anchor="w")
        now = listen_langs.saved(models_dir())
        grid = ttk.Frame(win)
        grid.pack(padx=22, anchor="w")
        ticks = {c: tk.BooleanVar(master=win, value=c in now) for c in CHOICES}
        rows = -(-len(CHOICES) // COLUMNS)
        note = ttk.Label(win, text=t("gui_listen_note"), wraplength=380, justify="left")

        def picked():
            return [c for c in CHOICES if ticks[c].get()]

        def sync():
            ok.state(["!disabled" if picked() else "disabled"])

        def close():
            self.settings["listen_asked"] = True
            self.collect()
            self.listen_win = None
            win.destroy()

        def save():
            if listen_langs.save(models_dir(), picked()):
                close()
            else:
                note.configure(text=t("gui_listen_fail"))

        for i, c in enumerate(CHOICES):
            ttk.Checkbutton(grid, text=label(c), variable=ticks[c], command=sync).grid(
                row=i % rows, column=i // rows, sticky="w", padx=(0, 16))
        note.pack(padx=14, pady=6, anchor="w")
        row = ttk.Frame(win)
        row.pack(pady=(0, 10))
        ok = ttk.Button(row, text=t("gui_listen_ok"), command=save)
        ok.pack(side="left", padx=4)
        ttk.Button(row, text=t("gui_listen_skip"), command=close).pack(side="left", padx=4)
        win.protocol("WM_DELETE_WINDOW", close)
        sync()
