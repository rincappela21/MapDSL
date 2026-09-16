#!/usr/bin/env bash
# MapDSL — virtual environment setup script
# Creates a .venv in the MapDSL root with all dependencies available.
#
# Usage:
#   cd /path/to/MapDSL
#   bash setup_venv.sh
#
# After setup, activate the venv before running MapDSL:
#   source .venv/bin/activate
#   python3 src/mapdsl.py compile mymap.vmdsl
#
# Or use the run.sh wrapper (auto-activates):
#   bash run.sh compile mymap.vmdsl
#
set -e

MAPDSL_ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$MAPDSL_ROOT/.venv"

echo "=== MapDSL Virtual Environment Setup ==="
echo "Project root: $MAPDSL_ROOT"
echo "Venv dir:     $VENV_DIR"
echo ""

# Check Python version
if ! command -v python3 &>/dev/null; then
    echo "ERROR: python3 not found. Install Python 3.8+ first."
    exit 1
fi
PY_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "Python version: $PY_VERSION"

# Check if venv already exists
if [ -d "$VENV_DIR" ]; then
    echo "WARNING: $VENV_DIR already exists."
    read -p "Remove and recreate? [y/N] " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "Keeping existing venv."
        exit 0
    fi
    rm -rf "$VENV_DIR"
fi

# Create venv with --system-site-packages so it inherits any packages
# already installed via pip --user or apt. This avoids re-downloading
# large packages like scipy/numpy when they're already available.
echo ""
echo "=== Creating virtual environment (with system site packages) ==="
python3 -m venv --system-site-packages "$VENV_DIR"

# Check which packages are missing and install them
echo ""
echo "=== Checking dependencies ==="
MISSING=$("$VENV_DIR/bin/python3" -c "
import importlib, sys
packages = {
    'numpy': 'numpy',
    'scipy': 'scipy',
    'PIL': 'Pillow',
    'trimesh': 'trimesh',
}
missing = []
for mod, pkg in packages.items():
    try:
        importlib.import_module(mod)
    except ImportError:
        missing.append(pkg)
print(' '.join(missing) if missing else '')
")

if [ -n "$MISSING" ]; then
    echo "Missing packages: $MISSING"
    echo "Installing..."
    "$VENV_DIR/bin/pip" install $MISSING
else
    echo "All packages available (inherited from system/user site-packages)."
fi

# Verify
echo ""
echo "=== Verifying installation ==="
"$VENV_DIR/bin/python3" -c "
import numpy; print(f'numpy {numpy.__version__}')
import scipy; print(f'scipy {scipy.__version__}')
import PIL; print(f'Pillow {PIL.__version__}')
import trimesh; print(f'tramesh {trimesh.__version__}')
print('All dependencies OK!')
"

# Quick test
echo ""
echo "=== Quick test: compile a simple map ==="
cd "$MAPDSL_ROOT"
cat > /tmp/mapdsl_setup_test.vmdsl << 'VMDSL'
grid = 16
skybox = auto
brush "test" { box((-64 -64 0) (64 64 128)) mat = "concrete/concretefloor023a" }
player_spawn at (256 256 16) angles (0 0 0)
light_environment "sun" at (0 0 256) angles (0 200 0) pitch -35
    color #FFE0C0 brightness 500 ambient_color #6C7A88 ambient_brightness 200
VMDSL

"$VENV_DIR/bin/python3" src/mapdsl.py compile /tmp/mapdsl_setup_test.vmdsl 2>&1 | tail -3
rm -f /tmp/mapdsl_setup_test.vmdsl /tmp/mapdsl_setup_test.vmf

echo ""
echo "=== Setup complete! ==="
echo ""
echo "To use MapDSL:"
echo "  cd $MAPDSL_ROOT"
echo "  source .venv/bin/activate"
echo "  python3 src/mapdsl.py compile mymap.vmdsl"
echo ""
echo "Or use the run.sh wrapper (auto-activates venv):"
echo "  bash run.sh compile mymap.vmdsl"
echo ""
echo "To exit the venv:"
echo "  deactivate"
