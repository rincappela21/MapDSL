import re, sys

# Explicit UTF-8 (Windows would otherwise default to the ANSI code page).
with open(sys.argv[1], encoding='utf-8', errors='replace') as f:
    content = f.read()

# Find all solid blocks
solid_starts = [m.start() for m in re.finditer(r"\tsolid", content)]
for i, start in enumerate(solid_starts):
    end = solid_starts[i+1] if i+1 < len(solid_starts) else len(content)
    chunk = content[start:end]
    
    sides = re.findall(r'"plane" "(.*?)"\s*"material" "(.*?)"', chunk)
    if sides:
        mats = [m for p, m in sides]
        overrides = [(p, m) for p, m in sides if mats.count(m) == 1]
        defaults = [m for p, m in sides if mats.count(m) > 1]
        
        print(f"Solid {i+1}: {len(sides)} sides, default={defaults[0] if defaults else 'none'}")
        for p, m in overrides:
            # Compute which direction this face points
            pts = p.replace('(', '').replace(')', '').split()
            x1,y1,z1 = float(pts[0]),float(pts[1]),float(pts[2])
            x2,y2,z2 = float(pts[3]),float(pts[4]),float(pts[5])
            x3,y3,z3 = float(pts[6]),float(pts[7]),float(pts[8])
            # Normal = cross product
            v1 = (x2-x1, y2-y1, z2-z1)
            v2 = (x3-x2, y3-y2, z3-z2)
            nx = v1[1]*v2[2]-v1[2]*v2[1]
            ny = v1[2]*v2[0]-v1[0]*v2[2]
            nz = v1[0]*v2[1]-v1[1]*v2[0]
            l = (nx*nx+ny*ny+nz*nz)**0.5
            if l > 0:
                nx,ny,nz = nx/l, ny/l, nz/l
            dir_str = f"({nx:+.1f} {ny:+.1f} {nz:+.1f})"
            print(f"  Override: {m:35s} normal={dir_str}")
        print()
