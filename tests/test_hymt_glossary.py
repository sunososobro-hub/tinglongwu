"""#174: --glossary `~` wrong-rendering fixes also apply to Hy-MT2's zh output (fake model, no GGUF)."""
import pytest

from tinglongwu import cli, glossary
from tinglongwu.hymt import HyMtTranslator, JaRouter, hymt_path
from tinglongwu.engines import choose_engine

TELECOM = "docs/examples/glossary_telecom_ru.txt"


class FakeLlm:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create_chat_completion(self, messages, **kw):
        self.calls.append(messages[0]["content"])
        return {"choices": [{"message": {"content": self.reply}}]}


@pytest.fixture
def tg():
    return glossary.load(TELECOM)


def models(tmp_path):
    p = hymt_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    return tmp_path


def test_hymt_applies_glossary_fix_on_zh(tmp_path, tg):
    tr = HyMtTranslator(models(tmp_path), "tw", "cpu", loader=lambda p, g: FakeLlm("多普勒淡化。"))
    assert tr.translate("Доплеровское замирание.", "ru", "zh").text == "多普勒淡化。"  # no glossary: unchanged
    tr.glossary = tg
    assert tr.translate("Доплеровское замирание.", "ru", "zh").text == "多普勒衰落。"
    assert tr.translate("Память тускнеет.", "ru", "zh").text == "多普勒淡化。"  # term absent: no fix


def test_hymt_glossary_fix_in_simplified_output(tmp_path, tg):
    tr = HyMtTranslator(models(tmp_path), "cn", "cpu", loader=lambda p, g: FakeLlm("信号是碎片整理的。"))
    tr.glossary = tg
    assert tr.translate("Сигналы дифрагированные.", "ru", "zh").text == "信号是绕射的。"


def test_cli_glossary_reaches_hymt_engine(tmp_path, tg, monkeypatch):
    """The path `tlwu --glossary ... --engine auto` takes on a GPU: make_translator -> JaRouter(all_pairs)."""
    monkeypatch.setattr("tinglongwu.hymt._load_llama", lambda path, gpu: FakeLlm("多普勒淡化。"))
    tr = cli.make_translator("auto", models(tmp_path), "tw", "cuda", say=lambda *a, **k: None,
                             choose=lambda e, d, md: choose_engine(e, d, md, free_mib=lambda: 6000))
    assert isinstance(tr, JaRouter) and tr.hy is not None
    cli.apply_glossary(tr, tg)
    assert tr.hy.glossary is tg and tr.base.glossary is tg
    assert tr.translate("Доплеровское замирание.", "ru", "zh").text == "多普勒衰落。"


def test_router_glossary_reaches_opus_when_hymt_missing(tmp_path, tg):
    class Base:
        glossary = None

    tr = JaRouter(Base(), tmp_path, "tw", "cpu")
    assert tr.hy is None
    tr.glossary = tg
    assert tr.base.glossary is tg and tr.glossary is tg


WIFI = "docs/examples/glossary_wifi_ru.txt"


def _prompt_router(tmp_path, monkeypatch):
    """The `--engine hymt` path: make_translator -> JaRouter(all_pairs) -> HyMtTranslator, fake llama only."""
    fake = FakeLlm("好。")
    monkeypatch.setattr("tinglongwu.hymt._load_llama", lambda path, gpu: fake)
    tr = cli.make_translator("hymt", models(tmp_path), "tw", "cuda", say=lambda *a, **k: None,
                             choose=lambda e, d, md: choose_engine(e, d, md, free_mib=lambda: 6000))
    cli.apply_glossary(tr, glossary.load(WIFI))
    return tr, fake


def test_hymt_prompt_has_glossary_target_for_the_current_line_only(tmp_path, monkeypatch):
    """#535: a matching entry's target is a required translation in the prompt sent to llama.cpp (stem match:
    роутера -> роутер). #2405: a term said only in an earlier line is not listed for this one."""
    tr, fake = _prompt_router(tmp_path, monkeypatch)
    tr.translate("Откройте настройки роутера.", "ru", "zh")
    assert "роутер 翻译成 路由器" in fake.calls[-1]
    tr.translate("Нажмите кнопку.", "ru", "zh")
    assert "路由器" not in fake.calls[-1] and "参考" not in fake.calls[-1]
    tr.translate("Подождите минуту.", "ru", "zh", context="Откройте настройки роутера.")
    assert "翻译成 路由器" not in fake.calls[-1]  # the previous sentence is context (#1750), not a source of terms


def test_hymt_prompt_has_no_glossary_target_when_term_absent(tmp_path, monkeypatch):
    tr, fake = _prompt_router(tmp_path, monkeypatch)
    for line in ("Добрый вечер.", "Сегодня хорошая погода.", "Пойдём гулять."):
        tr.translate(line, "ru", "zh")
        assert "参考" not in fake.calls[-1] and "路由器" not in fake.calls[-1]


def _own(tmp_path, text):
    """A translator with the glossary `text`, fake model."""
    g = tmp_path / "own.txt"
    g.write_text(text, encoding="utf-8")
    fake = FakeLlm("好。")
    tr = HyMtTranslator(models(tmp_path), "tw", "cpu", loader=lambda p, gg: fake)
    tr.glossary = glossary.load(str(g))
    return tr, fake


def test_many_terms_of_earlier_lines_do_not_remove_the_current_lines_term_2405(tmp_path):
    words = ["антенна", "батарея", "вентилятор", "генератор", "датчик", "индикатор", "кабель", "лампа", "магнит",
             "насос"]
    assert len(words) > glossary.MAX_PROMPT_ENTRIES
    tr, fake = _own(tmp_path, "".join(f"{w} = T{i}\n" for i, w in enumerate(words)) + "фильтр = 濾波器\n")
    tr.translate(", ".join(words[:5]) + ".", "ru", "zh")
    tr.translate(", ".join(words[5:]) + ".", "ru", "zh")
    tr.translate("Замените фильтр.", "ru", "zh")
    assert "фильтр 翻译成 濾波器" in fake.calls[-1] and fake.calls[-1].count(" 翻译成 ") == 1


def test_entries_with_the_same_translation_take_one_slot_2405(tmp_path):
    """Nine entries share a translation; they must not use up the 8 slots before the tenth entry."""
    same = "".join(f"сеть{'' if i == 0 else ' ' + str(i)} | сетка{i} = 網路\n" for i in range(9))
    tr, _ = _own(tmp_path, same + "фильтр = 濾波器\n")
    line = "сеть " + " ".join(f"сетка{i}" for i in range(9)) + " фильтр"
    terms = tr._terms(line, "zh")
    assert [t for _, t in terms] == ["網路", "濾波器"]


def test_the_variant_said_is_listed_2405(tmp_path):
    tr, _ = _own(tmp_path, "маршрутизатор | роутер = 路由器\nсеть = 網路\nсетка = 網路\nоткат | откатить = 還原\n")
    assert tr._terms("Новый роутер.", "zh") == [("роутер", "路由器")]  # not the entry's first spelling
    assert tr._terms("Новые роутеры.", "zh") == [("роутер", "路由器")]  # inflected: the spelling it comes from
    assert tr._terms("Вот сетка.", "zh") == [("сетка", "網路")]  # both entries match by prefix: the word said wins
    assert tr._terms("Надо откатить.", "zh") == [("откатить", "還原")]


def test_slots_are_still_capped_and_in_file_order_2405(tmp_path):
    words = ["антенна", "батарея", "вентилятор", "генератор", "датчик", "индикатор", "кабель", "лампа", "магнит"]
    tr, _ = _own(tmp_path, "".join(f"{w} = T{i}\n" for i, w in enumerate(words)))
    terms = tr._terms(" ".join(reversed(words)), "zh")
    assert [t for _, t in terms] == [f"T{i}" for i in range(glossary.MAX_PROMPT_ENTRIES)]


def test_plain_latin_hint_terms_reach_hymt_prompt_1328(tmp_path, tmp_path_factory):
    g = tmp_path / "g.txt"
    g.write_text("PHY\nроутер\n", encoding="utf-8")
    tr = HyMtTranslator(models(tmp_path), "tw", "cpu", loader=lambda p, gg: FakeLlm("x"))
    tr.glossary = glossary.load(str(g))
    assert tr._terms("Этот PHY греется", "zh") == [("PHY", "PHY")]
    assert tr._terms("Новый роутер", "zh") == []
