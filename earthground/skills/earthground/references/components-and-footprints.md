# Components, library parts, and footprints

## Define a fixed component

Follow the nearest library part and use package/datasheet pin numbers exactly:

```python
import earthground.components as cmp
import earthground.footprints.tssop as tssop
import earthground.standard_values as sv
from earthground.ratings import Ratings

class ExampleIc(cmp.Component):
    abs_max = Ratings(vcc=sv.volts(min=sv.UNBOUNDED, max=4.0, source="DS §5.1"))
    recommended = Ratings(vcc=sv.volts(3.0, typ=3.3, max=3.6, source="DS §5.3"))

    def __init__(self):
        super().__init__(refdes_prefix="U")
        self.name = "EXAMPLE_IC"
        self.mpn = "EXAMPLE-123"
        self.manufacturer = "Example Semiconductor"
        self.datasheet = "https://example.invalid/EXAMPLE-123.pdf"
        self.datasheet_revision = "Rev A"
        self.lifecycle = cmp.Lifecycle.ACTIVE
        self.pins = cmp.PinContainer.from_dict(
            {
                1: cmp.PowerPinSpec(
                    name="VCC", role=cmp.PowerRole.INPUT,
                    voltage=sv.volts(3.0, typ=3.3, max=3.6),
                ),
                2: cmp.DigitalPinSpec.bidirectional(
                    name="SDA", drive_style=cmp.DriveStyle.OPEN_DRAIN,
                ),
                3: cmp.DigitalPinSpec.input(name="SCL"),
                4: cmp.PowerPinSpec(name="GND", role=cmp.PowerRole.GROUND),
            },
            self,
        )
        self.footprint = tssop.TSSOP(
            count=4,
            width=tssop.Width.W3_0MM,
            pitch=tssop.Pitch.P0_65MM,
            pad_size=(1.1, 0.4),
        )
```

Confirm the footprint constructor and actual package geometry from source and the datasheet rather than copying this illustrative call. Set `name`, `mpn`, semantic pins, and a pad-compatible footprint. Add aliases or protocol properties only when they reduce repeated and error-prone pin selection.

## Pin mapping

- `PinContainer.from_dict` maps physical indexes to logical-name strings or typed `PinSpec` objects: `{1: "VCC"}`, not `{"VCC": 1}`.
- Use datasheet pin numbers, including exposed-pad indexes when present.
- Footprint pad indexes and component pin indexes must correspond; KiCad export indexes `component.pins[index]` for each pad.
- Do not assume named pins are unique. Use the existing multi-pin convention for repeated ground/supply pins.
- Iteration preserves declaration order, but look up physical pins with `by_index` and semantic pins with `by_name`; order is not a substitute for pin number.
- Expose protocol buses with the shared bus named-tuple type used elsewhere in the repository, not a new lookalike class.

For imported footprints, make the pin-to-pad audit executable:

```python
component_indexes = {str(pin.index) for pin in component.pins}
footprint_indexes = {str(index) for index in component.footprint.pads}
assert not component_indexes - footprint_indexes
```

Review footprint-only mechanical pads separately; shell pads such as `SH` are
not interchangeable with numeric `0`.

Use `DigitalPinSpec`, `AnalogPinSpec`, `PowerPinSpec`, `PassivePinSpec`, and `NoConnectPinSpec` whenever the datasheet supports them. A plain string deliberately creates `UnspecifiedPinSpec`: it is useful during migration, but contributes no ERC evidence. Put component-wide conditions in immutable `Ratings`; canonical keys are lower-case snake case and known keys enforce dimensions. See the electrical-intent reference for modes, thresholds, interfaces, rails, and checks.

## Part behavior

Good abstractions turn datasheet facts into checked intent:

- `gpio(index)` converts a logical GPIO number to vendor bank/pin naming.
- Address/configuration setters validate ranges and wire strap pins.
- `generate_design` adds recommended passives and publishes semantic ports.
- `validate` detects illegal configurations, missing required wiring, or unsupported operating points.

Keep physical part facts on the component and reusable application circuitry in a generated `Design`. Search the relevant library family before choosing which layer owns behavior.

## Passives and SI values

- `Resistor(value, *, tolerance=None, power_rating=None, package_size=None)` accepts numeric or SI strings such as `"4.7k"`.
- `Capacitor(value, voltage, *, tolerance=None, dielectric=None, package_size=None)` always needs the voltage rating.
- `Inductor(value, *, current=None, dcr=None, tolerance=None, package_size=None)` accepts numeric or SI strings.
- Rating arguments must be dimensionally correct `ValueBounds`, for example `sv.ratio(...)`, `sv.watts(...)`, `sv.amps(...)`, and `sv.ohms(...)`. Unknown keyword arguments raise `TypeError`; do not restore permissive `**kwargs` storage.
- Earthground normalizes values through `SiNumber`; compare normalized values in tests rather than input spelling.
- Passives receive a footprint upon addition to a design unless one is already set. Set `package_size` on the part or `default_passive_size` on the design.

Use helpers in `standard_values.py` for E-series selection, ratios, dividers, and bounds rather than hand-rolling rounding. Confirm whether a helper returns `SiNumber`, a tuple, or scalar before composing it.

## Native and imported footprints

Earthground supports:

- Native footprints built from `footprint_types.BaseFootprint`, pad apertures, coordinates, and silk geometry.
- Imported KiCad `.kicad_mod` footprints through `earthground.importers.kicad.KicadFootprint`.

**IMPORTANT**: KiCad footprints are strongly preferred over custom footprints because they are validated already

Native pad aperture support in the KiCad exporter is currently rectangle and circle. Through-hole pads are inferred from an aperture `hole`. Add circular non-plated mechanical holes to `BaseFootprint.holes` with `NonPlatedHole(location, diameter)` (also available as `NPTH`); they export as unnumbered, netless KiCad `np_thru_hole` pads. Imported footprints retain their geometry while pad nets, board side, reference text, and placement are remapped.

KiCad 5/easyeda2kicad files rooted at `(module ...)` are not accepted as modern
footprints. Open and resave them in a current KiCad Footprint Editor. Changing
the root token alone does not convert legacy pad and layer syntax.

When adding a footprint:

1. Check the existing footprint family (`qfn`, `soic`, `sot`, `tssop`, headers, passives).
2. Validate allowed pin counts/dimensions and units.
3. Ensure every numbered footprint pad has a matching component pin.
4. Test bounding box, pad geometry/count, rotation, and bottom-side behavior where relevant.
5. Add or reuse manufacturer-specific footprints only when the generic geometry cannot express the package correctly.

Run footprint hygiene checks on new or converted KiCad assets:

```bash
earthground lint footprints path/to/library.pretty \
  --house-clearance 0.2 --waivers footprint_waivers.yaml
```

Missing `name`/`description`, missing courtyard, pads outside the courtyard,
and intrinsic pad clearance below the house minimum are errors. Zero-size pads,
a courtyard smaller than the pad bounds, and a missing 3D model are warnings.
Clearance waivers use the exact reported fingerprint and require a non-empty
justification that records the reviewed vendor land pattern. Do not waive a
whole converted-footprint family by message substring.

For in-memory native/imported footprints, opt into the blocking subset with
`design.validate(check_footprint_lint=True)`. Native footprints use the same
0.2 mm pad-bounds courtyard that the exporter emits; imported footprints must
carry actual `F.CrtYd` or `B.CrtYd` geometry.

## Library hygiene

- Use absolute `earthground.*` imports.
- Keep package `__init__.py` imports consistent with the existing family.
- Do not copy stale examples that import `common`, top-level `library`, or `earthground.library.headers`.
- Use positive/negative rail naming `P<voltage>` or `N<voltage>` with `V` as decimal, for example `P5V0`, `P3V3`, `N1V2`.
- Test the library import sweep after adding a module: `uv run pytest tests/test_library_imports.py`.
- Run `earthground lint footprints` for new or changed `.kicad_mod` assets and
  review every clearance waiver justification.
- Store `lead_time` only as `sv.weeks(...)`; legacy floats and strings are intentionally unsupported and should be migrated.
- Set `lifecycle` with `cmp.Lifecycle`, plus `manufacturer`, `description`, `datasheet`, optional `datasheet_revision`/`datasheet_sha256`, `alternates`, and `distributor_ids` when known. Do not invent metadata merely to satisfy sourcing validation.
