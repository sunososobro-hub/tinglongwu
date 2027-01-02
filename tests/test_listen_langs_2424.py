"""#2424: first-run question "which languages do you want to understand?" and the language -> recognizer table."""
from __future__ import annotations

import ast
import json
import socket
import sys
from pathlib import Path

import pytest

from tinglongwu import langs, listen_langs, models, settings
from tinglongwu.i18n import LANGS, MESSAGES
from tinglongwu.i18n_gui_listen import MESSAGES as TEXT
from tinglongwu_setup import cli, downloader, packs


def _ask(gui_json, mdir) -> bool:
    return listen_langs.should_ask(settings.load_settings(gui_json)["listen_asked"], mdir)


def _clean_env(monkeypatch):
    for k in ("TLWU_PACKS", "TLWU_YES", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TLWU_UI_LANG", "en")


# -- table ------------------------------------------------------------------------------------------------------------
def test_table_russian_has_a_dedicated_model_the_rest_use_the_general_one():
    assert listen_langs.recognizers_for("ru") == ("gigaam", "whisper")
    for c in langs.SOURCE_LANGS:
        if c != "ru":
            assert listen_langs.recognizers_for(c) == ("whisper", "whisper"), c


def test_table_module_is_stdlib_only_so_setup_can_load_it_by_path():
    for n in ast.walk(ast.parse(Path(listen_langs.__file__).read_text("utf-8"))):
        if isinstance(n, ast.ImportFrom):
            assert n.level == 0 and n.module.split(".")[0] in sys.stdlib_module_names
        elif isinstance(n, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in n.names)
    assert listen_langs.SAVED_FILE == packs.SAVED_FILE


# -- who is asked -----------------------------------------------------------------------------------------------------
def test_fresh_user_is_asked_until_answered(tmp_path):
    g, m = tmp_path / "gui.json", tmp_path / "models"
    assert _ask(g, m)
    settings.save_settings(settings.load_settings(g), g)  # app closed before the question was answered
    assert _ask(g, m)
    assert listen_langs.save(m, ["ru", "de"])
    assert not _ask(g, m) and listen_langs.saved(m) == ["ru", "de"]


def test_existing_user_is_not_asked_after_an_update(tmp_path):
    g = tmp_path / "gui.json"
    g.write_text(json.dumps({"tour_seen": True}), "utf-8")
    assert not _ask(g, tmp_path / "models")


def test_install_answer_is_reused(tmp_path):
    packs.save_langs(tmp_path, "ja,ru")
    assert not _ask(tmp_path / "gui.json", tmp_path)
    assert listen_langs.saved(tmp_path) == ["ja", "ru"]


def test_skip_is_remembered_and_writes_no_answer(tmp_path):
    g, m = tmp_path / "gui.json", tmp_path / "models"
    s = settings.load_settings(g)
    before = dict(s)
    s["listen_asked"] = True
    settings.save_settings(s, g)
    after = settings.load_settings(g)
    assert not _ask(g, m) and not m.exists()
    assert {k: v for k, v in after.items() if k != "listen_asked"} == {
        k: v for k, v in before.items() if k != "listen_asked"}


# -- the answer never leads to a download without consent -------------------------------------------------------------
def test_change_later_keeps_the_installed_packs(tmp_path):
    packs.save_langs(tmp_path, "zh,en")
    assert listen_langs.save(tmp_path, ["ru"]) and listen_langs.save(tmp_path, ["ko", "ja"])
    assert listen_langs.saved(tmp_path) == ["ko", "ja"]
    assert packs.saved_langs(tmp_path) == "zh,en"  # an update run installs what it did before


def test_app_answer_alone_does_not_skip_the_setup_question(monkeypatch, tmp_path):
    _clean_env(monkeypatch)
    listen_langs.save(tmp_path, ["ru"])
    asked, got = [], []
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "ko")
    monkeypatch.setattr(downloader, "main", lambda argv: got.append(argv) or 0)
    assert cli.main(["--ask-lang", "--models-dir", str(tmp_path)]) == 0
    assert len(asked) == 1 and got[0][got[0].index("--packs") + 1] == "ko"
    assert listen_langs.saved(tmp_path) == ["ko"]  # the newer answer wins


def test_unattended_setup_keeps_the_app_answer(monkeypatch, tmp_path):
    _clean_env(monkeypatch)
    listen_langs.save(tmp_path, ["ru"])
    monkeypatch.setenv("TLWU_PACKS", "zh,en")
    monkeypatch.setattr(downloader, "main", lambda argv: 0)
    assert cli.main(["--ask-lang", "--models-dir", str(tmp_path)]) == 0
    assert packs.saved_langs(tmp_path) == "zh,en" and listen_langs.saved(tmp_path) == ["ru"]


def test_no_network_is_touched(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network used")

    for n in ("socket", "create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, n, boom)
    assert listen_langs.save(tmp_path, ["ru"]) and listen_langs.saved(tmp_path) == ["ru"]


# -- robustness -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["{not json", "[]", '{"listen": "ru"}', '{"listen": [], "langs": null}'])
def test_broken_file_reads_as_no_answer_and_can_be_replaced(tmp_path, text):
    (tmp_path / listen_langs.SAVED_FILE).write_text(text, "utf-8")
    assert listen_langs.saved(tmp_path) == []
    assert listen_langs.save(tmp_path, ["en"]) and listen_langs.saved(tmp_path) == ["en"]


def test_unwritable_folder_is_reported(tmp_path):
    (tmp_path / "file").write_text("x", "utf-8")
    assert listen_langs.save(tmp_path / "file", ["en"]) is False


def test_answer_file_alone_does_not_count_as_installed_models(tmp_path):
    listen_langs.save(tmp_path, ["en"])
    assert not models._populated(tmp_path)
    (tmp_path / "some-model").mkdir()
    assert models._populated(tmp_path)


def test_every_ui_language_has_the_text():
    assert set(TEXT) == set(LANGS)
    for lang in LANGS:
        assert set(TEXT[lang]) == set(TEXT["en"]) and all(TEXT[lang].values())
        assert MESSAGES[lang]["gui_listen_title"] == TEXT[lang]["gui_listen_title"]


# -- the real dialog (needs a display; runs under xvfb in CI) ---------------------------------------------------------
@pytest.fixture
def make_app(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("no display")
    from tinglongwu import i18n
    from tinglongwu.gui import app, core

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("TLWU_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(i18n, "_system_tag", lambda: "en-US")
    monkeypatch.setattr(i18n.userdirs, "write_config_value", lambda k, v: None)
    monkeypatch.setattr(i18n, "_override", "en")
    monkeypatch.setattr(core, "_gpu_usable", lambda: False)
    made = []

    def make(**saved):
        p = settings.settings_path()
        assert tmp_path in Path(p).parents
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        Path(p).write_text(json.dumps({"tour_seen": True, **saved}), "utf-8")
        a = app.App()
        a.root.update()
        made.append(a)
        return a

    yield make
    for a in made:
        a.stop_ev.set()
        a.root.destroy()


def _find(win, cls, text):
    todo = [win]
    while todo:
        w = todo.pop()
        if w.winfo_class() == cls and w.cget("text") == text:
            return w
        todo += w.winfo_children()
    raise AssertionError(text)


def test_dialog_save_then_change_from_settings(make_app, tmp_path):
    a = make_app(listen_asked=False)
    a._maybe_ask_listen()
    win = a.listen_win
    ok = _find(win, "TButton", "Save")
    assert ok.instate(["disabled"])  # nothing ticked yet
    _find(win, "TCheckbutton", "Russian").invoke()
    _find(win, "TCheckbutton", "English").invoke()
    ok.invoke()
    assert a.listen_win is None and set(listen_langs.saved(tmp_path / "models")) == {"ru", "en"}
    a._maybe_ask_listen()
    assert a.listen_win is None  # once only
    a.ask_listen_langs()  # Settings menu: the saved answer is ticked
    _find(a.listen_win, "TCheckbutton", "English").invoke()
    _find(a.listen_win, "TButton", "Save").invoke()
    assert listen_langs.saved(tmp_path / "models") == ["ru"]


def test_dialog_skip(make_app, tmp_path):
    a = make_app(listen_asked=False)
    a._maybe_ask_listen()
    _find(a.listen_win, "TButton", "Skip").invoke()
    assert a.listen_win is None and not (tmp_path / "models").exists()
    assert settings.load_settings()["listen_asked"] is True


def test_existing_user_sees_no_dialog(make_app):
    a = make_app()
    a._maybe_ask_listen()
    assert a.listen_win is None
