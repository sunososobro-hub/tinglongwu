"""#2293: every TLWU_* name used under src/ must be documented in docs/environment.md."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"TLWU_[A-Z0-9_]+")


def _names(root: Path) -> set[str]:
    found: set[str] = set()
    for p in root.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".txt", ".md", ".json"}:
            found |= set(NAME.findall(p.read_text(encoding="utf-8", errors="ignore")))
    return found


def test_environment_doc_lists_every_src_variable():
    doc = (ROOT / "docs" / "environment.md").read_text(encoding="utf-8")
    documented = set(NAME.findall(doc))
    missing = sorted(_names(ROOT / "src") - documented)
    assert not missing, f"add to docs/environment.md: {missing}"


def test_environment_doc_has_table_columns_and_is_linked():
    doc = (ROOT / "docs" / "environment.md").read_text(encoding="utf-8")
    assert "| Name | What it changes | Default | Example |" in doc
    assert "Internal, experimental or test-only" in doc
    assert "environment.md" in (ROOT / "docs" / "details.md").read_text(encoding="utf-8")


def test_environment_doc_names_exist_in_src():
    """The reverse check: a documented name nobody reads any more is stale."""
    doc = (ROOT / "docs" / "environment.md").read_text(encoding="utf-8")
    stale = sorted(set(NAME.findall(doc)) - _names(ROOT / "src"))
    assert not stale, f"not in src/ any more: {stale}"
