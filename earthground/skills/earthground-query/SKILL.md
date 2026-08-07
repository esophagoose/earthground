---
name: earthground-query
description: Query resolved Earthground PCB geometry with `earthground query`, including board-frame pad centers/sizes/nets/layers, top-level module courtyard blocks and port escape pads, and deterministic MST airwire lengths. Use when inspecting placement coordinates, debugging hierarchy rotation or bottom-side mirroring, comparing connectivity-oriented floorplans, or producing machine-readable geometry without parsing an exported KiCad board.
---

# Query Earthground PCB geometry

Run from an installed environment or use `uv run earthground` in an Earthground
source checkout. Pass the Python design file, not a project directory. The
command imports and validates the design before resolving geometry.

## Select the query

Inspect every physical pad on named flattened components:

```bash
earthground query path/to/design.py --pads CH1_R3,CH1_U1
```

Use flattened names exactly as emitted by hierarchical layout, separated by
commas. The result includes board-frame center, width/height, composed rotation,
resolved net, and copper layer for each pad.

Inspect all direct top-level component/module placement blocks:

```bash
earthground query path/to/design.py --blocks
```

The result includes the descendant courtyard-union bbox, placement origin,
origin-to-bbox-center offset, rotation, side, and port-connected physical pads.

Calculate deterministic Euclidean minimum-spanning-tree airwires:

```bash
earthground query path/to/design.py --airwires
```

Combine flags when useful. Add `--json` for tooling:

```bash
earthground query path/to/design.py --pads CH1_U1 --blocks --airwires --json
```

Treat JSON stdout as the machine-readable artifact. Do not recompute pad
coordinates from footprint and module rotations: this query shares the
board-export transform, including arbitrary angles, nesting, and bottom-side
mirroring.

## Handle results and failures

- Exit 0 means the selected query completed.
- Exit 2 means the source/selection is invalid, including an unknown flattened
  component or no query flag.
- Exit 1 means design validation or geometry resolution failed.
- Treat missing courtyard data as a footprint defect; run the dedicated
  footprint lint workflow rather than substituting pad bounds.
- Treat unexpected net names as a connectivity/hierarchy issue. Inspect the
  owning design's `pin_to_net` data before changing the geometry resolver.
