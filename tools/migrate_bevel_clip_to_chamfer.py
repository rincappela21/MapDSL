#!/usr/bin/env python3
"""Migrate .vmdsl files from bevel/clip/bevel_brush syntax to unified chamfer() syntax.

Replaces:
  bevel((min) (max), "edge", amount, "mat")           → chamfer((min) (max), "edge", amount, "mat")
  bevel_brush(ref("X"), "edge", amount, "mat")          → chamfer(ref("X"), "edge", amount, "mat")
  clip(ref("X"), (p), (n), "keep", "mat")              → chamfer(ref("X"), (p), (n), "keep", "mat")

Usage:
    python3 migrate_bevel_clip_to_chamfer.py file.vmdsl [file2.vmdsl ...]
    python3 migrate_bevel_clip_to_chamfer.py *.vmdsl
"""
import re
import sys
from pathlib import Path

def migrate(content: str) -> str:
    """Migrate bevel/clip/bevel_brush calls to chamfer()."""
    lines = content.split('\n')
    migrated = []
    changes = 0
    
    for line in lines:
        original = line
        # bevel((min) (max), "edge", amount, ...) → chamfer(...)
        # Only replace at the start of the helper call (not inside comments)
        stripped = line.lstrip()
        if stripped.startswith('bevel(') and not stripped.startswith('//'):
            line = line.replace('bevel(', 'chamfer(', 1)
            changes += 1
        elif stripped.startswith('bevel_brush(') and not stripped.startswith('//'):
            line = line.replace('bevel_brush(', 'chamfer(', 1)
            changes += 1
        elif stripped.startswith('clip(') and not stripped.startswith('//'):
            line = line.replace('clip(', 'chamfer(', 1)
            changes += 1
        
        migrated.append(line)
    
    return '\n'.join(migrated), changes


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    
    total_changes = 0
    for path in sys.argv[1:]:
        p = Path(path)
        if not p.exists():
            print(f"SKIP: {path} not found")
            continue
        content = p.read_text(encoding='utf-8')
        migrated, changes = migrate(content)
        if changes > 0:
            p.write_text(migrated, encoding='utf-8')
            print(f"Migrated: {path} ({changes} replacement(s))")
            total_changes += changes
        else:
            print(f"No changes: {path}")
    
    print(f"\nTotal: {total_changes} replacement(s)")


if __name__ == '__main__':
    main()
