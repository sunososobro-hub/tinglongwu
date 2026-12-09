"""#2212: meeting mode (--listen) writes the `{"done": true}` end marker on a normal end, not after Ctrl+C."""
import json


from tinglongwu.reverse import proto
from tinglongwu.gui import history
from tinglongwu.sink import Result


def _side(tmp_path):
    p = tmp_path / "meet.jsonl"
    side = proto.ListenSide(["--lang", "ru", "--save", str(p)], run=lambda a, stop, **k: None)
    side.saver.record(Result("ru", "привет", None, "你好", "zh"))
    return side, p


def test_normal_end_marks_transcript_done(tmp_path):
    side, p = _side(tmp_path)
    side.start()
    side.complete = True
    side.close()
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert rows[-1].get("done") is True
    assert history.summarize(p).done is True


def test_interrupted_session_gets_no_marker(tmp_path):
    side, p = _side(tmp_path)
    side.start()
    side.close()  # complete stays False: Ctrl+C / error path
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert not any(r.get("done") for r in rows)
    assert history.summarize(p).done is False
