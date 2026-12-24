"""#2360: tlwu-setup --gigaam-ru: pinned download, safe unpacking and the runtime (fake archives, no network)."""
import hashlib
import io
import json
import sys
import tarfile

import pytest

from tinglongwu_setup import downloader as dl, gigaam

DATA = {"encoder.int8.onnx": b"enc", "decoder.onnx": b"dec", "joiner.onnx": b"joi", "tokens.txt": b"tok"}
PINS = {n: (len(b), hashlib.sha256(b).hexdigest()) for n, b in DATA.items()}


def archive(entries) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as t:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def fetcher(blob, calls):
    def fetch(url, dest, sha, label=None):
        calls.append(url)
        dest.write_bytes(blob)
        return dest
    return fetch


GOOD = [(f"m/{n}", b) for n, b in DATA.items()] + [("m/test_wavs/tokens.txt", b"other"), ("m/README.md", b"x")]


def test_installs_only_the_four_files_and_then_downloads_nothing(tmp_path):
    calls, man = [], {}
    gigaam.get(man, tmp_path, fetch=fetcher(archive(GOOD), calls), files=PINS)
    d = tmp_path / gigaam.DIR
    assert {p.name: p.read_bytes() for p in d.iterdir()} == DATA
    assert [p.name for p in tmp_path.iterdir()] == [gigaam.DIR]  # no archive or staging folder left
    gigaam.get(man, tmp_path, fetch=fetcher(b"", calls), files=PINS)
    assert calls == [gigaam.URL]


def test_a_damaged_local_file_is_repaired(tmp_path):
    calls, man = [], {}
    gigaam.get(man, tmp_path, fetch=fetcher(archive(GOOD), calls), files=PINS)
    (tmp_path / gigaam.DIR / "joiner.onnx").write_bytes(b"bad")
    gigaam.get(man, tmp_path, fetch=fetcher(archive(GOOD), calls), files=PINS)
    assert (tmp_path / gigaam.DIR / "joiner.onnx").read_bytes() == b"joi" and len(calls) == 2


def test_a_wrong_file_in_the_archive_is_refused(tmp_path):
    bad = [(n, b"xxx" if n.endswith("decoder.onnx") else b) for n, b in GOOD]
    with pytest.raises(SystemExit, match="decoder.onnx"):
        gigaam.get({}, tmp_path, fetch=fetcher(archive(bad), []), files=PINS)
    assert list(tmp_path.iterdir()) == []


def test_a_wrong_archive_is_refused_before_unpacking(tmp_path):
    def fetch(url, dest, sha, label=None):
        raise ValueError("SHA256 mismatch")
    with pytest.raises(SystemExit, match="mismatch"):
        gigaam.get({}, tmp_path, fetch=fetch, files=PINS)
    assert not (tmp_path / gigaam.DIR).exists()


@pytest.mark.parametrize("name", ["../tokens.txt", "/m/tokens.txt", "m/../../tokens.txt", "C:/tokens.txt", "..\\tokens.txt"])
def test_an_unsafe_path_is_refused(tmp_path, name):
    (tmp_path / "models").mkdir()
    with pytest.raises(SystemExit, match="unsafe path"):
        gigaam.get({}, tmp_path / "models", fetch=fetcher(archive([*GOOD, (name, b"x")]), []), files=PINS)
    assert list((tmp_path / "models").iterdir()) == [] and [p.name for p in tmp_path.iterdir()] == ["models"]


def test_runtime_packaged_app_uses_the_speaker_wheels(tmp_path):
    got = []
    assert gigaam.ensure_runtime(tmp_path, pylib=got.append, bundled=True) and got == [tmp_path]


def test_runtime_source_run_uses_pip_with_hashes_only_when_missing(tmp_path, capsys):
    req, ran = tmp_path / "r.txt", []
    req.write_text("x")
    assert gigaam.ensure_runtime(tmp_path, find=lambda n: object(), run=ran.append, bundled=False, req=req) and not ran
    assert gigaam.ensure_runtime(tmp_path, find=lambda n: None, run=lambda c: ran.append(c) or 0, bundled=False, req=req)
    assert ran[0][:4] == [sys.executable, "-m", "pip", "install"] and "--require-hashes" in ran[0]
    assert not gigaam.ensure_runtime(tmp_path, find=lambda n: None, run=lambda c: 1, bundled=False, req=req)
    assert "sherpa-onnx" in capsys.readouterr().err


def test_flag_records_and_verify_checks_the_pins(tmp_path, monkeypatch):
    monkeypatch.setattr(gigaam, "FILES", PINS)
    monkeypatch.setattr("tinglongwu_setup.resume.fetch", fetcher(archive(GOOD), []))
    monkeypatch.setattr(gigaam, "ensure_runtime", lambda mdir: True)
    assert dl.main(["--gigaam-ru", "--models-dir", str(tmp_path)]) == 0
    assert set(json.loads((tmp_path / "manifest.json").read_text())[gigaam.DIR]["files"]) == set(DATA)
    assert dl.main(["--verify", "--models-dir", str(tmp_path)]) == 0
    (tmp_path / gigaam.DIR / "tokens.txt").write_bytes(b"bad")
    with pytest.raises(SystemExit):
        dl.main(["--verify", "--models-dir", str(tmp_path)])


def test_setup_and_eval_pins_are_the_same():
    from tlwu_eval import gigaam as ev

    assert (gigaam.FILES, gigaam.URL, gigaam.ARCHIVE_SHA256) == (ev.FILES, ev.ARCHIVE_URL, ev.ARCHIVE_SHA256)
