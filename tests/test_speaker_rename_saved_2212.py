"""#2212: renaming a speaker reaches the saved transcript (a "fix" line), and never gets truncated by a later amend."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "flow"))
from tinglongwu.sink import JsonlSaveSink, Result, TextSink, append_fix  # noqa: E402
from tinglongwu.speakers import SpeakerBook  # noqa: E402


def _res(text, speaker="說話者1", replaces=None):
    return Result(src="en", tgt="zh", original=text, pivot=None, target="譯" + text, speaker=speaker, replaces=replaces)


def _lines(p):
    return [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines()]


def test_rename_fix_line_replays_into_book(tmp_path):
    p = tmp_path / "s.jsonl"
    sink = JsonlSaveSink(TextSink(stream=open(tmp_path / "o.txt", "w")), p)
    sink.record(_res("hello"))
    append_fix(p, {"rename": "說話者1", "name": "Amy"}, 3.0)
    rows = _lines(p)
    assert rows[0]["speaker"] == "說話者1" and rows[1]["fix"] == {"rename": "說話者1", "name": "Amy"}
    book = SpeakerBook()
    book.apply(rows[1]["fix"])
    assert book.display(rows[0]["speaker"]) == "Amy"


def test_amend_does_not_drop_an_outside_fix_line(tmp_path):
    p = tmp_path / "s.jsonl"
    sink = JsonlSaveSink(TextSink(stream=open(tmp_path / "o.txt", "w")), p)
    sink.record(_res("hello"))
    append_fix(p, {"rename": "說話者1", "name": "Amy"})
    sink.record(_res("hello world", replaces="hello"))  # would have truncated the fix line before
    rows = _lines(p)
    assert [("fix" in r) for r in rows] == [False, True, False]


def test_amend_still_merges_when_nothing_followed(tmp_path):
    p = tmp_path / "s.jsonl"
    sink = JsonlSaveSink(TextSink(stream=open(tmp_path / "o.txt", "w")), p)
    sink.record(_res("hello"))
    sink.record(_res("hello world", replaces="hello"))
    assert [r["src"] for r in _lines(p)] == ["hello world"]
