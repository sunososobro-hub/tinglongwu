## 1. Who does what
- Cloud workers (W-hard, S-easy slots, S-hard) take every issue, `os:windows` and `local-only` included (GitHub-hosted Windows jobs verify Windows code).
- `需實測`: implement, merge on green CI with `Refs #N` + a `how to test` issue comment; the owner tests after merge. Never a reason to skip.
- Cloud mergers (R-merge, S-merge, R-hard) merge every ready PR (section 14).
- GUI items (tkinter, a display or screenshots needed) are taken like any other; "no tkinter" / "no display" is never a skip reason. Cloud GUI test step (checked 2026-12-24): `apt-get install -y python3-tk`; make the venv from `/usr/bin/python3.12` (the default `/usr/local/bin/python3` 3.13 has no tkinter); run GUI tests as `TLWU_GUI_SHOTS=<dir> xvfb-run -a -s "-screen 0 1920x1080x24" python -m pytest -q <tests>`. One screenshot route: push the PNGs to branch `shots/N` (N = issue number) and link their raw URLs at that commit sha in the PR body; `stale-branches` keeps `shots/*` for 14 days (#2366).
