"""#2107: first-person gender of zh -> ru speak-side lines, without and with --my-gender.

`python -m tlwu_eval.gender --models-dir DIR [--device cpu] [--out report.json]` translates CASES (20 Chinese
first-person past-tense sentences) with Hy-MT2 three times: speaker unset (today's prompt = the baseline), male and
female, and counts the lines whose first-person past-tense verb has the expected gender (verb_gender: a suffix rule on
the first past-tense word after "я"). Exit 1 when `male` is masculine in fewer than PASS_MIN of the 20 lines
(issue acceptance: >= 18 of 20). Greedy sampling (TLWU_HYMT_TEMP=0 in CI) gives the same lines every run."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Chinese first-person past tense, as a Taiwanese speaker says it; every Russian translation needs a gendered verb.
CASES = (
    "我知道了。", "我忘記了。", "我最近學會中文了。", "我瘦了。", "我明白了。",
    "我昨天去了醫院。", "我累了。", "我昨天看了那部電影。", "我終於找到工作了。", "我在台北住了十年。",
    "我以前在銀行工作過。", "我上週買了一台新電腦。", "我昨晚沒睡好。", "我寫完報告了。", "我把鑰匙弄丟了。",
    "我決定明天出發。", "我聽懂了你的問題。", "我已經把郵件寄給你了。", "我小時候學過鋼琴。", "我差點遲到了。",
)
PASS_MIN = 18

# past-tense masculine forms that do not end in -л / -лся
_MASC_IRREGULAR = frozenset(
    "мог смог помог шёл шел пошёл пошел пришёл пришел ушёл ушел нашёл нашел зашёл зашел вышел дошёл дошел "
    "привык отвык лёг лег вырос принёс принес увлёкся увлекся".split())
_MASC = re.compile(r"..л(?:ся)?$")
_FEM = re.compile(r"..л(?:а|ась)$")
_WORD = re.compile(r"[а-яё]+")
WINDOW = 4  # words after "я" searched for the verb ("я уже давно понял")


def verb_gender(ru: str) -> str | None:
    """'m' / 'f' for the first past-tense word after "я" (or among the first words when "я" was dropped), else None."""
    words = _WORD.findall(ru.lower())
    start = words.index("я") + 1 if "я" in words else 0
    for w in words[start:start + WINDOW]:
        if _FEM.search(w):
            return "f"
        if w in _MASC_IRREGULAR or _MASC.search(w):
            return "m"
    return None


def run(translate, cases=CASES) -> dict:
    """translate(zh, gender) -> ru, gender None / "male" / "female". Counts per setting plus every line."""
    rep: dict = {"cases": len(cases), "settings": {}}
    for g, want in ((None, "m"), ("male", "m"), ("female", "f")):
        lines = [{"zh": zh, "ru": (ru := translate(zh, g)), "gender": verb_gender(ru)} for zh in cases]
        rep["settings"][g or "unset"] = {
            "masculine": sum(x["gender"] == "m" for x in lines), "feminine": sum(x["gender"] == "f" for x in lines),
            "unknown": sum(x["gender"] is None for x in lines), "expected": want, "lines": lines}
    rep["pass"] = rep["settings"]["male"]["masculine"] >= PASS_MIN
    return rep


def format_report(rep: dict) -> str:
    n = rep["cases"]
    out = ["| --my-gender | masculine | feminine | unknown |", "|---|---|---|---|"]
    for g, s in rep["settings"].items():
        out.append(f"| {g} | {s['masculine']} of {n} | {s['feminine']} of {n} | {s['unknown']} |")
    out += ["", f"male masculine >= {PASS_MIN} of {n}: {'PASS' if rep['pass'] else 'FAIL'}", "",
            "| zh | unset | male | female |", "|---|---|---|---|"]
    st = rep["settings"]
    for i in range(n):
        cell = [f"{st[g]['lines'][i]['ru']} ({st[g]['lines'][i]['gender'] or '?'})" for g in ("unset", "male", "female")]
        out.append(f"| {st['unset']['lines'][i]['zh']} | " + " | ".join(c.replace("|", "/") for c in cell) + " |")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tlwu_eval.gender", description=__doc__.splitlines()[0])
    ap.add_argument("--models-dir", required=True)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    from tinglongwu.hymt import HyMtTranslator

    hy = HyMtTranslator(Path(a.models_dir), "tw", a.device)

    def translate(zh: str, gender: str | None) -> str:
        hy.speaker_gender = gender
        return hy.translate(zh, "zh", "ru").text

    rep = run(translate)
    print(format_report(rep), flush=True)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
