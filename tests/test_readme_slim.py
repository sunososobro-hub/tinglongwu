"""#166: README is slimmed in steps by moving sections verbatim to docs/; no link may break on the way.

README_MAX_BYTES is a ratchet: each split PR lowers it, the last one sets the #166 goal (6 KB).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
DETAILS = ROOT / "docs" / "details.md"  # #347: README keeps charts only; details.md is the text hub, published on Pages
README_MAX_BYTES = 6 * 1024 + 704  # #2396: +128 for 1 contributors-row entry (README 6657 -> 6777 bytes measured); #2179: +320 for 2 contributors-row entries (README 6395 -> 6657 bytes measured, ~131 bytes per entry); # #166 goal reached in part 3 (part 1: 28 KB, part 2: 16 KB, was ~39 KB); #734: +256 for the 3 mode-GIF img tags (216 bytes measured, zero prose: the #689 test caps prose)
MOVED = ("licenses", "benchmarks", "linux-reverse", "disclaimer", "install", "models", "privacy", "usage")


def _slug(heading: str) -> str:
    # GitHub heading anchor: lower case, drop punctuation except '-' and '_', spaces -> '-'
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _anchors(md: Path) -> set[str]:
    return {_slug(m) for m in re.findall(r"^#+ (.+)$", md.read_text("utf-8"), re.M)}


def _links(md: Path):
    return re.findall(r"\]\(([^)\s]+)\)", md.read_text("utf-8"))


def _check(md: Path) -> list[str]:
    bad = []
    for target in _links(md):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        path, _, anchor = target.partition("#")
        dest = (md.parent / path).resolve() if path else md
        if not dest.exists():
            bad.append(target)
        elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
            bad.append(target)
    return bad


def test_readme_size_budget():
    assert README.stat().st_size <= README_MAX_BYTES


def test_readme_links_and_anchors_resolve():
    assert _check(README) == []


def test_docs_links_and_anchors_resolve():
    for md in sorted((ROOT / "docs").glob("*.md")):
        assert _check(md) == [], md.name


def test_moved_sections_live_in_docs_and_readme_links_them():
    links = _links(DETAILS)
    for name in MOVED:
        doc = ROOT / "docs" / f"{name}.md"
        assert doc.stat().st_size > 500, name
        assert f"{name}.md" in links, name


def test_slug_matches_github_rules():
    assert _slug("Acceptable Use / Consent") == "acceptable-use--consent"
    assert _slug("Linux reverse mode (experimental, untested)") == "linux-reverse-mode-experimental-untested"


def _load_checker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_readme_docs", ROOT / "scripts" / "check_readme_docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_readme_at_most_60_lines():  # #342
    assert len(README.read_text("utf-8").splitlines()) <= 60


def test_checker_script_ok_on_repo():  # #342: relative links in README + docs resolve (exit 0)
    assert _load_checker().main([]) == 0


def test_checker_detects_removed_heading_and_broken_link(tmp_path):
    chk = _load_checker()
    (tmp_path / "a.md").write_text("# Kept\n[x](missing.md)\n", "utf-8")
    assert chk.missing_headings("# Kept\n## Gone\n", "# Kept\n", tmp_path) == ["Gone"]
    assert chk.broken_links([tmp_path / "a.md"]) == ["a.md: missing.md"]


def test_checker_flags_setup_command_above_advanced_heading():  # #703
    chk = _load_checker()
    h = "## 開發者／進階安裝"
    assert chk.setup_cmds_above_advanced("# t\nrun `tlwu-setup --deps`\n" + h + "\n", h) == ["run `tlwu-setup --deps`"]
    assert chk.setup_cmds_above_advanced("# t\n" + h + "\ntlwu-setup --deps\n", h) == []
    assert chk.setup_cmds_above_advanced("# t\ntlwu-setup is the only network program\n" + h + "\n", h) == []
    assert chk.setup_cmds_above_advanced("# t\n", h) == [f"missing heading: {h}"]


def test_full_zh_readmes_put_setup_exe_first():  # #703
    for name in ("readme-full.zh-TW.md", "readme-full.zh-CN.md"):
        text = (ROOT / "docs" / name).read_text("utf-8")
        adv = text.index(_load_checker().ADVANCED_HEADINGS[name])
        assert text.index("tinglongwu-setup.exe") < adv
        assert "3–8" in text[:adv]  # what-to-expect line
        assert "tinglongWu →" in text[:adv]  # uninstall line


def test_readme_links_docs_page_and_charts_exist():  # #347
    text = README.read_text("utf-8")
    assert "https://sunososobro-hub.github.io/tinglongwu/docs.html" in text
    for img in re.findall(r"\]\((docs/img/[^)\s]+)\)", text):
        assert (ROOT / img).exists(), img
