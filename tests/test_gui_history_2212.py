"""#2212 PR 5: history cards come from real saved transcripts only (no Tk)."""
import datetime
import json

from tinglongwu.gui import history


def _save(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _rows(wall="2026-12-09T10:00:00+08:00"):
    return [{"t": 0.0, "wall": wall, "lang": "ja", "src": "こんにちは", "dst": "你好"},
            {"fix": {"rename": "x"}},
            {"t": 125.0, "wall": wall, "lang": "ja", "src": "ありがとう", "dst": "謝謝"}]


def test_summarize_counts_lines_not_fix_rows(tmp_path):
    p = tmp_path / "a.jsonl"
    _save(p, _rows())
    s = history.summarize(p)
    assert (s.title, s.lang, s.minutes, s.lines) == ("こんにちは", "ja", 2, 2)
    assert history.subtitle(s) == "ja · 2 min · 2"


def test_empty_and_broken_files_make_no_card(tmp_path):
    (tmp_path / "empty.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "bad.jsonl").write_text("{not json\n", encoding="utf-8")
    (tmp_path / "fixonly.jsonl").write_text('{"t": 1, "fix": {}}\n', encoding="utf-8")
    assert history.scan(tmp_path) == [] and history.summarize(tmp_path / "missing.jsonl") is None


def test_half_written_last_line_keeps_session(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text(json.dumps(_rows()[0], ensure_ascii=False) + '\n{"t": 3, "sr', encoding="utf-8")
    assert history.summarize(p).lines == 1


def test_long_title_is_cut(tmp_path):
    p = tmp_path / "a.jsonl"
    _save(p, [{"t": 1, "lang": "en", "src": "word " * 30, "dst": ""}])
    assert len(history.summarize(p).title) == history.TITLE_MAX and history.summarize(p).title.endswith("…")


def test_scan_newest_first_and_recording_dirs_ignored(tmp_path):
    _save(tmp_path / "old.jsonl", _rows("2026-12-01T09:00:00+08:00"))
    _save(tmp_path / "new.jsonl", _rows("2026-12-09T09:00:00+08:00"))
    (tmp_path / "rec-1").mkdir()
    _save(tmp_path / "rec-1" / "segments.jsonl", _rows())
    assert [s.path.name for s in history.scan(tmp_path)] == ["new.jsonl", "old.jsonl"]


def test_select_today_and_search(tmp_path):
    _save(tmp_path / "old.jsonl", _rows("2026-12-01T09:00:00+08:00"))
    _save(tmp_path / "new.jsonl", _rows("2026-12-09T09:00:00+08:00"))
    now = datetime.datetime.fromisoformat("2026-12-09T20:00:00+08:00")
    got = history.scan(tmp_path)
    assert [s.path.name for s in history.select(got, "today", now=now)] == ["new.jsonl"]
    assert len(history.select(got, "all", "謝謝", now=now)) == 2
    assert history.select(got, "all", "nothing here", now=now) == []


def test_selected_card_is_highlighted():
    from tinglongwu.gui import history_page, theme

    sel = history_page.card_colors(True, False)
    assert sel == (theme.v2_palette()["card_hi"], theme.v2_palette()["accent"])
    assert history_page.card_colors(False, False) == (theme.v2_palette()["card"], theme.v2_palette()["border"])
    assert history_page.card_colors(False, True)[0] == theme.v2_palette()["card_hi"]


def test_highlights_filter_needs_non_empty_topic_notes(tmp_path):
    _save(tmp_path / "a.jsonl", _rows())
    _save(tmp_path / "b.jsonl", _rows())
    _save(tmp_path / "c.jsonl", _rows())
    (tmp_path / "a.topics.md").write_text("# Topic\n- point\n", encoding="utf-8")
    (tmp_path / "c.topics.md").write_text("", encoding="utf-8")
    got = history.scan(tmp_path)
    assert [s.path.name for s in history.select(got, "highlights")] == ["a.jsonl"]
    assert "highlights" in history.FILTERS and len(history.select(got, "all")) == 3


def test_done_marker_filters_completed_sessions(tmp_path):
    _save(tmp_path / "open.jsonl", _rows())
    _save(tmp_path / "ended.jsonl", _rows() + [{"t": 130.0, "done": True}])
    got = history.scan(tmp_path)
    assert {s.path.name: s.done for s in got} == {"open.jsonl": False, "ended.jsonl": True}
    assert [s.path.name for s in history.select(got, "done")] == ["ended.jsonl"]
    assert next(s for s in got if s.done).lines == 2  # the marker is not a line


def test_saver_finish_writes_one_marker_and_summarize_sees_it(tmp_path):
    from tinglongwu.sink import JsonlSaveSink
    p = tmp_path / "s.jsonl"
    sk = JsonlSaveSink(None, p)
    sk.f.write(json.dumps({"t": 1, "lang": "ja", "src": "a", "dst": "b"}) + "\n")
    sk.finish()
    sk.finish()
    sk.f.close()
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert [r for r in rows if r.get("done")] == [rows[-1]] and len(rows) == 2
    assert history.summarize(p).done is True
