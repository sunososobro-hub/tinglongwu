"""#2035, #2169 (abort: signal or stack overflow): tests._pwsh.run_pwsh retries a pwsh crash banner exactly once."""
import sys
import textwrap

import pytest

from _pwsh import CRASH_BANNER, PwshCrash, run_pwsh


def _fake(tmp_path, crashes, silent=False):
    """Fake pwsh (a python script): prints the banner on the first `crashes` calls, then OK."""
    counter = tmp_path / "calls"
    script = tmp_path / "fakepwsh.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys
        p = r'{counter}'
        n = int(open(p).read()) if os.path.exists(p) else 0
        open(p, 'w').write(str(n + 1))
        if os.environ.get('PSModuleAnalysisCachePath') is None or os.environ.get('POWERSHELL_UPDATECHECK') != 'Off':
            sys.exit(7)
        if n < {crashes}:
            if not {silent!r}:
                print({CRASH_BANNER!r})
            sys.exit(0)
        print('real output'); sys.exit(3 if 'fail' in sys.argv else 0)
    """))
    return [sys.executable, str(script)], counter


def test_retries_once_after_crash(tmp_path):
    fake, counter = _fake(tmp_path, crashes=1)
    r = run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "real output"
    assert counter.read_text() == "2"


def test_second_crash_fails_with_banner(tmp_path):
    fake, counter = _fake(tmp_path, crashes=99)
    with pytest.raises(PwshCrash, match=CRASH_BANNER):
        run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert counter.read_text() == "2"


def test_real_script_error_is_not_retried(tmp_path):
    fake, counter = _fake(tmp_path, crashes=0)
    r = run_pwsh(["fail"], pwsh=fake)
    assert r.returncode == 3 and b"real output" in r.stdout
    assert counter.read_text() == "1"


def test_silent_empty_output_is_retried_once(tmp_path):
    fake, counter = _fake(tmp_path, crashes=1, silent=True)
    r = run_pwsh(["-Command", "x"], pwsh=fake, text=True, expect_output=True)
    assert r.returncode == 0 and r.stdout.strip() == "real output"
    assert counter.read_text() == "2"


def test_empty_output_without_expect_output_is_returned_once(tmp_path):
    fake, counter = _fake(tmp_path, crashes=99, silent=True)
    r = run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert r.returncode == 0 and r.stdout == "" and counter.read_text() == "1"


def test_second_silent_crash_fails_with_empty_output(tmp_path):
    fake, counter = _fake(tmp_path, crashes=99, silent=True)
    with pytest.raises(PwshCrash, match="empty output"):
        run_pwsh(["-Command", "x"], pwsh=fake, text=True, expect_output=True)
    assert counter.read_text() == "2"


def _abort_fake(tmp_path, aborts, mode):
    """Fake pwsh: aborts on the first `aborts` calls (mode 'signal' = SIGABRT, 'stack' = stderr text, exit 134)."""
    counter = tmp_path / "calls"
    script = tmp_path / "fakeabort.py"
    script.write_text(textwrap.dedent(f"""
        import os, signal, sys
        p = r'{counter}'
        n = int(open(p).read()) if os.path.exists(p) else 0
        open(p, 'w').write(str(n + 1))
        if n < {aborts}:
            if {mode!r} == 'signal':
                os.kill(os.getpid(), signal.SIGABRT)
            sys.stderr.write('Stack overflow.\\n'); sys.exit(134)
        print('real output')
    """))
    return [sys.executable, str(script)], counter


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("mode", ["signal", "stack"])
def test_pwsh_abort_is_retried_once(tmp_path, mode):
    fake, counter = _abort_fake(tmp_path, 1, mode)
    r = run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "real output"
    assert counter.read_text() == "2"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_second_signal_abort_names_the_signal(tmp_path):
    fake, counter = _abort_fake(tmp_path, 99, "signal")
    with pytest.raises(PwshCrash, match="signal 6"):
        run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert counter.read_text() == "2"


def test_second_stack_overflow_names_it(tmp_path):
    fake, counter = _abort_fake(tmp_path, 99, "stack")
    with pytest.raises(PwshCrash, match="stack overflow"):
        run_pwsh(["-Command", "x"], pwsh=fake, text=True)
    assert counter.read_text() == "2"
