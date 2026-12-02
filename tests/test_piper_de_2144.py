"""#2144: `tlwu-setup --piper-de` fetches the German Piper voice (thorsten) like --piper-ru, pinned, no network here."""
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from tinglongwu_setup import cli
from tinglongwu_setup import downloader as dl

ROOT = Path(__file__).resolve().parent.parent
NAME = "piper-de_DE-thorsten-medium"
FILES = ["de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx",
         "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx.json"]


@pytest.fixture
def fake_hf(monkeypatch):
    """Fake downloader: hf_get writes fake bytes for each requested file; resolve_hf returns a fixed revision."""
    calls = []

    def hf_get(repo, rev, files, dest, pf):
        calls.append((repo, rev, list(files), dest))
        for f in files:
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            (dest / f).write_bytes(f.encode())

    monkeypatch.setattr(dl, "hf_get", hf_get)
    monkeypatch.setattr(dl, "resolve_hf", lambda man, key, repo: (repo, "a" * 40, None))
    return calls


def test_dir_name_and_files():
    assert dl.piper_de_dir("thorsten") == NAME
    assert dl.PIPER_DE["thorsten"] == FILES


def test_flag_downloads_both_files_into_the_voice_dir_and_pins_them(tmp_path, fake_hf):
    assert dl.main(["--piper-de", "--models-dir", str(tmp_path)]) == 0
    (repo, rev, files, dest), = fake_hf
    assert (repo, rev, files, dest) == (dl.PIPER_REPO, "a" * 40, FILES, tmp_path / NAME)
    man = json.loads((tmp_path / "manifest.json").read_text("utf-8"))
    assert man[NAME]["revision"] == "a" * 40
    assert man[NAME]["files"] == {f: dl.sha256(tmp_path / NAME / f) for f in FILES}


def test_tampered_file_is_refused_on_the_next_run(tmp_path, fake_hf):
    dl.main(["--piper-de", "--models-dir", str(tmp_path)])
    (tmp_path / NAME / FILES[1]).write_text("tampered")
    with pytest.raises(SystemExit, match="MISMATCH"):
        dl.main(["--piper-de", "--models-dir", str(tmp_path)])


def test_committed_pin_mismatch_is_refused(tmp_path, fake_hf, monkeypatch):
    monkeypatch.setattr(dl, "resolve_hf", lambda man, key, repo: (repo, "a" * 40, {FILES[0]: "0" * 64}))
    with pytest.raises(SystemExit, match="MISMATCH"):
        dl.main(["--piper-de", "--models-dir", str(tmp_path)])


def test_not_part_of_core_or_other_voice_installs(tmp_path, fake_hf):
    dl.main(["--piper-ru", "--models-dir", str(tmp_path)])
    assert all(c[3].name != NAME for c in fake_hf) and not (tmp_path / NAME).exists()


def test_tlwu_setup_forwards_the_flag(tmp_path, fake_hf, monkeypatch):
    seen = []
    real = dl.main
    monkeypatch.setattr(cli.downloader, "main", lambda argv=None: seen.append(argv) or real(argv))
    cli.main(["--piper-de", "--models-dir", str(tmp_path)])
    assert any("--piper-de" in (a or []) for a in seen)
    assert (tmp_path / NAME / FILES[0]).is_file()


def test_make_model_pins_only_piper_de_pins_only_the_german_voice(tmp_path, monkeypatch):
    f = tmp_path / "manifest.json"
    f.write_text(dl.PINS_FILE.read_text("utf-8"), "utf-8", newline="\n")
    monkeypatch.setattr(dl, "PINS_FILE", f)
    import os

    monkeypatch.setenv("HF_HUB_OFFLINE", os.environ.get("HF_HUB_OFFLINE", "1"))
    asked = []

    class Api:
        def model_info(self, repo, revision=None, files_metadata=False):
            asked.append(repo)
            sib = [types.SimpleNamespace(rfilename=n, lfs=types.SimpleNamespace(sha256=f"{i:064x}"))
                   for i, n in enumerate(FILES + ["de/de_DE/eva_k/x-low/de_DE-eva_k-x-low.onnx"], 1)]
            return types.SimpleNamespace(sha="b" * 40, siblings=sib)

    monkeypatch.setitem(sys.modules, "huggingface_hub", types.SimpleNamespace(HfApi=Api))
    before = json.loads(f.read_text("utf-8"))
    spec = importlib.util.spec_from_file_location("make_model_pins", ROOT / "scripts" / "make_model_pins.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.main(["--only", "piper-de"])
    after = json.loads(f.read_text("utf-8"))
    assert asked == [dl.PIPER_REPO]
    assert after["models"][NAME] == {"repo": dl.PIPER_REPO, "revision": "b" * 40,
                                     "files": {FILES[0]: f"{1:064x}", FILES[1]: f"{2:064x}"}}
    others = lambda m: {k: v for k, v in m.items() if k != NAME}  # noqa: E731
    assert others(after["models"]) == others(before["models"])
    assert after["argos"] == before["argos"]


def test_committed_pin_is_resolvable():
    man = json.loads(dl.PINS_FILE.read_text("utf-8"))
    repo, rev, pinned = dl.resolve_hf(man, NAME, dl.PIPER_REPO)
    assert repo == dl.PIPER_REPO and len(rev) == 40
    assert set(pinned) == set(FILES) and all(len(h) == 64 for h in pinned.values())
