# Layout and export

## Programmatic placement

```python
import earthground.layout as layout

design.layout.placement["U1"] = layout.Placement(
    position=layout.Position(x=25.0, y=40.0, angle=90.0),
    id=layout.Orientation.TOP,
    layer=layout.Layer.TOP,
)
design.layout.outline = BoundingBox(x1=0, y1=0, x2=60, y2=40)
design.layout.outline_corner_radius = 3.0
```

Placement keys are design component-map refdes values, not necessarily `component.refdes`. Rotations are degrees. `Position.rotate` only accepts multiples of 90, although raw placement models accept floats.

An omitted placement makes the component float into deterministic fallback placement with a warning. This is convenient for early export, not production board layout. Analysis retains those coordinates as fallback provenance but does not use them to pass placement-dependent checks. Construct `KicadExporter(..., strict_placement=True)` to reject every fallback placement; use `Placement.identity()` when a module is intentionally anchored at its parent origin.

Reference-text orientation is an edge (`TOP`, `BOTTOM`, `LEFT`, `RIGHT`, `CENTER`), not text rotation. The code computes its offset based on footprint bounds and component rotation.

Prefer live geometry when placement depends on another part:

```python
design.layout.place_beside(monitor, converter, side="below", gap=0.5)
design.layout.align_pads(monitor.pad(10), shunt.pad(1), axis="x")
design.layout.track_between(
    shunt.pad(1),
    monitor.pad(10),
    width=0.25,
    layer="F.Cu",
    waypoints=[layout.LayoutPoint(4.0, 2.0)],
)
```

`place_beside` uses courtyard bounds and accepts direct components or module
`Design` objects. `align_pads` moves the first direct component on the selected
axis. `track_between` resolves endpoints when copper is flattened, so component
moves, footprint pad revisions, and parent-module rotations are reflected in
the board. It raises when a pad is missing, physically ambiguous, unconnected,
or on a different net. Waypoints remain coordinates in the owning layout's
frame; no call site should copy exported pad coordinates into an endpoint.

## Placement YAML

```yaml
schema_version: 1
placements:
  U1:
    description: optional and ignored
    layer: TOP
    x: 25.0
    y: 40.0
    rotation: 90.0
overrides:
  REG1_R1:
    description: instance-specific module child placement
    layer: TOP
    x: 3.5
    y: -1.0
    rotation: 0.0
tracks:
  - type: segment
    net: GND
    layer: F.Cu
    width: 0.25
    start: {x: 10.0, y: 12.0}
    end: {x: 18.0, y: 12.0}
vias:
  - net: GND
    position: {x: 18.0, y: 12.0}
    diameter: 0.8
    drill: 0.4
zones:
  - net: GND
    layers: [F.Cu, B.Cu]
    outline:
      - {x: 1.0, y: 1.0}
      - {x: 59.0, y: 1.0}
      - {x: 59.0, y: 39.0}
      - {x: 1.0, y: 39.0}
```

Load with `design.layout.load_layout_from_yaml(path)` or the compatible
`load_placements_from_yaml(path)` wrapper. Existing flat placement maps remain
valid. Required placement fields are `x`, `y`, and `rotation`; layer defaults
to `TOP`, is case-normalized, and must be `TOP` or `BOTTOM`. Placement extras
are ignored. YAML loading replaces the entire placement map. Copper sections
replace the corresponding layout collection only when present; an explicit
empty list clears it. A structured `zones` section supersedes legacy `pours`.

`overrides` contains instance-specific placements for physical module children.
Each key is the complete flattened refdes, such as `REG1_R1` or
`POWER1_FILTER1_C1`. Its coordinates, rotation, and layer are expressed in the
component's immediate parent-module frame, so the override follows that module
through later parent translation, rotation, and board-side changes. Loading
rejects unknown keys, top-level components, and virtual modules. The KiCad PCB
exporter applies these overrides to footprints; other exporters, analysis, and
geometry queries continue to use the module's ordinary rigid layout. Module
copper is not moved. Overrides are manually authored in this release;
`earthground kicad place` does not create or update them.

Tracks support straight `segment` and three-point `arc` geometry. The layout
sidecar also supports through vias and ordinary copper zones on one or more
layers. Rule areas, holes, curved zone boundaries, and non-through vias are
rejected during IPC capture rather than silently discarded. Zone fill
polygons and KiCad UUIDs are generated data and are not stored.

For a module, place its virtual module refdes in the parent and its physical parts inside the child design layout. Child coordinates are authored in the module's top-view local frame. A bottom-side module instance reflects child positions, rotations, copper, and graphics across the module-local y-axis before applying the module rotation and translation. See the hierarchy reference for transform composition.

## Board configuration

- `outline`: `BoundingBox(x1, y1, x2, y2)`; the KiCad exporter emits a rectangular `Edge.Cuts` item by default.
- `outline_corner_radius`: defaults to `0.0`; a positive value emits four tangent lines and four quarter-circle arcs. It must be finite, non-negative, and strictly less than half the outline's shorter side.
- `layer_count`: defaults to 2; extra layers become internal copper layers.
- `pours`: `PourLayer(net_name, layer)` uses a one-based layer index into the generated copper-layer map and fills the board rectangle.
- `tracks`: `TrackSegment` or `TrackArc`, in root-board coordinates.
- `vias`: `ViaConfig(location, net_name, hole_size, drill_size)`; the net must exist in exported nets.
- `zones`: polygonal `Zone` objects for ordinary copper areas on one or more layers.
- `solder_mask_openings`: standalone `SolderMaskOpening(outline, layer=Layer.TOP)` polygons, independent of components and nets. Use `SolderMaskOpening.rectangle(BoundingBox(x1, y1, x2, y2), layer=Layer.TOP)` for rectangular thermal bump-up areas. Coordinates are local millimeters; module transforms and side flips apply. Export fills `F.Mask` or `B.Mask` only; provide the underlying copper separately. No solder paste is added.
- `fab`: `FabLine` or `FabText` items.

`traces` remains as a compatibility alias for `tracks`.

Layout YAML accepts `solder_mask_openings` entries with an `outline` list of
`{x, y}` points, an optional `layer` (`TOP` or `BOTTOM`), and optional
`stroke_width` (non-negative millimeters, default zero).
The outline closes automatically and must have at least three finite points
and non-zero area. Omitting the section preserves authored openings; `[]`
clears them. Interactive placement captures filled board-level rectangles,
straight-edged polygons, and solid graphical zones on `F.Mask` and `B.Mask`,
including initial Python openings and subsequent additions, moves, resizing,
side changes, and deletions.
Border widths are preserved and vertex order is normalized for stable YAML.
Footprint mask graphics and exported module-owned openings are excluded; module
ownership is tracked by UUID, so moving a module opening does not duplicate it
at the root. Edit module openings in their source layouts. Circles, unfilled
shapes, curved edges, holes, multiple outlines, hatched zones, and dashed borders
report an IPC error instead of silently changing geometry or overwriting the YAML.

## KiCad

Current construction is:

```python
exporter = earthground.exporters.kicad.KicadExporter(design)
exporter.save(output_folder="generated_outputs", overwrite=False)
```

Do not pass the old `positions=` argument shown in some README versions. Populate `design.layout.placement` instead. `save` always writes `<design.name>.kicad_pcb`; ensure the directory exists. When signal-integrity net classes or differential pairs are declared, it also merges `<design.name>.kicad_pro` net classes and updates an Earthground-marked block in `<design.name>.kicad_dru`. Unrelated project settings, manual net classes, and rules outside that marked block are preserved. Despite its name, `overwrite` currently affects the printed verb only, so perform an explicit existence check before calling `save` when preserving files matters.

Net-class geometry is exported from typical values; min/max constraints become generated rules where supported. Differential skew, maximum length/via count, and minimum track angle become rules. Impedance values are emitted as intent/comments, not converted into trace width or gap. Never guess geometry without a board stack-up calculation.

KiCad footprints include hidden metadata properties for MPN, manufacturer, datasheet URL/revision/SHA256, lifecycle, and each `Distributor:<name>` ID. Keep this data on the component so board/BOM consumers receive it.

Constructing with `pcb_path=` loads a board, but inspect the current constructor carefully before relying on update-in-place behavior: state initialization differs from the new-board branch.

Bottom-side export mirrors geometry, swaps F/B layer names, mirrors reference justification, and negates footprint angle. Cover imported and native footprints in tests when changing it. Components with `dnp = True` remain on the board for optional stuffing, but their KiCad footprints receive `dnp`, `exclude_from_bom`, and `exclude_from_pos_files` attributes.

## JLCPCB

`earthground.exporters.jlcpcb.JlcPcb(design).generate_bom(...)` currently writes a placement/position CSV despite the method/filename using “bom”. It flattens module layouts and negates Y. Current code emits `top` for all parts, so do not claim correct bottom-side output without implementing and testing it.

The output directory must exist. DNP filtering and a procurement BOM are not inherent in this path; inspect current exporter behavior for the requested artifact.

## LTspice is unsupported

Do not use or recommend the LTspice exporter for production or analysis. Its implementation is incomplete and non-functional, and `Component.ltspice_model` was removed because nothing consumed it. If a task explicitly asks to repair LTspice support, begin by defining supported output semantics and regression fixtures; do not document the current code path as working.

## Interactive KiCad placement

Repository tools include `earthground kicad place` and `get_kicad_layout`.
These depend on KiCad/IPC and local application state. Read their current CLI
and tests before invocation. Do not launch or modify an interactive KiCad
session merely to answer or diagnose unless the user asks for that workflow.

## Geometry queries and repeatable placement iteration

Use the board-frame resolver rather than reimplementing KiCad rotation or
bottom-side mirroring:

```bash
earthground query design.py --pads CH1_R3,CH1_U1
earthground query design.py --blocks --json
earthground query design.py --airwires
```

Pad output includes center, size, rotation, net, and copper layer. Block output
includes the top-level courtyard union, placement origin and center offset, and
port-connected physical pads. Airwire output is a deterministic Euclidean
minimum-spanning-tree length per board net.

For a normal placement edit loop, prefer:

```bash
earthground place iterate design.py \
  --baseline drc_waivers.yaml --courtyard-gap 0.25
```

This requires explicit placement and `kicad-cli`. It exports, runs JSON DRC,
filters only justified fingerprint waivers, checks courtyard margins, renders
top and bottom, computes total/worst/net-class airwires, and diffs against the
previous state under `.earthground/placement`. Never create a broad waiver from
description text alone: use the exact printed fingerprint, optionally the
footprint reference, and record why the underlying land pattern is acceptable.
