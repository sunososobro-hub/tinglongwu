"""#2214: the flat File / Settings / Help menubuttons open their menu on click, Enter and Space.

Tk wants a menubutton's `-menu` to be a child of the button; on Windows a menu that is not (a cascade of the hidden
menubar menu) never posts, so the click only showed the hover fill. Runs under xvfb on Linux CI."""
import pytest


@pytest.fixture
def app_(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("no display")
    from tinglongwu import i18n
    from tinglongwu.gui import app

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(i18n, "_system_tag", lambda: "en-US")
    monkeypatch.setattr(i18n.userdirs, "write_config_value", lambda k, v: None)
    monkeypatch.setattr(i18n, "_override", "en")
    monkeypatch.setattr(app.App, "_work", lambda self, s, stop: stop.wait(10))
    (tmp_path / "tinglongwu").mkdir()
    (tmp_path / "tinglongwu" / "gui.json").write_text('{"tour_seen": true}', "utf-8")
    a = app.App()
    a.root.update()
    yield a
    a.stop_ev.set()
    a.root.destroy()


def _buttons(row):
    import tkinter as tk
    return [w for w in row.winfo_children() if isinstance(w, tk.Menubutton)]


def _cascades(mb):
    return [mb.nametowidget(mb.entrycget(i, "menu")) for i in range(mb.index("end") + 1)]


def test_no_menubutton_points_at_a_foreign_menu(app_):
    """The Windows failure: `-menu` set to a menu that is not the button's child (never posts there)."""
    for row in (app_.menubar_row, app_.panel_menubar_row):
        btns = _buttons(row)
        assert len(btns) == 3
        for b in btns:
            name = str(b.cget("menu"))
            assert not name or name.startswith(str(b) + "."), f"{b.cget('text')}: -menu {name} is not a child"


@pytest.mark.parametrize("seq", ["<Button-1>", "<Return>", "<space>"])
def test_each_menubutton_posts_its_menu(app_, seq):
    for row, mb in ((app_.menubar_row, app_.menubar), (app_.panel_menubar_row, app_.panel_menubar)):
        win = row.winfo_toplevel()
        win.deiconify()
        win.update()
        for b, menu in zip(_buttons(row), _cascades(mb)):
            assert not menu.winfo_ismapped()
            if seq == "<Button-1>":
                b.event_generate(seq, x=5, y=5)
            else:  # xvfb has no window manager: real focus_force can segfault (#2235), so run the class binding itself
                script = b.bind_class("Menubutton", seq)
                assert script, f"Menubutton has no {seq} binding"
                b.tk.eval(script.replace("%W", str(b)))
            win.update()
            assert menu.winfo_ismapped(), f"{b.cget('text')}: {seq} did not open its menu"
            menu.unpost()
            win.update()


def test_menu_entries_run(app_):
    """An entry of the posted Help menu still runs its command."""
    ran = []
    hm = _cascades(app_.menubar)[-1]
    last = hm.index("end")
    hm.entryconfigure(last, command=lambda: ran.append(1))
    _buttons(app_.menubar_row)[-1].event_generate("<Button-1>", x=5, y=5)
    app_.root.update()
    hm.invoke(last)
    hm.unpost()
    assert ran == [1]
