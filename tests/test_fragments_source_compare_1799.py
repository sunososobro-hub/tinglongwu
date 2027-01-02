"""#1799: `tlwu_eval --fragments-diff OFF ON --source-lang ru` compares the ru cases with the built-in term tables
off and on: per-kind chrF / wrong-sense counts and the everyday (non-polysemy) lines the tables made worse."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from tlwu_eval import __main__ as ev  # noqa: E402
from tlwu_eval import fragments  # noqa: E402

CASES = [
    {"id": "polysemy-ru-01", "kind": "polysemy", "pair": "ru->zh", "prev": "p", "src": "ветка",
     "ref": "分支", "bad": ["樹枝"]},
    {"id": "idiom-ru-07", "kind": "idiom", "pair": "ru->zh", "prev": "p", "src": "поллитры", "ref": "半公升"},
    {"id": "complete-ru-04", "kind": "complete", "pair": "ru->zh", "prev": "p", "src": "спасибо", "ref": "謝謝"},
    {"id": "idiom-en-03", "kind": "idiom", "pair": "en->zh", "prev": "p", "src": "portal", "ref": "入口網站"},
]
OFF = {"p": "", "ветка": "樹枝", "поллитры": "半公升", "спасибо": "謝謝", "portal": "傳送門"}
ON = {"p": "", "ветка": "分支", "поллитры": "輪詢", "спасибо": "謝謝", "portal": "入口網站"}


def _rep(table):
    return fragments.run(CASES, lambda text, src, tgt, ctx: table[text], clock=lambda: 0.0)


def test_per_kind_counts_and_worse_everyday_lines():
    out = fragments.format_source_compare(_rep(OFF), _rep(ON), "ru").splitlines()
    assert out[0] == "kind | n | chrF off -> on | wrong / invented off -> on (of n)"
    poly = next(x for x in out if x.startswith("polysemy |"))
    assert poly.endswith("| 1 -> 0") and poly.startswith("polysemy | 1 | ")
    assert any(x.startswith("idiom | 1 | ") for x in out)  # the en idiom is not counted
    changed = [x for x in out if x.startswith(("idiom-", "complete-", "polysemy-"))]
    assert changed == ["idiom-ru-07 | 半公升 | 輪詢 | 100.0 -> 0.0 | yes"]  # unchanged and polysemy lines left out
    assert out[-1] == "non-polysemy ru lines worse with tables on: 1 of 2"


def test_unknown_source_is_an_error():
    with pytest.raises(ValueError):
        fragments.format_source_compare(_rep(OFF), _rep(ON), "ja")


def test_cli(tmp_path, capsys):
    off, on = tmp_path / "off.json", tmp_path / "on.json"
    off.write_text(json.dumps(_rep(OFF)), encoding="utf-8")
    on.write_text(json.dumps(_rep(ON)), encoding="utf-8")
    assert ev.main(["--fragments-diff", str(off), str(on), "--source-lang", "ru"]) == 0
    assert "worse with tables on: 1 of 2" in capsys.readouterr().out
    assert ev.main(["--fragments-diff", str(off), str(on), "--source-lang", "ja"]) == 2
