"""#2363: the "better Russian" switch (no download, no sherpa-onnx)."""
import pytest

from tinglongwu import asr_gigaam, i18n
from tinglongwu.gui import core, ru_asr


def install(mdir):
    d = mdir / asr_gigaam.MODEL_DIR
    d.mkdir()
    for n in asr_gigaam.FILES:
        (d / n).write_bytes(b"x")


def test_default_follows_the_table_and_only_for_russian():
    s = dict(core.DEFAULTS, lang="ru")
    argv = core.settings_to_argv(s)
    assert argv[argv.index("--asr-engine") + 1] == "auto"
    s["ru_asr"] = True
    argv = core.settings_to_argv(s)
    assert argv[argv.index("--asr-engine") + 1] == "gigaam"
    from tinglongwu.cli import parse_args
    assert parse_args(argv).asr_engine == "gigaam"
    for lang in ("auto", "en", "ja"):
        assert "--asr-engine" not in core.settings_to_argv(dict(s, lang=lang)) and not ru_asr.shown(lang)
    assert core.restart_needed({"ru_asr": False}, {"ru_asr": True}) == ["ru_asr"]


def test_asks_with_the_size_then_downloads(tmp_path):
    asked, started = [], []
    kw = dict(no_runtime=lambda m: True)
    assert ru_asr.on_toggle(True, tmp_path, lambda q: asked.append(q) or False, lambda: started.append(1), **kw) == "off"
    assert "189 MB" in asked[0] or "189 МБ" in asked[0]
    assert not started
    assert ru_asr.on_toggle(True, tmp_path, lambda q: True, lambda: started.append(1), **kw) == "downloading" and started
    install(tmp_path)
    assert ru_asr.on_toggle(True, tmp_path, lambda q: 1 / 0, lambda: 1 / 0, no_runtime=lambda m: False) == "on"
    assert ru_asr.on_toggle(False, tmp_path, lambda q: 1 / 0, lambda: 1 / 0) == "off"


def test_download_child_is_the_setup_flag(tmp_path):
    seen = []
    ru_asr.run_download(None, tmp_path, runner=lambda pack, put, cmd: seen.append((pack, cmd)))
    pack, cmd = seen[0]
    assert pack == "gigaam" and "--gigaam-ru" in cmd and "--whisper" not in cmd and str(tmp_path) in cmd


def test_size_matches_setup():
    from tinglongwu_setup import gigaam

    assert round(gigaam.ARCHIVE_BYTES / 1_000_000) == ru_asr.MODEL_MB


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_plain_wording_has_no_jargon_and_the_tech_view_names_it(lang):
    plain, tech = core.label_texts("ui.gui_ru_asr", lang)
    texts = [v for k, v in i18n.MESSAGES[lang].items() if k.startswith("gui_ru_asr")]
    assert len(texts) == 4 and plain in texts and "GigaAM" in tech
    assert not any(w in x for x in texts for w in ("GigaAM", "sherpa", "CPU"))


@pytest.fixture
def app(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    monkeypatch.setenv("TLWU_MODELS", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))  # settings_path(): never the real gui.json
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from tinglongwu.gui import app as ga
    try:
        a = ga.App()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    monkeypatch.setattr(ga, "save_settings", lambda s, *a: None)
    yield a, ga
    a.root.destroy()


def test_window_shows_it_for_russian_and_finishes_a_download(app, tmp_path, monkeypatch):
    a, ga = app
    a.v_lang.set(ga.lang_label("en"))
    assert not a.chk_ru_asr.winfo_manager()
    a.v_lang.set(ga.lang_label("ru"))
    assert a.chk_ru_asr.winfo_manager() == "grid" and not a.v_ru_asr.get()
    install(tmp_path)
    monkeypatch.setattr(ru_asr, "runtime_missing", lambda m: False)
    a.v_ru_asr.set(True)
    a._pack_done("gigaam", 0)
    assert a.settings["ru_asr"] is True and a.v_ru_asr.get()
    warned = []
    monkeypatch.setattr(ga.messagebox, "showwarning", lambda *x, **k: warned.append(x))
    a._pack_done("gigaam", 1)
    assert a.settings["ru_asr"] is None and not a.v_ru_asr.get() and warned
