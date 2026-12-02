"""#1916: tokens per run in the tlwu-usage trailer, the ledger's tokens-by-model table, and the session reader."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ledger  # noqa: E402
import session_tokens  # noqa: E402


def test_pr_tokens_present_and_missing():
    body = "x\ntlwu-usage: model=sonnet tool_calls=9 tokens_in=1200 tokens_out=300 tokens_cache=5000 minutes=7"
    assert ledger.pr_tokens(body) == (1200, 300)
    assert ledger.pr_tokens("tlwu-usage: model=sonnet tool_calls=9 minutes=7") is None
    assert ledger.pr_tokens("tokens_in=1 tokens_out=2\nlast line") is None
    assert ledger.pr_tokens(None) is None


def test_token_rows_average_and_ignore_missing():
    prs = [{"model": "sonnet", "tokens": (100, 10)}, {"model": "sonnet", "tokens": (300, 30)},
           {"model": "sonnet", "tokens": None}, {"model": "opus"}]
    assert ledger.token_rows(prs) == [{"model": "sonnet", "prs": 2, "in_avg": 200, "out_avg": 20}]
    assert "| sonnet | 2 | 200 | 20 |" in ledger.render_tokens(ledger.token_rows(prs))


def test_render_tokens_empty_when_no_fields():
    assert ledger.render_tokens(ledger.token_rows([{"model": "sonnet", "tokens": None}])) == ""
    assert ledger.render_tokens([]) == ""


def _line(mid, i, o, cw, cr):
    return json.dumps({"message": {"id": mid, "usage": {"input_tokens": i, "output_tokens": o,
                                                          "cache_creation_input_tokens": cw,
                                                          "cache_read_input_tokens": cr}}})


def test_sum_usage_counts_repeated_message_once():
    lines = [_line("a", 2, 10, 100, 1000), _line("a", 2, 10, 100, 1000), _line("b", 3, 5, 0, 2000), "not json",
             json.dumps({"type": "user"})]
    tot = session_tokens.sum_usage(lines)
    assert tot == {"in": 2 + 100 + 3, "out": 15, "cache": 3000}
    assert session_tokens.trailer_fields(tot) == "tokens_in=105 tokens_out=15 tokens_cache=3000"


def test_sum_usage_none_without_usage():
    assert session_tokens.sum_usage(["{}", "garbage"]) is None


def test_cli_prints_fields_and_fails_quietly(tmp_path):
    good = tmp_path / "s.jsonl"
    good.write_text(_line("a", 1, 2, 3, 4) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/session_tokens.py"), str(good)], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "tokens_in=4 tokens_out=2 tokens_cache=4"
    bad = tmp_path / "e.jsonl"
    bad.write_text("{}\n")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/session_tokens.py"), str(bad)], capture_output=True, text=True)
    assert r.returncode == 1 and r.stdout == ""


def test_minus_baseline_reports_only_the_current_ticket(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(_line("a", 1, 2, 3, 4) + "\n")
    base = subprocess.run([sys.executable, str(ROOT / "scripts/session_tokens.py"), str(f)], capture_output=True, text=True).stdout.strip()
    f.write_text(f.read_text() + _line("b", 10, 20, 30, 40) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/session_tokens.py"), "--minus", base, str(f)], capture_output=True, text=True)
    assert r.stdout.strip() == "tokens_in=40 tokens_out=20 tokens_cache=40"


def test_find_transcript_prefers_this_session(tmp_path):
    d = tmp_path / ".claude" / "projects" / "p"
    d.mkdir(parents=True)
    mine, other = d / "me.jsonl", d / "other.jsonl"
    mine.write_text("{}\n")
    other.write_text("{}\n")  # written last = newest
    assert session_tokens.find_transcript("me", tmp_path) == mine
    assert session_tokens.find_transcript(None, tmp_path) == other
    assert session_tokens.find_transcript("gone", tmp_path) == other


def test_before_after_line_both_cases():
    from datetime import UTC, datetime, timedelta
    cut = ledger.CAP_MERGED
    prs = [{"merged_at": cut - timedelta(days=2), "calls": 40, "tokens": None},
           {"merged_at": cut - timedelta(days=3), "calls": 60, "tokens": None},
           {"merged_at": cut + timedelta(days=1), "calls": 20, "tokens": (1000, 200)},
           {"merged_at": cut + timedelta(days=8), "calls": 99, "tokens": None}]
    late = cut + timedelta(days=7)
    line = ledger.before_after_line(prs, late)
    assert "before: 50.0 calls/PR (2 PRs), no tokens data" in line
    assert "after: 20.0 calls/PR (1 PRs), 1200 tokens/PR (1 PRs)" in line
    assert ledger.before_after_line(prs, late - timedelta(minutes=1)) == ""  # fewer than 7 days of data
    assert "no calls data" in ledger.before_after_line([], late)


def test_pr_calls():
    assert ledger.pr_calls("x\ntlwu-usage: model=sonnet tool_calls=12 minutes=3") == 12
    assert ledger.pr_calls("tlwu-usage: model=sonnet minutes=3") is None
    assert ledger.pr_calls(None) is None


def test_pr_calls_requires_trailer_prefix():
    assert ledger.pr_calls("x\nExample: tool_calls=12") is None
    assert ledger.pr_calls("tlwu-usage: model=sonnet tool_calls=0 minutes=1") == 0


def test_collect_before_after_uses_full_fixed_window(monkeypatch):
    from datetime import timedelta
    cut = ledger.CAP_MERGED

    def pr(delta_days, calls):
        t = (cut + timedelta(days=delta_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"merged_at": t, "body": f"x\ntlwu-usage: model=sonnet tool_calls={calls} minutes=1"}
    monkeypatch.setattr(ledger, "_gh_list", lambda path: [pr(-7, 10), pr(-1, 30), pr(1, 5), pr(7, 99), pr(-8, 1)])
    now = cut + timedelta(days=30)  # long after: the 14-day rolling window would have dropped the before side
    prs = ledger.collect_before_after(now)
    assert len(prs) == 3
    line = ledger.before_after_line(prs, now)
    assert "before: 20.0 calls/PR (2 PRs)" in line and "after: 5.0 calls/PR (1 PRs)" in line
    assert ledger.collect_before_after(cut + timedelta(days=3)) == []
