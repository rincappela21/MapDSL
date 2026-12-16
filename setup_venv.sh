#!/usr/bin/env bash
# MapDSL — virtual environment setup (Linux / macOS / Windows Git Bash).
#
# Creates a .venv in the MapDSL root and installs the dependencies from
# requirements.txt. Delegates to ``run.py setup`` so the POSIX and Windows
# paths share one implementation (the venv interpreter lives in .venv/bin
# on POSIX and .venv/Scripts on Windows).
#
# Usage:
#   bash setup_venv.sh
#   python run.py setup      # equivalent, and works in cmd.exe / PowerShell too
#
# After setup, run MapDSL with either:
#   bash run.sh <command> [args...]      # Linux / macOS / Git Bash
#   run.bat <command> [args...]          # Windows cmd.exe / PowerShell
#   python run.py <command> [args...]    # any platform

set -euo pipefail

MAPDSL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

find_python() {
    local cand name
    for cand in python3 python py; do
        if command -v "$cand" >/dev/null 2>&1; then
            printf '%s\n' "$cand"
            return 0
        fi
    done
    return 1
}

if ! PYTHON="$(find_python)"; then
    echo "ERROR: no Python interpreter found. Install Python 3.10+ first." >&2
    exit 1
fi

"$PYTHON" -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required"'

echo "=== MapDSL Virtual Environment Setup ==="
echo "Project root: $MAPDSL_ROOT"
echo "Interpreter:  $PYTHON"
echo ""

exec "$PYTHON" "$MAPDSL_ROOT/run.py" setup
