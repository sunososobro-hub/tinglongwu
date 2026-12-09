"""#2212 PR 2: the second row of the live page is rounded pills; a pill is never narrower than its text."""
import pytest

from tinglongwu.gui import theme


def test_pill_size_pads_the_text():
    from tinglongwu.gui.pills import PAD_X, PAD_Y, pill_size
    w, h = pill_size(80, 16)
    assert (w, h) == (80 + 2 * PAD_X, 16 + 2 * PAD_Y)


def _tk():
    tk = pytest.importorskip("tkinter")
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    return tk, r


def test_pill_toggle_shows_check_and_keeps_width():
    tk, root = _tk()
    try:
        from tinglongwu.gui.pills import CHECK, Pill
        v = tk.BooleanVar(root, value=False)
        p = Pill(root, "Save transcript", variable=v)
        p.pack()
        root.update()
        w0 = p.winfo_reqwidth()
        assert p.shown_text() == "Save transcript"
        p._click()  # same path as a mouse click
        root.update()
        assert v.get() is True and p.shown_text() == CHECK + " Save transcript"
        assert p.winfo_reqwidth() == w0  # toggling never moves the pills beside it
    finally:
        root.destroy()


def test_pill_button_runs_command_and_fits_long_text():
    tk, root = _tk()
    try:
        from tinglongwu.gui.pills import Pill
        hits = []
        p = Pill(root, "Копировать всё сообщение целиком", command=lambda: hits.append(1))
        p.pack()
        root.update()
        assert p.winfo_reqwidth() >= p._font.measure("Копировать всё сообщение целиком")
        p._click()
        assert hits == [1]
    finally:
        root.destroy()


def test_live_page_second_row_uses_pills(tmp_path, monkeypatch):
    tk, root = _tk()
    root.destroy()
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
    try:
        for size in ("1280x720", "1919x1080"):
            a.root.geometry(size)
            a.root.update()
            a.root.update()
            for pill in (a.pill_save, a.pill_copy, a.pill_topics):
                assert pill.winfo_ismapped()
                assert pill.winfo_width() >= pill.winfo_reqwidth()  # not clipped
                right = pill.winfo_rootx() + pill.winfo_width() - a.root.winfo_rootx()
                assert right <= a.root.winfo_width()
        a.pill_save._click()  # checked state follows the Save setting
        assert a.v_save.get() == a.pill_save.checked
    finally:
        a.stop_ev.set()
        a.root.destroy()


def test_pill_relabels_on_language_switch(tmp_path, monkeypatch):
    tk, root = _tk()
    try:
        from tinglongwu.gui.pills import Pill
        p = Pill(root, "Copy all")
        p.configure(text="全部複製")  # what App.relabel() does
        assert p.shown_text() == "全部複製"
    finally:
        root.destroy()
