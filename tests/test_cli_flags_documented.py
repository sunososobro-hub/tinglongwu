"""A new CLI ``--flag`` must be mentioned in docs/*.md or README.md (#2087).

Flags are collected from the two argparse files by regex (the CLI is never
imported). ``KNOWN_UNDOCUMENTED`` freezes today's gaps; it may only shrink.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "src/flow/tinglongwu/cli.py"
ARGS = ROOT / "src/flow/tinglongwu/reverse/args.py"

_FLAG_RE = re.compile(r"""add_argument\(\s*["'](--[A-Za-z0-9-]+)["']""")

KNOWN_UNDOCUMENTED = {
    "cli.py": frozenset({
        "--clean-disfluency", "--face-to-face", "--lang-candidates",
        "--lang-file", "--min-words", "--mt-pending", "--no-mt-stream",
        "--no-splash", "--overlay", "--reprobe", "--selftest", "--speakers",
        "--speed", "--tech-labels", "--time-backend", "--version", "--voice",
        "--voice-device", "--voice-speaker",
    }),
    "args.py": frozenset({
        "--allow-monitor", "--clean-disfluency", "--enter-sends",
        "--follow-file", "--follow-langs", "--input", "--max-seg",
        "--no-back", "--no-confirm", "--no-play", "--no-tts", "--out-sr",
        "--overlay", "--preview-device", "--qwen", "--send-mode",
        "--vosk-model", "--vosk-python", "--voice",
    }),
}


def collect_flags(path: Path) -> set:
    return set(_FLAG_RE.findall(path.read_text(encoding="utf-8")))


def doc_text(root: Path = ROOT) -> str:
    files = sorted((root / "docs").glob("*.md")) + [root / "README.md"]
    return "".join(f.read_text(encoding="utf-8") for f in files if f.exists())


def check(path: Path, known: frozenset, docs: str):
    """Return (new undocumented flags, stale known entries)."""
    flags = collect_flags(path)
    missing = {f for f in flags if f not in docs}
    return sorted(missing - known), sorted(k for k in known if k not in missing)


def test_every_cli_flag_is_documented_or_known():
    docs = doc_text()
    for name, path in (("cli.py", CLI), ("args.py", ARGS)):
        new, _ = check(path, KNOWN_UNDOCUMENTED[name], docs)
        assert not new, f"{name}: flags with no docs/*.md / README.md mention: {new}"


def test_known_undocumented_only_shrinks():
    docs = doc_text()
    for name, path in (("cli.py", CLI), ("args.py", ARGS)):
        _, stale = check(path, KNOWN_UNDOCUMENTED[name], docs)
        assert not stale, f"{name}: remove from KNOWN_UNDOCUMENTED (documented or gone): {stale}"


def test_new_flag_in_a_copy_makes_the_check_fail(tmp_path):
    copy = tmp_path / "cli.py"
    copy.write_text(
        CLI.read_text(encoding="utf-8") + '\np.add_argument("--zz-new", help="x")\n',
        encoding="utf-8",
    )
    new, _ = check(copy, KNOWN_UNDOCUMENTED["cli.py"], doc_text())
    assert new == ["--zz-new"]


def test_documented_flag_left_in_known_list_fails(tmp_path):
    copy = tmp_path / "cli.py"
    copy.write_text(CLI.read_text(encoding="utf-8"), encoding="utf-8")
    _, stale = check(copy, KNOWN_UNDOCUMENTED["cli.py"] | {"--file"}, doc_text())
    assert stale == ["--file"]
