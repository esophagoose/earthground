# Changelog

All notable changes to Earthground are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.15.0] - 2026-12-11

### Fixed

- Footprint imports reuse the KiCad CLI version across lookups in the same
  process, avoiding repeated subprocess launches.

## [0.14.0] - 2026-10-30

### Added

- Standalone solder mask openings in `layout.solder_mask_openings`, with
  polygon outlines, a rectangle helper, front/back selection, optional border
  widths, layout YAML loading, and hierarchical module transforms.
- KiCad export emits filled mask polygons independently of components, nets,
  copper, and solder paste.
- `earthground kicad place` captures filled mask rectangles, polygons, and
  solid graphical zones, including additions, moves, resizing, side changes,
  and deletions. Capture preserves border widths and excludes footprint and
  module-owned openings from board-level layout YAML.

## [0.13.6] - 2026-10-01

### Fixed

- Components now reject non-`Ratings` values assigned to `abs_max` or
  `recommended` with a contextual error, and reporting APIs defensively
  validate rating metadata before consuming it.

## [0.13.5] - 2026-08-26

### Added

- KiCad export marks DNP footprints as `dnp`, `exclude_from_bom`, and
  `exclude_from_pos_files` while retaining the footprint for optional stuffing.

### Fixed

- Tier 2 resistor-network analysis now treats zero-ohm branches as ideal
  shorts instead of dividing by zero.
- `earthground kicad place` now matches module-owned copper using the same
  canonical hierarchical net names as KiCad export, preventing renamed module
  tracks, vias, and zones from accumulating in the top-level layout sidecar.

## [0.13.4] - 2026-08-25

### Fixed

- E-series value selection now preserves exact preferred values and correctly
  normalizes values below one instead of rounding them up to a power of ten.

## [0.13.3] - 2026-08-20

### Fixed

- String-valued `set_ports()` connections on instantiated modules now follow
  ancestor net renames, preventing hierarchical rails and buses from splitting
  into disconnected scoped nets during KiCad export.

## [0.13.2] - 2026-08-19

### Fixed

- Directional native footprints now include an explicit pin-1 silkscreen
  marker, including TSSOP, QFN, VSSOP, SOT, power transistor, header, and
  connector packages.

## [0.13.1] - 2026-08-18

### Fixed

- Bottom-side module instances now reflect child placements and module-owned
  copper and graphics around the module origin, keeping support parts aligned
  with the same physical footprint pins.

## [0.13.0] - 2026-08-17

### Added

- Native footprints can declare circular non-plated mechanical holes that
  contribute to footprint bounds and export as netless KiCad NPTH pads.

## [0.12.1] - 2026-08-13

### Added

- Board outlines can declare a corner radius and export as tangent `Edge.Cuts`
  lines and arcs, with invalid or degenerate radii rejected before writing.

## [0.12.0] - 2026-08-13

### Added

- Layout YAML can declare instance-specific physical module-child placement
  overrides that compose with their parent hierarchy during KiCad PCB export.

## [0.11.2] - 2026-08-11

### Added

- `earthground kicad place` and layout YAML now preserve a single polygonal
  copper zone assigned to multiple layers.

## [0.11.1] - 2026-08-10

### Fixed

- Hierarchical scope updates now preserve parent-propagated net names when a
  user net name begins with the module prefix, preventing connected module nets
  from splitting during instantiation.
- KiCad export now resolves pad and hierarchical copper names through module
  ports, so valid parent/child net aliases produce one physical board net.

## [0.11.0] - 2026-08-06

### Added

- Live pad anchors with courtyard-aware relative placement, pad alignment, and
  net-checked `track_between` copper that follows hierarchy transforms.
- `earthground query` board-frame pad/block geometry and deterministic MST
  airwire metrics, including JSON output.
- `earthground place iterate` for strict export, KiCad DRC with justified YAML
  waivers, courtyard-margin diffs, two-sided renders, and placement metrics.
- `earthground lint footprints` for footprint metadata, courtyard, pad
  containment, intrinsic-clearance, and 3D-model checks.
- KiCad exports now generate courtyard outlines 0.2 mm outside the bounding
  boxes of Earthground-native footprints while preserving imported KiCad
  courtyards.
- Versioned layout YAML can store straight and arc tracks, through vias, and
  ordinary single-layer copper zones alongside component placements.
- `earthground kicad place` detects supported copper changes through KiCad IPC
  and writes deterministic, regenerable layout snapshots, replacing the
  standalone `place_with_kicad` console command.

### Fixed

- `earthground kicad place` now removes module-owned tracks, vias, and zones
  from board snapshots before updating top-level layout YAML, preventing copper
  duplication on repeated hierarchical placement runs.
- `earthground kicad place` now loads design files through the shared project
  loader, matching other commands for design-class discovery and project-root
  imports.
- Interactive placement boards now hide footprint silkscreen and fabrication
  text so component movement and routing are not obscured by generated labels.

## [0.10.4] - 2026-08-04

### Fixed

- Unnamed connections and circuit helpers now preserve direct child-port net
  names and allocate unique fallback nets instead of silently shorting
  unrelated signals with the same auto-net name.
- ERC driver-contention checks and voltage inference now count same-name output
  pads on one component as one logical driver, while E8 rejects logical pins
  split across multiple flattened nets.

## [0.10.3] - 2026-08-04

### Added

- Tier 1 through Tier 3 electrical intent, analysis contracts, differential
  interfaces, straps, and sourcing provenance across the built-in component
  library.
- Strict library pin-map construction that rejects untyped or ambiguously typed
  pins during component initialization.

### Fixed

- Construction and protocol pin mappings for ATmega, ATtiny, and capacitive
  sensing library parts, including the ATtiny 24-pin VQFN map.

## [0.10.2] - 2026-08-03

### Added

- Project sourcing resolvers and explicit procurement/documentation
  applicability for fabricated features and resolver-selected parts.
- Placement provenance, deterministic fallback layout, identity placements,
  and strict KiCad export that rejects fallback coordinates.
- Conservative DC voltage inference for pull resistors, simple dividers, and
  internally biased pins with explicit supply references.
- Ambient deferral with a recorded engineering reason and typed routing-intent
  verification against net classes and differential-pair declarations.

### Changed

- Unknown lifecycle state now reports `Unknown` instead of `Fail`; strict
  sourcing validation continues to block incomplete evidence.
- Datasheet coverage includes not-applicable parts and resolver evidence.
- Decoupling distance is measured between transformed supply-pad centres rather
  than component origins.
- Electrical, contract, sourcing, strap, and thermal reports expose common
  collection and validity interfaces while retaining compatibility aliases.
- Human-only routing instructions are non-blocking advisories.

### Fixed

- Thermal and electrical analysis now retain fallback placement coordinates
  without treating them as explicit compliance evidence.
- Pull-resistor terminal voltage and unconnected internally pulled pin voltage
  can be resolved when sufficient DC evidence exists.

## [0.10.1] - 2026-08-03

### Fixed

- KiCad export now preserves unnumbered footprint pads without attempting to
  map them to component pins or electrical nets.

## [0.10.0] - 2026-08-03

### Added

- Migration guide for upgrading Earthground 0.5 projects to 0.9 and adopting
  typed electrical intent, component analysis, sourcing, and KiCad rules.
- Generated project configuration now includes a `project.design_class` stub.

### Changed

- Electrical rule checking now resolves rails, external drives, and resistor
  bias across module boundaries.
- Differential-negative open-drain nets require a pull-down to a non-positive
  rail; ordinary open-drain nets continue to require a positive pull-up.
- Decoupling distance checks prefer relevant local support components and keep
  concrete placement evidence when unrelated parts are unplaced.
- KiCad catalog regeneration preserves non-KiCad project configuration.

### Fixed

- Internal digital pull-ups and pull-downs now satisfy floating-input checks.
- Compile and LCSC configuration failures provide actionable configuration and
  project-root path guidance.
- Removed the D-Sub connector import-time invalid escape warning.

## [0.9.1] - 2026-08-03

### Changed

- Simplified TCA9535 address strapping and migrated its generated design to the
  current port and decoupling APIs.
- Tightened conversion between voltage values and canonical power-net names.

### Removed

- Removed the unused `ElectricalBool` and obsolete geometry helpers from
  `earthground.utils`.

## [0.9.0] - 2026-08-01

### Added

- Datasheet provenance coverage and typed component sourcing metadata.
- Lifecycle validation, distributor identifiers, alternates, and unit-safe lead
  times.
- Typed passive ratings with strict constructor arguments.
- Declarative signal-integrity net classes and differential-pair constraints.
- KiCad project and design-rule export for signal-integrity constraints.
- Expanded Earthground skill guidance for typed electrical intent, rule checks,
  straps, required-external contracts, thermal analysis, sourcing, provenance,
  and signal-integrity workflows.

### Changed

- KiCad footprints now include datasheet, lifecycle, and distributor metadata.
- Removed the unused LTspice model field and documented LTspice export as
  unsupported.

## [0.8.1] - 2026-08-01

### Added

- SN65DPHY440SS Tier 2 analysis example.

### Changed

- Moved test and formatting tools out of runtime dependencies.
- Removed abandoned development tools, stale schematic-generation tests, and
  documentation for commands that are not present in the package.
- Removed unused runtime dependencies.

## [0.8.0] - 2026-08-01

### Added

- Tier 2 design analysis with machine-readable and Markdown reports.
- Design contracts for voltage, current, timing, power, and thermal constraints.
- Strap modeling and validation for configurable hardware pins.
- Thermal analysis for components and complete designs.
- `earthground analysis-report` CLI command.
- Documentation and tests for the Tier 2 analysis APIs.

## [0.7.1] - 2026-08-01

### Added

- A bundled Earthground implementation skill covering components, hierarchy,
  layout, export, debugging, and verification workflows.

## [0.7.0] - 2026-07-31

### Added

- Hierarchical `earthground` CLI with project compilation, KiCad export,
  footprint generation and updates, LCSC integration, and skill installation.
- Typed pin hierarchy, electrical ratings, and electrical rule checking.
- Assemblies, connector interfaces, and board-to-board connector support.
- KiCad footprint catalog and populated pads for imported footprints.
- YAML layout import and KiCad IPC placement workflows.
- Rigid modules and optional silkscreen support.

### Changed

- Replaced `kiutils` with `python-kicad` for KiCad parsing and generation.
- Moved footprint placement to native KiCad APIs.
- Encapsulated schematic net registries and strengthened connection validation.
- Improved logging and error messages for invalid connections.
- Changed `SiNumber` internals from floating-point values to `Decimal` values.

### Fixed

- Hierarchical single-connection validation and orphaned design-port nets.
- Net propagation and module net renaming.
- KiCad footprint rotation and reference-designator placement.
- Custom passive packages, footprint registration without silkscreen, and zone
  handling.
- PWM prioritization and non-integer index validation.

## [0.2.0] - 2026-03-29

### Added

- KiCad IPC integration and an accompanying example.
- Initial coding-agent guidelines.

### Fixed

- KiCad IPC startup behavior.

[Unreleased]: https://github.com/esophagoose/earthground/compare/0.10.4...HEAD
[0.10.4]: https://github.com/esophagoose/earthground/compare/0.10.3...HEAD
[0.10.3]: https://github.com/esophagoose/earthground/compare/ade4e8f...HEAD
[0.9.0]: https://github.com/esophagoose/earthground/compare/48614be...d721788
[0.8.1]: https://github.com/esophagoose/earthground/compare/f157003...48614be
[0.8.0]: https://github.com/esophagoose/earthground/compare/08419e9...f157003
[0.7.1]: https://github.com/esophagoose/earthground/compare/1261d84...08419e9
[0.7.0]: https://github.com/esophagoose/earthground/compare/72d8976...1261d84
[0.2.0]: https://github.com/esophagoose/earthground/releases/tag/72d8976
