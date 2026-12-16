"""Pytest wrapper around the legacy regression script.

``src/verify_fixes.py`` holds 160+ checks written against the old ad-hoc
``test(name, cond)`` harness.  Porting them all into pytest functions is a
mechanical but large job; until then this wrapper makes the whole script part
of the pytest run and surfaces its output on failure.  New regressions should
be added as real pytest tests under ``tests/unit/``.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tests" / "verify_fixes.py"


@pytest.mark.slow
def test_legacy_regression_suite():
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=600,
    )
    tail = "\n".join((result.stdout + result.stderr).splitlines()[-25:])
    assert result.returncode == 0, f"verify_fixes failed:\n{tail}"
    assert "0 failed" in result.stdout, f"unexpected summary:\n{tail}"
