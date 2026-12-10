"""#2272: plain recognizer wording in the model dropdown, technical names behind the tech switch."""
import pytest

from tinglongwu.gui import core


@pytest.fixture(autouse=True)
def _reset_tech():
    core.set_tech_labels(setting=False, flag=False)
    yield
    core.set_tech_labels(setting=False, flag=False)


def _mk(tmp_path, *sizes):
    for s in sizes:
        (tmp_path / f"whisper-{s}").mkdir()


def test_plain_labels_when_tech_off(tmp_path):
    labels = core.model_labels(tmp_path, tech=False)
    joined = " | ".join(labels)
    assert "Fast" in joined and "More accurate" in joined and "Best, after meeting" in joined
    assert not any("large-v3" in l or "whisper" in l.lower() for l in labels)


def test_tech_labels_when_tech_on(tmp_path):
    _mk(tmp_path, "small")
    labels = core.model_labels(tmp_path, tech=True)
    assert labels[0] == core._MARK_OK + "small"
    assert "large-v3-turbo" in labels and not any("download" in l for l in labels)


def test_missing_model_has_a_size_note_not_a_long_label(tmp_path):
    _mk(tmp_path, "small")
    plain = core.model_labels(tmp_path, tech=False)
    assert plain[0] == core._MARK_OK + "Balanced"
    assert max(len(l) for l in plain) <= 26  # the dropdown stays narrow (#886)
    note = core.model_download_note("Best, after meeting", tmp_path)
    assert "about" in note and ("GB" in note or "MB" in note)
    assert core.model_download_note(core._MARK_OK + "Balanced", tmp_path) == ""


@pytest.mark.parametrize("tech", [False, True])
def test_round_trip_every_model_both_styles(tmp_path, tech):
    _mk(tmp_path, "base", "large-v3")
    for lab in core.model_labels(tmp_path, ram_gb=8, tech=tech):
        assert core.model_from_label(lab) in core.MODELS


@pytest.mark.parametrize("tech", [False, True])
def test_label_for_model_round_trips_via_switch(tmp_path, tech):
    core.set_tech_labels(setting=tech)
    for m in core.MODELS:
        assert core.model_from_label(core.label_for_model(m, tmp_path)) == m


def test_old_saved_labels_and_plain_ids_still_parse():
    assert core.model_from_label(core._MARK_OK + "small") == "small"
    assert core.model_from_label("large-v3-turbo (not downloaded)") == "large-v3-turbo"
    assert core.model_from_label("medium") == "medium"
    assert core.model_from_label("Fast") == "base"


def test_default_model_mapping_unchanged():
    assert set(core._MODEL_PLAIN) == set(core.MODELS)
