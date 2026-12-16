#!/usr/bin/env bash
# MapDSL — convenience wrapper (Linux / macOS / Windows Git Bash).
#
# Finds a Python interpreter and delegates to run.py, which chooses between
# the project venv and the system interpreter and handles all commands.
# (run.py, not this script, decides which interpreter runs the command, so a
#  venv that was built for another OS can't break the launcher.)
#
# Usage:
#   bash run.sh compile mymap.vmdsl
#   bash run.sh preview mymap.vmf -o preview.png
#   bash run.sh check mymap.vmdsl
#   bash run.sh vmf_to_mapdsl input.vmf -o output.vmdsl
#   bash run.sh setup
#
# On Windows you can also use: run.bat <command> [args...]

set -euo pipefail

MAPDSL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Locate a Python interpreter. Prefer an interpreter from PATH: run.py does
# its own venv detection, so we must not hand it a venv interpreter that may
# have been built for a different OS.
find_python() {
    local name cand
    # "command -v python3" on Windows can match the Microsoft Store stub, which
    # exists but refuses to run; probe each candidate before accepting it.
    for name in python3 python py; do
        if command -v "$name" >/dev/null 2>&1 && "$name" -c 'import sys' >/dev/null 2>&1; then
            printf '%s\n' "$name"
            return 0
        fi
    done
    # Last resort: an interpreter inside the venv (either layout).
    for cand in \
        "$MAPDSL_ROOT/.venv/bin/python3" \
        "$MAPDSL_ROOT/.venv/bin/python" \
        "$MAPDSL_ROOT/.venv/Scripts/python.exe" \
        "$MAPDSL_ROOT/.venv/Scripts/python"; do
        if [ -f "$cand" ] && "$cand" -c 'import sys' >/dev/null 2>&1; then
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

exec "$PYTHON" "$MAPDSL_ROOT/run.py" "$@"
