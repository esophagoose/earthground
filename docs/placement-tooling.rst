Placement tooling
=================

Live pad anchors
----------------

Placement and canned copper can be tied to footprint geometry instead of
exported coordinates::

   design.layout.place_beside(monitor, converter, side="below", gap=0.5)
   design.layout.align_pads(monitor.pad(10), shunt.pad(1), axis="x")
   design.layout.track_between(
       shunt.pad(1),
       monitor.pad(10),
       width=0.25,
       layer="F.Cu",
       waypoints=[layout.LayoutPoint(2.0, 4.0)],
   )

``track_between`` resolves its endpoints when the layout is flattened. It
therefore follows component moves, parent-module rotation, and footprint pad
revisions. Both pads must exist at one unambiguous physical location and must
belong to the same connected net.

Geometry queries and airwires
-----------------------------

Use the same board-frame geometry resolver without exporting to KiCad::

   earthground query design.py --pads CH1_R3,CH1_U1
   earthground query design.py --blocks --json
   earthground query design.py --airwires

Pad output includes center, size, rotation, net, and copper layer. Block output
includes the courtyard-union bounding box, placement origin and offset, and
port-connected pad positions. Airwire lengths are deterministic Euclidean
minimum-spanning-tree lengths.

Placement iteration
-------------------

With KiCad's command-line tools on ``PATH``, one command exports the board,
runs DRC, checks courtyard margins, renders both board sides, calculates
airwire lengths, and compares the result with the prior run::

   earthground place iterate design.py \
       --baseline drc_waivers.yaml --courtyard-gap 0.25

A DRC baseline is reviewable YAML. Every entry requires a justification::

   waivers:
     - footprint: U3
       fingerprint: 7b0d31d677f47a9a
       justification: Pad gaps match the reviewed vendor land pattern.

The first unwaived report prints each violation and its fingerprint. State and
top/bottom renders are stored under ``.earthground/placement``.

KiCad module-child overrides
----------------------------

A versioned layout YAML file can override one physical component in a specific
module instance during KiCad PCB export::

   schema_version: 1
   placements:
     REG1: {layer: TOP, x: 25, y: 40, rotation: 90}
   overrides:
     REG1_R1: {layer: TOP, x: 3.5, y: -1, rotation: 0}

The override key is the complete flattened reference designator. Its pose is
in the component's immediate parent-module frame, so it follows later movement,
rotation, and board-side changes of that module. Invalid, top-level, and virtual
component targets are rejected when the YAML loads. Overrides currently affect
only KiCad footprint export, leave module copper unchanged, and must be edited
manually; interactive capture is not yet supported.

Footprint lint
--------------

Lint individual ``.kicad_mod`` files or complete ``.pretty`` trees::

   earthground lint footprints footprints/ --waivers footprint_waivers.yaml

Missing metadata and courtyards, pads outside courtyards, and intrinsic pad
clearance failures are errors. Zero-size pads and missing 3D models are
warnings. In-memory design footprints can opt into the blocking checks with
``design.validate(check_footprint_lint=True)``.
