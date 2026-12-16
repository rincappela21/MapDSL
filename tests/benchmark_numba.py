#!/usr/bin/env python3
"""Benchmark: numpy vs raw Python vs Numba for the hot geometry functions.

Tests the 3 functions that dominate profiling:
1. _outward_normal_wrt_centroid (cross product on 3-element vectors)
2. _group_sides_into_faces (groups coplanar triangles)
3. _dominant_material (counts materials in sides)

Compares:
- Current numpy implementation
- Raw Python tuples (no numpy)
- Raw Python + Numba @njit
"""
import os
import sys
import time
import math
import tempfile
import numpy as np
from pathlib import Path

# Repo-relative module discovery (works on any OS and cwd).
_REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mapdsl.console_compat import enable_utf8_console

enable_utf8_console()

# --- Version 1: Current numpy implementation ---

def cross_numpy(p2, p1, p3):
    """Current implementation using numpy."""
    n = np.cross(p2 - p1, p3 - p1)
    nl = float(np.linalg.norm(n))
    if nl < 1e-9:
        return None
    n = n / nl
    to_face = p1 - np.array([128.0, 128.0, 128.0])  # fake centroid
    dot_pos = float(np.dot(n, to_face))
    if dot_pos >= -dot_pos:
        return tuple(float(c) for c in n)
    else:
        return tuple(float(c) for c in -n)

# --- Version 2: Raw Python tuples ---

def cross_raw(p1, p2, p3, centroid):
    """Raw Python implementation — no numpy."""
    # v1 = p2 - p1
    v1x, v1y, v1z = p2[0]-p1[0], p2[1]-p1[1], p2[2]-p1[2]
    # v2 = p3 - p1
    v2x, v2y, v2z = p3[0]-p1[0], p3[1]-p1[1], p3[2]-p1[2]
    # cross = v1 × v2
    nx = v1y * v2z - v1z * v2y
    ny = v1z * v2x - v1x * v2z
    nz = v1x * v2y - v1y * v2x
    nl = math.sqrt(nx*nx + ny*ny + nz*nz)
    if nl < 1e-9:
        return None
    nx, ny, nz = nx/nl, ny/nl, nz/nl
    # to_face = p1 - centroid
    tfx, tfy, tfz = p1[0]-centroid[0], p1[1]-centroid[1], p1[2]-centroid[2]
    # dot = n · to_face
    dot_pos = nx*tfx + ny*tfy + nz*tfz
    if dot_pos >= -dot_pos:
        return (nx, ny, nz)
    else:
        return (-nx, -ny, -nz)

# --- Version 3: Numba ---

try:
    from numba import njit
    HAS_NUMBA = True
    
    @njit
    def cross_numba(p1x, p1y, p1z, p2x, p2y, p2z, p3x, p3y, p3z,
                    cx, cy, cz):
        """Numba-compiled cross product."""
        v1x = p2x - p1x
        v1y = p2y - p1y
        v1z = p2z - p1z
        v2x = p3x - p1x
        v2y = p3y - p1y
        v2z = p3z - p1z
        nx = v1y * v2z - v1z * v2y
        ny = v1z * v2x - v1x * v2z
        nz = v1x * v2y - v1y * v2x
        nl = math.sqrt(nx*nx + ny*ny + nz*nz)
        if nl < 1e-9:
            return (0.0, 0.0, 0.0, 0.0)  # last element = valid flag
        nx = nx / nl
        ny = ny / nl
        nz = nz / nl
        tfx = p1x - cx
        tfy = p1y - cy
        tfz = p1z - cz
        dot_pos = nx*tfx + ny*tfy + nz*tfz
        if dot_pos >= -dot_pos:
            return (nx, ny, nz, 1.0)
        else:
            return (-nx, -ny, -nz, 1.0)
    
    # Warm up Numba (triggers compilation)
    cross_numba(0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0)
    
except ImportError:
    HAS_NUMBA = False
    print("Numba not available, skipping Numba benchmark")

# --- Benchmark ---

def generate_test_sides(n):
    """Generate n random side triangles for testing."""
    import random
    random.seed(42)
    sides = []
    for _ in range(n):
        p1 = np.array([random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024)])
        p2 = np.array([random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024)])
        p3 = np.array([random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024),
                       random.uniform(-1024, 1024)])
        sides.append((p1, p2, p3))
    return sides

def generate_test_sides_raw(n):
    """Generate n random side triangles as raw tuples."""
    import random
    random.seed(42)
    sides = []
    for _ in range(n):
        p1 = (random.uniform(-1024, 1024),
              random.uniform(-1024, 1024),
              random.uniform(-1024, 1024))
        p2 = (random.uniform(-1024, 1024),
              random.uniform(-1024, 1024),
              random.uniform(-1024, 1024))
        p3 = (random.uniform(-1024, 1024),
              random.uniform(-1024, 1024),
              random.uniform(-1024, 1024))
        sides.append((p1, p2, p3))
    return sides


def benchmark_cross_product(n_sides=10000):
    """Benchmark the cross product function."""
    print(f"\n{'='*60}")
    print(f"Cross Product Benchmark ({n_sides} calls)")
    print(f"{'='*60}")
    
    centroid_np = np.array([128.0, 128.0, 128.0])
    centroid_raw = (128.0, 128.0, 128.0)
    
    # Generate test data
    sides_np = generate_test_sides(n_sides)
    sides_raw = generate_test_sides_raw(n_sides)
    
    # Version 1: numpy
    t0 = time.perf_counter()
    for p1, p2, p3 in sides_np:
        cross_numpy(p2, p1, p3)
    t_numpy = time.perf_counter() - t0
    print(f"  numpy:          {t_numpy:.4f}s ({n_sides/t_numpy:.0f} calls/s)")
    
    # Version 2: raw Python
    t0 = time.perf_counter()
    for p1, p2, p3 in sides_raw:
        cross_raw(p1, p2, p3, centroid_raw)
    t_raw = time.perf_counter() - t0
    print(f"  raw Python:     {t_raw:.4f}s ({n_sides/t_raw:.0f} calls/s)")
    print(f"  speedup:        {t_numpy/t_raw:.1f}x")
    
    # Version 3: Numba
    if HAS_NUMBA:
        t0 = time.perf_counter()
        for p1, p2, p3 in sides_raw:
            cross_numba(p1[0], p1[1], p1[2],
                        p2[0], p2[1], p2[2],
                        p3[0], p3[1], p3[2],
                        centroid_raw[0], centroid_raw[1], centroid_raw[2])
        t_numba = time.perf_counter() - t0
        print(f"  Numba:          {t_numba:.4f}s ({n_sides/t_numba:.0f} calls/s)")
        print(f"  speedup vs np:  {t_numpy/t_numba:.1f}x")
        print(f"  speedup vs raw: {t_raw/t_numba:.1f}x")
    
    return t_numpy, t_raw, (t_numba if HAS_NUMBA else None)


def benchmark_group_sides(n_solids=100, sides_per_solid=12):
    """Benchmark _group_sides_into_faces with different backends."""
    print(f"\n{'='*60}")
    print(f"Group Sides Benchmark ({n_solids} solids × {sides_per_solid} sides)")
    print(f"{'='*60}")
    
    import mapdsl.reverse.converter as v
    
    # Generate fake solids with random sides
    from mapdsl.preview.vmf_mesh import Side
    import random
    random.seed(42)
    
    all_sides = []
    for _ in range(n_solids):
        sides = []
        for _ in range(sides_per_solid):
            p1 = np.array([random.uniform(-1024, 1024)] * 3)
            p2 = np.array([random.uniform(-1024, 1024)] * 3)
            p3 = np.array([random.uniform(-1024, 1024)] * 3)
            sides.append(Side(p1=p1, p2=p2, p3=p3, material="test"))
        all_sides.append(sides)
    
    # Current implementation
    t0 = time.perf_counter()
    for sides in all_sides:
        v._group_sides_into_faces(sides)
    t_current = time.perf_counter() - t0
    print(f"  Current (numpy): {t_current:.4f}s")
    print(f"  Per solid:       {t_current/n_solids*1000:.2f}ms")
    
    return t_current


def benchmark_real_conversion():
    """Benchmark the full conversion on a TF2 map subset."""
    print(f"\n{'='*60}")
    print(f"Real Conversion Benchmark (200-solid TF2 subset)")
    print(f"{'='*60}")
    
    import mapdsl.reverse.converter as v
    from mapdsl.preview import vmf_mesh
    from pathlib import Path
    
    # Point MAPDSL_TF2_DIR at a folder of decompiled maps to run this benchmark.
    _tf2_dir = Path(os.environ.get("MAPDSL_TF2_DIR", str(Path(tempfile.gettempdir()) / "tf2maps")))
    vmf_path = str(_tf2_dir / "cp_coldfront_d.vmf")
    if not Path(vmf_path).exists():
        print("  SKIP: TF2 map not found")
        return None
    
    solids = vmf_mesh.parse_vmf(vmf_path)
    subset = solids[:200]
    
    # Write subset VMF
    lines = ['versioninfo', '{', '\t"editorversion" "400"', '}', 'visgroups', '{', '}', 'world', '{', '\t"classname" "worldspawn"']
    for s in subset:
        lines.append('\tsolid\n\t{')
        for side in s.sides:
            lines.append('\t\tside\n\t\t{')
            p1, p2, p3 = side.p1, side.p2, side.p3
            lines.append(f'\t\t\t"plane" "({p1[0]:.6g} {p1[1]:.6g} {p1[2]:.6g}) ({p2[0]:.6g} {p2[1]:.6g} {p2[2]:.6g}) ({p3[0]:.6g} {p3[1]:.6g} {p3[2]:.6g})"')
            lines.append(f'\t\t\t"material" "{side.material}"')
            lines.append('\t\t\t"uaxis" "[1 0 0 0] 0.25"\n\t\t\t"vaxis" "[0 1 0 0] 0.25"\n\t\t\t"rotation" "0"\n\t\t\t"lightmapscale" "16"\n\t\t\t"smoothing_groups" "0"')
            lines.append('\t\t}')
        lines.append('\t}')
    lines.append('}\ncameras {\n\t"activecamera" "-1"\n}\ncordons {\n}')
    subset_text = '\n'.join(lines)
    
    t0 = time.perf_counter()
    result = v.convert_vmf_text(subset_text, phase=6)
    t_convert = time.perf_counter() - t0
    
    print(f"  Conversion time: {t_convert:.2f}s")
    print(f"  Per solid:       {t_convert/200*1000:.1f}ms")
    
    # Extract stats
    for line in result.split('\n'):
        if 'Helper stats:' in line or 'Recognized' in line:
            print(f"  {line.strip()}")
    
    return t_convert


if __name__ == "__main__":
    print("="*60)
    print("Numba vs Raw Python vs Numpy Benchmark")
    print("="*60)
    
    # Benchmark 1: Cross product
    t_np, t_raw, t_nb = benchmark_cross_product(n_sides=50000)
    
    # Benchmark 2: Group sides
    benchmark_group_sides(n_solids=200, sides_per_solid=12)
    
    # Benchmark 3: Real conversion (current code)
    benchmark_real_conversion()
    
    # Summary
    print(f"\n{'='*60}")
    print("SUMMARY")
    print(f"{'='*60}")
    print(f"Cross product (50k calls):")
    print(f"  numpy:       {t_np:.3f}s")
    print(f"  raw Python:  {t_raw:.3f}s ({t_np/t_raw:.1f}x faster)")
    if t_nb:
        print(f"  Numba:       {t_nb:.3f}s ({t_np/t_nb:.1f}x faster)")
    
    print(f"\nRecommendation:")
    if t_nb and t_nb < t_raw:
        print(f"  Use Numba — {t_np/t_nb:.1f}x faster than numpy, {t_raw/t_nb:.1f}x faster than raw Python")
    elif t_raw < t_np:
        print(f"  Use raw Python — {t_np/t_raw:.1f}x faster than numpy, no compilation needed")
    else:
        print(f"  numpy is fine — no speedup available")
