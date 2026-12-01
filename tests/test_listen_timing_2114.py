"""#2114: listen-side timing line, text-free latency JSONL, latency_summary."""
from __future__ import annotations

import json

from tinglongwu import cli, latency_summary as ls
from tinglongwu.reverse.listen_side import ListenSide

REC = {"vad": 0.6, "asr": 1.1, "merge": 0.0, "mt": 0.2, "total": 1.9, "t_source_shown": 1.7, "src_shown_ms": 3,
       "lang": "ru", "text": "секретный текст", "draft": None}


def test_timing_line_format():
    assert ls.listen_timing_line(REC) == "   [vad 0.60 | asr 1.10 | merge 0.00 | mt 0.20 | total 1.90 s]"


def test_timing_env_switch():
    assert ls.listen_timing_enabled({}) is True
    assert ls.listen_timing_enabled({"TLWU_LISTEN_TIMING": "0"}) is False


def test_public_record_has_no_text():
    out = ls.public_record(REC, split="auto")
    assert not set(out) & set(ls.TEXT_KEYS)
    assert out["side"] == "listen" and out["split"] == "auto" and out["total"] == 1.9
    assert all(not isinstance(v, str) or k in ("lang", "side", "split") for k, v in out.items())


def test_recorder_prints_line_and_writes_numbers_only(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("TLWU_ASR_SPLIT", "listen_cpu")
    monkeypatch.delenv("TLWU_LISTEN_TIMING", raising=False)
    path = tmp_path / "x-latency.jsonl"
    on_record, fh = cli.latency_recorder(str(path), None, listen_side=True)
    on_record(dict(REC))
    fh.close()
    assert capsys.readouterr().out == "   [vad 0.60 | asr 1.10 | merge 0.00 | mt 0.20 | total 1.90 s]\n"
    row = json.loads(path.read_text(encoding="utf-8"))
    assert "text" not in row and "секретный" not in path.read_text(encoding="utf-8")
    assert row["split"] == "listen_cpu" and row["side"] == "listen"


def test_recorder_timing_off(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("TLWU_LISTEN_TIMING", "0")
    assert cli.latency_recorder(None, None, listen_side=True) == (None, None)
    assert capsys.readouterr().out == ""


def test_recorder_default_unchanged_for_plain_listen():
    assert cli.latency_recorder(None, None) == (None, None)


def test_listen_side_marks_args():
    class A:
        save = None
        topics = None
    ls_ = ListenSide(["x"], parse=lambda argv: A())
    assert ls_.args.listen_side is True


def test_summary_files_and_stdin(tmp_path, capsys, monkeypatch):
    rows = [{"side": "listen", "split": "auto", "total": t} for t in (1.0, 2.0, 3.0, 4.0)]
    rows += [{"side": "speak", "split": "auto", "total": 1.5}, {"tts_first_audio": 0.1, "total": 2.5}]
    f = tmp_path / "a-latency.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    assert ls.main([str(f)]) == 0
    out = capsys.readouterr().out.strip()
    assert out == ("a-latency.jsonl: split auto | speak ▶ 2 lines, p50 1.50 s, p95 2.50 s"
                   " | listen ◀ 4 lines, p50 2.00 s, p95 4.00 s")
    text = ("◀ Them hi\n   [vad 0.60 | asr 1.10 | merge 0.00 | mt 0.20 | total 1.90 s]\n"
            "▶ Me\n   [vad 0.50 | stt 1.00 | mt 0.20 | tts_first 0.80 | total 2.50 s]\n")
    s = ls.summarize_text(text)
    assert s["listen"] == [1.9] and s["speak"] == [2.5]


def test_summary_missing_file(tmp_path, capsys):
    assert ls.main([str(tmp_path / "none.jsonl")]) == 1
