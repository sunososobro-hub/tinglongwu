"""#2270: one-line hint when the models folder in use is empty but another one is populated."""
from tinglongwu import models


def _fill(d):
    d.mkdir(parents=True)
    (d / "whisper-small").mkdir()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(models, "APP_ROOT", tmp_path / "apps" / "cur")
    (tmp_path / "apps" / "cur").mkdir(parents=True)
    monkeypatch.delenv("TLWU_MODELS", raising=False)
    monkeypatch.delenv("TLWU_BUNDLED", raising=False)


def test_populated_in_use_gives_none(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    _fill(tmp_path / "apps" / "cur" / "models")
    _fill(tmp_path / "home" / ".local" / "share" / "tinglongwu" / "models")
    assert models.models_dir_hint() is None


def test_empty_in_use_names_candidate(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    (tmp_path / "apps" / "cur" / "models").mkdir()
    other = tmp_path / "home" / ".local" / "share" / "tinglongwu" / "models"
    _fill(other)
    h = models.models_dir_hint()
    assert h and "\n" not in h and str(tmp_path / "apps" / "cur" / "models") in h and f"TLWU_MODELS={other}" in h


def test_sibling_copy_found(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    sib = tmp_path / "apps" / "old" / "models"
    _fill(sib)
    assert f"TLWU_MODELS={sib}" in models.models_dir_hint()


def test_nothing_populated_gives_none(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert models.models_dir_hint() is None
