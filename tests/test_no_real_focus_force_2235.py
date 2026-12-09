"""#2235: the real Tk focus_force can segfault a worker under xvfb (no window manager); tests use focus_set()."""
import ast
from pathlib import Path

TESTS = Path(__file__).parent
# keyboard-post test needs real focus; move it off focus_force in a follow-up (#2235 Refs)
KNOWN = {"test_gui_menu_post_2214.py"}


def _focus_force_calls(src: str) -> list[int]:
    return [n.lineno for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "focus_force"]


def test_no_test_file_calls_focus_force_unpatched():
    bad = []
    for p in sorted(TESTS.glob("**/*.py")):
        src = p.read_text(encoding="utf-8")
        if p.name not in KNOWN and _focus_force_calls(src) and '"focus_force"' not in src:  # a monkeypatch of it counts as patched
            bad.append(p.name)
    assert not bad, f"real focus_force() in {bad}: use focus_set() or monkeypatch tk.Misc.focus_force"


def test_guard_flags_an_unpatched_call():
    assert _focus_force_calls("w.focus_force()\n") == [1]
    assert _focus_force_calls("w.focus_set()\n") == []
