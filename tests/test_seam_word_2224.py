"""#2224: one word repeated exactly at a fragment seam is shown once; repeats inside a fragment are kept."""
from tinglongwu.merge import SentenceMerger, dedupe_overlap


def test_single_seam_word_dropped():
    assert dedupe_overlap("сервер".split(), "Сервер, перезапустили", single_min=3) == "перезапустили"
    assert dedupe_overlap("на этом сервер".split(), "сервер перезапустили", single_min=3) == "перезапустили"


def test_short_word_and_inner_repeat_kept():
    assert dedupe_overlap("мы на".split(), "на мосту", single_min=3) == "на мосту"
    assert dedupe_overlap("это".split(), "очень очень важно", single_min=3) == "очень очень важно"
    assert dedupe_overlap("very".split(), "very good") == "very good"  # off by default


def test_merger_joins_seam_once():
    m = SentenceMerger(max_wait=6)
    out = m.add("Мы видим что сервер", "ru", 0) + m.add("сервер перезапустили.", "ru", 1) + m.due(10)
    assert [u.text for u in out] == ["Мы видим что сервер перезапустили."]
