import re, sys

# Explicit UTF-8 (Windows would otherwise default to the ANSI code page).
with open(sys.argv[1], encoding='utf-8', errors='replace') as f:
    content = f.read()

names = {"2":"floor","9":"ceiling","16":"wall_n","23":"wall_s","30":"wall_e","37":"wall_w"}

# Find all "id" and "plane" lines, tracking which solid we're in
lines = content.split('\n')
current_solid_id = None
current_planes = []
current_mats = []
in_side = False
results = []

for line in lines:
    s = line.strip()
    if s == 'solid':
        if current_solid_id and current_planes:
            results.append((current_solid_id, current_planes, current_mats))
        current_solid_id = None
        current_planes = []
        current_mats = []
    elif s.startswith('"id"') and current_solid_id is None and current_planes == []:
        # This might be a solid id (if we just saw "solid")
        pass
    elif s.startswith('"plane"'):
        p = s.split('"')[3]
        current_planes.append(p)
    elif s.startswith('"material"'):
        m = s.split('"')[3]
        current_mats.append(m)

if current_solid_id is None and current_planes:
    results.append(("", current_planes, current_mats))

# Actually let's just find solids by counting
# Simpler: just print all planes with their order
print("All planes in order:")
solid_num = 0
side_num = 0
for line in lines:
    s = line.strip()
    if s == 'solid':
        solid_num += 1
        side_num = 0
        names_list = ["floor","ceiling","wall_n","wall_s","wall_e","wall_w"]
        name = names_list[solid_num-1] if solid_num <= 6 else f"solid{solid_num}"
        print(f"\n=== {name} (solid {solid_num}) ===")
    elif s.startswith('"plane"'):
        side_num += 1
        p = s.split('"')[3]
        print(f"  side {side_num}: {p}")
