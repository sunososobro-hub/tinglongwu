"""#2072: `tlwu_eval --fragments-diff OFF ON --case-prefix P` prints each matching case's MT output with the term
tables off and on, so the measured before / after of a glossary change is readable without the JSON artifact."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from tlwu_eval import __main__ as ev  # noqa: E402
from tlwu_eval import fragments  # noqa: E402

CASES = [
    {"id": "polysemy-zh-01", "kind": "polysemy", "pair": "zh->en", "prev": "p", "src": "再重現一次",
     "ref": "reproduce it again", "bad": ["repeat"]},
    {"id": "idiom-ru-01", "kind": "idiom", "pair": "ru->en", "prev": "p", "src": "x", "ref": "x"},
]


def _rep(word):
    return fragments.run(CASES, lambda text, src, tgt, ctx: f"{word} it | again" if src == "zh" else text,
                         clock=lambda: 0.0)


def test_diff_shows_off_and_on_output_per_case_and_condition():
    out = fragments.format_case_diff(_rep("repeat"), _rep("reproduce"), "polysemy-zh")
    lines = out.splitlines()
    assert lines[0] == "case | condition | tables off | tables on | invented off -> on"
    assert lines[2] == "polysemy-zh-01 | baseline | repeat it \\| again | reproduce it \\| again | yes -> no"
    assert lines[3].startswith("polysemy-zh-01 | context | ")
    assert len(lines) == 4  # the ru case is filtered out


def test_unknown_prefix_is_an_error():
    with pytest.raises(ValueError):
        fragments.format_case_diff(_rep("a"), _rep("b"), "nope")


def test_cli(tmp_path, capsys):
    off, on = tmp_path / "off.json", tmp_path / "on.json"
    off.write_text(json.dumps(_rep("repeat")), encoding="utf-8")
    on.write_text(json.dumps(_rep("reproduce")), encoding="utf-8")
    assert ev.main(["--fragments-diff", str(off), str(on), "--case-prefix", "polysemy-zh"]) == 0
    assert "| yes -> no" in capsys.readouterr().out
    assert ev.main(["--fragments-diff", str(off), str(tmp_path / "missing.json")]) == 2
