# Future Features — Not Yet Implemented

## Multi-Chamfer Detection
- **Priority**: Low
- **Status**: Forward compilation works; reverse recognition does not
- **Problem**: recognize_chamfer() requires exactly 1 non-axis face; stacked chamfers produce 2+
- **Approach**: Detect multiple 45° faces, recover each independently, emit as nested chamfer() chain
- **Workaround**: Stacked chamfers correctly fall to raw side emission (geometrically faithful)
- **See**: worklog.md task MULTI-CHAMFER-FUTURE-FEATURE

## Cylinder Cutter Recognition
- **Priority**: Medium
- **Status**: Deferred in face database design v4
- **Problem**: Cylinder cutters produce curved fragment faces that don't cluster cleanly
- **Approach**: Radial normal fit + circle solve (6-8 DoF)
- **See**: face_database/design_v4.md §6.7

## Nested CSG Detection
- **Priority**: Low (blocked)
- **Status**: Blocked by forward compiler bug
- **Problem**: subtract(subtract(A,B),C) silently drops outer subtract
- **Workaround**: Use multi-cutter form subtract(A,[B,C,...])
- **See**: csg_advanced_research.md §6

## Non-Axis-Aligned Cutter Simulation
- **Priority**: Medium
- **Status**: Documented caveat in face database v4
- **Problem**: A1 simulation uses Brush(sides=box(...)) for axis-aligned cutters (matching forward compiler side order); non-axis-aligned cutters use _halfspaces_to_brush which may produce different side order
- **Approach**: Replace AABB comparison with side-order-invariant comparison (multiset of fragment volumes)
- **See**: face_database/design_v4.md §5.4 4j
