"""#1603: one top toolbar holds the language pair, swap, situation, offline badge, A- / A+ and settings."""
import pytest


@pytest.fixture
def gui(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("no display")
    from tinglongwu import i18n
    from tinglongwu.gui import app, voice_install

    monkeypatch.setenv("APPDATA", str(tmp_path))
    # picking Russian schedules the Russian voice check 200 ms later; on a slow runner it fired during the layout loop
    # and its "Install voice" askyesno failed the teardown (#2340, #2354): these are layout tests, the voice is there
    monkeypatch.setattr(voice_install, "piper_missing", lambda *a, **k: False)
    monkeypatch.setattr(i18n, "_system_tag", lambda: "en-US")
    monkeypatch.setattr(i18n.userdirs, "write_config_value", lambda k, v: None)
    monkeypatch.setattr(i18n, "_override", "en")
    (tmp_path / "tinglongwu").mkdir()
    (tmp_path / "tinglongwu" / "gui.json").write_text('{"tour_seen": true}', "utf-8")
    a = app.App()
    a.root.geometry("640x640")  # English fits one row from here; narrower, the situation wraps (#2183); a clipped widget would be unmapped
    for _ in range(5):  # the re-layout after <Configure> needs more than one pass
        a.root.update()
    yield a
    a.stop_ev.set()
    try:
        a.root.destroy()
    except tk.TclError:
        pass


def test_toolbar_widgets_share_one_parent_row(gui):
    a = gui
    widgets = [a.btn_pair, a.scene_combo, a.badge, a.font_frame, a.btn_settings]
    assert all(w.master is a.toolbar for w in widgets)
    assert all(w.master is a.btn_pair for w in (a.btn_src, a.btn_swap, a.btn_tgt))  # #2326: one framed control
    assert all(w.winfo_ismapped() for w in widgets + [a.btn_src, a.btn_swap, a.btn_tgt])
    mids = [w.winfo_rooty() + w.winfo_height() // 2 for w in widgets]
    assert max(mids) - min(mids) <= 2  # one row: the centres line up (the framed pair is a few px taller)
    assert a.btn_adjust is a.btn_settings
    assert a.toolbar.winfo_reqwidth() <= 560  # same bound as the bottom bar (MAIN_BAR_MAX_W); CI fonts run ~20% wider than 460 px in the widest UI language
    assert not a.home_lang.winfo_ismapped() and not a.home_target.winfo_ismapped()


def test_swap_exchanges_the_two_languages(gui):
    from tinglongwu.langs import from_label

    a = gui
    a.v_lang.set(a.home_lang.cget("values")[[from_label(x) for x in a.home_lang.cget("values")].index("ja")])
    a.v_target.set("en")
    a.root.update()
    before = (a.btn_src.cget("text"), a.btn_tgt.cget("text"))
    assert a.btn_swap.cget("text") and a.btn_swap.accessible_name == "swap languages"
    a.btn_swap.invoke()
    a.root.update()
    assert from_label(a.v_lang.get()) == "en" and a.v_target.get() == "ja"
    assert (a.btn_src.cget("text"), a.btn_tgt.cget("text")) != before


def test_badge_says_offline_and_carries_other_statuses(gui):
    a = gui
    assert "Offline" in a.lbl_offline.cget("text") and not a.lbl_status.winfo_ismapped()
    a._status_text("Loading speech model, please wait")
    a.root.update()
    assert "Loadin" in a.lbl_offline.cget("text") and a.lbl_status.winfo_ismapped()
    a.set_status("gui_ready")
    a.root.update()
    assert "Offline" in a.lbl_offline.cget("text") and not a.lbl_status.winfo_ismapped()


def test_pair_control_shows_names_and_codes_swap_in_the_middle(gui):
    """#2326: "Russian RU" | swap | "Chinese ZH"; auto has no code; a click on a side opens that side's list."""
    a = gui
    a.root.geometry("1366x700")
    for _ in range(6):
        a.root.update()
    a.v_lang.set(a.home_lang.cget("values")[[x.lower().startswith("russian") for x in a.home_lang.cget("values")].index(True)])
    a.v_target.set("zh-tw")
    a.root.update()
    assert a.btn_src.cget("text") == "Russian RU" and a.btn_tgt.cget("text").endswith(" ZH")
    assert a.btn_src.winfo_rootx() < a.btn_swap.winfo_rootx() < a.btn_tgt.winfo_rootx()
    assert a.btn_swap.accessible_name == "swap languages"
    a.v_lang.set(a.home_lang.cget("values")[0])  # auto
    a.root.update()
    assert a.btn_src.cget("text") == "Auto"
    opened = []
    a._pair_menu = lambda side="src": opened.append(side)
    a.btn_tgt.invoke()
    a.btn_src.invoke()
    assert opened == ["tgt", "src"]
    a.root.geometry("560x700")  # narrow: the pair shortens to codes, still two sides and the swap
    for _ in range(12):
        a.root.update()
    assert a.btn_pair.winfo_reqwidth() < 330 and a.btn_swap.winfo_ismapped()


def test_picking_russian_asks_no_voice_question_even_after_the_200ms_check(gui, monkeypatch):
    """#2380: the Russian voice check fires 200 ms after the pick; the fixture stub keeps it silent however slow the
    runner is. The same wait with the stub lifted does ask, so this check is not vacuous."""
    import time

    from tinglongwu.gui import voice_install

    a = gui
    asked = []
    monkeypatch.setattr(a, "_ru_voice_ask", lambda: asked.append(1))
    ru = a.home_lang.cget("values")[[x.lower().startswith("russian") for x in a.home_lang.cget("values")].index(True)]
    a.v_lang.set(ru)
    a.v_target.set("zh-tw")
    a.root.update()
    time.sleep(0.4)  # past the 200 ms `after` of the Russian voice check
    for _ in range(5):
        a.root.update()
    assert asked == []
    monkeypatch.setattr(voice_install, "piper_missing", lambda *a, **k: True)  # lift the stub: now it must ask
    a.v_lang.set(a.home_lang.cget("values")[0])
    a.root.update()
    a.v_lang.set(ru)
    a.root.update()
    time.sleep(0.4)
    for _ in range(5):
        a.root.update()
    assert asked  # at least one question (the pick and the target both schedule the check)


@pytest.mark.parametrize("ui", ["en", "ru", "zh-TW", "ja"])
@pytest.mark.parametrize("width", [560, 900, 1366, 1920])
def test_pair_control_not_clipped_at_common_widths(gui, monkeypatch, ui, width):
    from tinglongwu import i18n

    a = gui
    monkeypatch.setattr(i18n, "_override", ui)
    a.v_lang.set(a.home_lang.cget("values")[1])
    a.v_target.set("zh-tw")
    a.root.geometry(f"{width}x700")
    for _ in range(6):
        a.root.update()
    for w in (a.btn_pair, a.btn_src, a.btn_swap, a.btn_tgt):
        assert w.winfo_ismapped()
        assert w.winfo_reqwidth() <= w.winfo_width() + 1, (ui, width, w)
    assert a.btn_pair.winfo_rootx() + a.btn_pair.winfo_width() <= a.root.winfo_rootx() + a.root.winfo_width()
    assert a.toolbar.winfo_reqwidth() <= max(560, width) and a.toolbar.winfo_reqwidth() <= 560 or width > 560


def test_font_buttons_share_one_frame_and_badge_dot_follows_status(gui):
    """#2327: A- / A+ in one frame; the badge dot is `success` when ready, `text_muted` for any other status."""
    a = gui
    assert a.btn_font_down.master is a.font_frame and a.btn_font_up.master is a.font_frame
    assert str(a.badge_dot.cget("foreground")) == a.pal["ok"]
    a._status_text("Loading speech model, please wait")
    a.root.update()
    assert str(a.badge_dot.cget("foreground")) == a.pal["muted"] and "Loadin" in a.lbl_offline.cget("text")
    a.set_status("gui_ready")
    a.root.update()
    assert str(a.badge_dot.cget("foreground")) == a.pal["ok"]


def test_version_stands_after_the_name_in_muted_text(gui):
    from tinglongwu import __version__

    a = gui
    labels = [w for w in a.menubar_row.winfo_children() if w.winfo_class() == "TLabel"]
    assert [w.cget("text") for w in labels][0] == "tinglongwu"
    ver = labels[1]
    assert __version__ in ver.cget("text") and str(ver.cget("foreground")) == a.pal["muted"]


@pytest.mark.parametrize("ui", ["en", "ru", "zh-TW", "ja"])
@pytest.mark.parametrize("width", [560, 900, 1366, 1920])
def test_right_side_not_clipped_at_common_widths(gui, monkeypatch, ui, width):
    from tinglongwu import i18n

    a = gui
    monkeypatch.setattr(i18n, "_override", ui)
    a.root.geometry(f"{width}x700")
    for _ in range(6):
        a.root.update()
    for w in (a.font_frame, a.btn_font_down, a.btn_font_up, a.badge, a.badge_dot, a.btn_settings):
        assert w.winfo_ismapped() and w.winfo_reqwidth() <= w.winfo_width() + 1, (ui, width, w)
    assert a.badge.winfo_rootx() + a.badge.winfo_width() <= a.btn_font_down.winfo_rootx() + 2  # the badge ends before A-
    if width <= 560:
        assert a.toolbar.winfo_reqwidth() <= 560


def test_badge_outline_is_rounded_and_follows_the_theme(gui):
    """#2327: the badge is drawn as a smoothed rounded outline in `muted`, and is redrawn with the theme."""
    a = gui
    items = a.badge_bg.find_all()
    assert len(items) == 1 and a.badge_bg.type(items[0]) == "polygon"
    assert str(a.badge_bg.itemcget(items[0], "smooth")) in ("1", "true", "bezier")
    assert str(a.badge_bg.itemcget(items[0], "outline")) == a.pal["muted"]
