"""#2292: Ctrl+Enter / Alt+C / Alt+S run Start-Stop / Copy all / Topics once; never while typing in an Entry."""
import pytest

from tinglongwu.gui import core
from tinglongwu.i18n import MESSAGES


def _acts():
    calls = []
    return calls, {n: (lambda n=n: calls.append(n)) for n in ("start", "copy", "topics")}


def test_each_shortcut_runs_its_action_once_and_breaks():
    assert set(core.SHORTCUTS.values()) == {"start", "copy", "topics"}
    for name in core.SHORTCUTS.values():
        calls, acts = _acts()
        assert core.run_shortcut(name, "Text", acts) == "break"
        assert calls == [name]


@pytest.mark.parametrize("cls", ["Entry", "TEntry", "TCombobox"])
def test_shortcuts_do_nothing_while_typing(cls):
    calls, acts = _acts()
    for name in core.SHORTCUTS.values():
        assert core.run_shortcut(name, cls, acts) is None
    assert calls == []


def test_key_hints_in_every_language_without_mac_symbols():
    for lang, m in MESSAGES.items():
        if "gui_key_start" not in m:
            continue
        text = m["gui_key_start"] + m["gui_key_copy"] + m["gui_key_topics"]
        assert "Ctrl" in text and "Alt" in text and not any(c in text for c in "⌘⌥⌃"), lang
        assert m["gui_key_help"].format(start="a", copy="b", topics="c")
    assert all("gui_key_help" in MESSAGES[l] for l in ("en", "ru", "zh-TW", "ja"))


def test_bound_handlers_drive_actions_on_tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    try:
        calls, acts = _acts()
        ent = tk.Entry(root)
        ent.pack()
        for seq, name in core.SHORTCUTS.items():
            root.bind(seq, lambda _e, n=name: core.run_shortcut(n, root.focus_get().winfo_class() if root.focus_get() else "", acts))
        root.update()
        assert core.run_shortcut("copy", "Text", acts) == "break"
        assert core.run_shortcut("copy", ent.winfo_class(), acts) is None
        assert calls == ["copy"]
    finally:
        root.destroy()

