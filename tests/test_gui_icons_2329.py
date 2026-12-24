"""#2329: icons on Copy all, Topics, Freeze and Start / Stop; every button keeps its text, the bottom bar still fits."""
import pytest

from tinglongwu.gui import pills


def test_icon_label_keeps_text_and_plain_label_inverts_it():
    for icon in pills.ICON_CHARS:
        shown = pills.icon_label(icon, "Start")
        assert shown.endswith(" Start") and shown != "Start"
        assert pills.plain_label(shown) == "Start"
    assert pills.plain_label("Start") == "Start"  # no icon, nothing stripped


def test_icon_pill_is_wider_than_a_plain_pill():
    grow = pills.icon_px(16) + pills.ICON_GAP - 2 * (pills.PAD_X - pills.ICON_PAD_X)
    assert 0 < grow <= 10  # the icon takes room from the padding, the pill barely grows
    assert pills.pill_size(50, 16, icon=True)[0] == pills.pill_size(50, 16)[0] + grow


def test_unknown_icon_is_refused():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        with pytest.raises(ValueError):
            pills.draw_icon(tk.Canvas(root), "nope", 0, 0, 12, "#000000")
    finally:
        root.destroy()


@pytest.fixture
def app_2329(tmp_path, monkeypatch):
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
    (tmp_path / "tinglongwu").mkdir()
    (tmp_path / "tinglongwu" / "gui.json").write_text('{"tour_seen": true}', "utf-8")
    a = app.App()
    a.root.update()
    yield a
    a.root.destroy()


def test_pills_draw_their_icon_and_text(app_2329):
    a = app_2329
    for pill, text in ((a.pill_copy, "gui_copy_all"), (a.pill_topics, "gui_topics_menu")):
        from tinglongwu.i18n import t

        assert pill.find_withtag("icon"), text  # lines / rectangles of the icon
        assert [pill.itemcget(i, "text") for i in pill.find_all() if pill.type(i) == "text"] == [t(text)]


def test_start_stop_freeze_switch_icon_with_state(app_2329):
    from tinglongwu.gui.core import BOTH_MODE

    a = app_2329
    assert a.btn.cget("text").startswith(pills.ICON_CHARS["start"]) and pills.plain_label(a.btn.cget("text")) == "Start"
    a.listening, a.quick_mode = True, BOTH_MODE
    a._sync_quick()
    assert a.btn.cget("text").startswith(pills.ICON_CHARS["stop"]) or a.both_btn.cget("text").startswith(pills.ICON_CHARS["stop"])
    assert a.btn_pause.cget("text").startswith(pills.ICON_CHARS["freeze"])
    a._pause_label(True)
    assert a.btn_pause.cget("text").startswith(pills.ICON_CHARS["resume"]) and pills.plain_label(a.btn_pause.cget("text")) == "Resume"


@pytest.mark.parametrize("width", [560, 900])
def test_bottom_bar_fits_with_icons_in_every_language(app_2329, width):
    from tinglongwu.gui.core import SCENES

    a = app_2329
    a.scene_combo.current(SCENES.index("meeting"))
    a.scene_combo.event_generate("<<ComboboxSelected>>")
    a.root.geometry(f"{width}x700")
    for ui in ("English", "Русский", "繁體中文", "日本語"):
        a.v_ui_lang.set(ui)
        a.switch_lang()
        a.root.update()
        bar_w = a.root.winfo_width()
        assert a.btn.winfo_rootx() + a.btn.winfo_width() <= a.root.winfo_rootx() + bar_w, (ui, width)  # Start is not cut
        assert a.btn.winfo_reqwidth() <= a.btn.winfo_width() + 1, (ui, width)  # its label is not clipped
        assert a.pill_topics.winfo_rootx() + a.pill_topics.winfo_width() <= a.root.winfo_rootx() + bar_w, (ui, width)
