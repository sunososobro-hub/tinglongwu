"""#2328: state tags on the live page: speed tag (warning / muted / error) and a "Live" tag next to the floating-subtitles toggle."""
import pytest

from tinglongwu.gui import pills, theme


def test_speed_token_follows_gpu_and_load():
    assert pills.speed_token(True, 10) == "warning"
    assert pills.speed_token(False, 10) == "text_muted"
    assert pills.speed_token(False, None) == "text_muted"
    assert pills.speed_token(True, 85) == "error" and pills.speed_token(False, 99) == "error"
    assert pills.speed_token(True, 84) == "warning"


@pytest.mark.parametrize("name", ["dark", "light"])
def test_tag_colors_use_the_token_of_the_theme(name):
    for token in ("warning", "success", "error", "text_muted"):
        fill, fg, line = pills.tag_colors(token, name)
        assert fg == line == theme.TOKENS[name][token]
        assert fill == theme.v2_palette(name)["card"]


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
    monkeypatch.setattr(voice_install, "piper_missing", lambda *a, **k: False)
    monkeypatch.setattr(i18n, "_system_tag", lambda: "en-US")
    monkeypatch.setattr(i18n.userdirs, "write_config_value", lambda k, v: None)
    monkeypatch.setattr(i18n, "_override", "en")
    (tmp_path / "tinglongwu").mkdir()
    (tmp_path / "tinglongwu" / "gui.json").write_text('{"tour_seen": true}', "utf-8")
    a = app.App()
    a.root.geometry("640x640")
    for _ in range(5):
        a.root.update()
    yield a
    a.stop_ev.set()
    try:
        a.root.destroy()
    except tk.TclError:
        pass


def _poll(a, monkeypatch, cuda, vulkan, load, gpu_use="auto", gpu_load=None, allowed=True):
    from tinglongwu import vulkan_probe
    from tinglongwu.gui import core, vulkan_offer

    monkeypatch.setattr(vulkan_probe, "vulkan_allowed", lambda *a_, **k: allowed)

    monkeypatch.setattr(core, "_gpu_usable", lambda: cuda)
    monkeypatch.setattr(vulkan_offer, "detect", lambda *a_, **k: vulkan_offer.INSTALLED if vulkan else vulkan_offer.UNAVAILABLE)
    monkeypatch.setattr("tinglongwu.gui.app._system_cpu_percent", lambda _a: load)
    monkeypatch.setattr("tinglongwu.gui.app._nvml_gpu_percent", lambda: gpu_load)
    a.settings["gpu_use"] = gpu_use
    a._gpu_ok, a._vk_polls = None, 0
    a._cpu_poll()
    return a.tag_speed.tag_state


@pytest.mark.parametrize("cuda,vulkan,load,gpu_use,text_key,token", [
    (True, False, 10, "auto", "gui_mode_gpu", "warning"),     # NVIDIA
    (False, True, 10, "auto", "gui_mode_gpu", "warning"),     # AMD / Intel through Vulkan
    (False, False, 10, "auto", "gui_mode_cpu", "text_muted"),  # CPU only
    (False, True, 10, "off", "gui_mode_cpu", "text_muted"),    # GPU use switched off
    (True, False, 90, "auto", "gui_mode_gpu", "error"),       # load >= 85 % still turns it red
    (False, False, 85, "auto", "gui_mode_cpu", "error"),
])
def test_speed_tag_for_cuda_vulkan_and_cpu(gui, monkeypatch, cuda, vulkan, load, gpu_use, text_key, token):
    from tinglongwu.gui import core

    st = _poll(gui, monkeypatch, cuda, vulkan, load, gpu_use)
    assert st["text"] == core.ui_text(text_key) and st["token"] == token
    gui.root.update_idletasks()
    assert gui.tag_speed.winfo_manager() == "pack"


def test_speed_tag_normal_when_speed_check_chose_cpu(gui, monkeypatch):
    """#2356: Vulkan pack installed but the cached speed-check decision is CPU -> "Normal speed"."""
    from tinglongwu.gui import core

    st = _poll(gui, monkeypatch, False, True, 10, allowed=False)
    assert st["text"] == core.ui_text("gui_mode_cpu") and st["token"] == "text_muted"
    st = _poll(gui, monkeypatch, False, True, 10, allowed=True)
    assert st["text"] == core.ui_text("gui_mode_gpu")


def test_speed_tag_red_on_gpu_load_without_cpu_sample(gui, monkeypatch):
    """#2356: Linux has no CPU sample (None); a GPU sample >= 85 still turns the tag red."""
    st = _poll(gui, monkeypatch, True, False, None, gpu_load=99)
    assert st["token"] == "error"
    st = _poll(gui, monkeypatch, True, False, None, gpu_load=50)
    assert st["token"] == "warning"


def test_live_tag_follows_v_bar_and_overlay_visibility(gui):
    a = gui
    assert not a.overlay.visible and not a.tag_live.winfo_ismapped()
    a._bar_toggled()  # the button: bar on, tag on
    a.root.update()
    assert a.overlay.visible and a.v_bar.get() and a.tag_live.winfo_ismapped()
    a.overlay.hide()  # closed from the bar's own window or the menu: the tag goes, whatever v_bar says
    a.root.update()
    assert not a.tag_live.winfo_ismapped()
    a.overlay.show()
    a.root.update()
    assert a.tag_live.winfo_ismapped()
    a._bar_toggled()  # the button again: bar off, tag off
    a.root.update()
    assert not a.overlay.visible and not a.v_bar.get() and not a.tag_live.winfo_ismapped()


@pytest.mark.parametrize("ui,word", [("English", "Live"), ("Русский", "В эфире"), ("繁體中文", "直播中"), ("日本語", "ライブ")])
def test_live_tag_text_follows_ui_language(gui, ui, word):
    a = gui
    a.overlay.show()
    a.v_ui_lang.set(ui)
    a.switch_lang()
    a.root.update()
    assert a.tag_live.tag_state["text"] == word


@pytest.mark.parametrize("width", [560, 900])
@pytest.mark.parametrize("ui", ["English", "Русский", "繁體中文", "日本語"])
def test_tags_fit_the_rows_at_560_and_900(gui, monkeypatch, width, ui):
    a = gui
    a.v_ui_lang.set(ui)
    a.switch_lang()
    a.overlay.show()
    _poll(a, monkeypatch, True, False, 100)
    a.lbl_cpu.configure(text=a.tag_speed.tag_state["text"] + "  CPU 100%  GPU 100%")
    a.root.geometry(f"{width}x700")
    for _ in range(5):
        a.root.update()
    assert a.tag_live.winfo_ismapped()
    assert a.tag_live.winfo_x() + a.tag_live.winfo_width() <= a.toggle_row.winfo_width(), (ui, width)
    assert a.tag_speed.winfo_ismapped()
    assert a.tag_speed.winfo_x() + a.tag_speed.winfo_width() <= a.root.winfo_width(), (ui, width)
    for tag in (a.tag_live, a.tag_speed):  # #2356: each tag is as wide as it asked for, and fits the bar
        a.root.update_idletasks()
        assert tag.winfo_width() >= tag.winfo_reqwidth(), (ui, width)
        assert tag.winfo_width() <= a.root.winfo_width(), (ui, width)
