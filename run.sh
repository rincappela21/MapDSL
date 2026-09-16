#!/usr/bin/env bash
# MapDSL — convenience wrapper that auto-activates the venv
# Usage:
#   bash run.sh compile mymap.vmdsl
#   bash run.sh preview mymap.vmf -o preview.png
#   bash run.sh check mymap.vmdsl
#   bash run.sh vmf_to_mapdsl input.vmf -o output.vmdsl
#
MAPDSL_ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV_PYTHON="$MAPDSL_ROOT/.venv/bin/python3"

# If venv doesn't exist, create it
if [ ! -f "$VENV_PYTHON" ]; then
    echo "venv not found — running setup..."
    bash "$MAPDSL_ROOT/setup_venv.sh"
fi

# Dispatch to the appropriate script
CMD="$1"
shift || true

case "$CMD" in
    compile|check|preview)
        exec "$VENV_PYTHON" "$MAPDSL_ROOT/src/mapdsl.py" "$CMD" "$@"
        ;;
    vmf_to_mapdsl|convert)
        exec "$VENV_PYTHON" "$MAPDSL_ROOT/src/vmf_to_mapdsl.py" "$@"
        ;;
    *)
        echo "Usage: bash run.sh <command> [args...]"
        echo ""
        echo "Commands:"
        echo "  compile <file.vmdsl>     — compile MapDSL to VMF"
        echo "  check <file.vmdsl>       — validate MapDSL syntax"
        echo "  preview <file.vmf>       — render preview PNG"
        echo "  vmf_to_mapdsl <file.vmf>  — convert VMF back to MapDSL"
        echo ""
        echo "Or run any Python script directly:"
        echo "  .venv/bin/python3 src/your_script.py"
        exit 1
        ;;
esac
