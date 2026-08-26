import math

import pytest
from pykicad import FootprintBuilder
from pykicad.models.base import Point
import pykicad.models.pcb as pcb

import earthground.components as cmp
import earthground.exporters.kicad as kicad
import earthground.footprint_types as ft
import earthground.footprints.passives as pfp
import earthground.layout as layout_lib
from earthground.importers.kicad import KicadFootprint
from earthground.schematic import Design


def _property(footprint: pcb.Footprint, name: str) -> pcb.Property:
    return next(item for item in footprint.property if item.name == name)


def _text_items(footprint: pcb.Footprint) -> list[pcb.Property | pcb.FpText]:
    return list(FootprintBuilder(footprint).iter_text())


def _is_hidden(item: pcb.Property | pcb.FpText) -> bool:
    if isinstance(item, pcb.Property):
        return bool(item.hide)
    return bool(item.effects and item.effects.hide)


def test_parse_footprint():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    design.add_component(component)
    design.join_net(component.pins[1], "NET_A")
    design.join_net(component.pins[2], "NET_B")
    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert isinstance(footprint, pcb.Footprint)
    assert footprint.name == "RES_100Ω"
    assert _property(footprint, "MPN").value == ""
    assert _property(footprint, "Lifecycle").value == "Unknown"
    assert footprint.pads[0].number == "1"
    assert footprint.pads[0].net.name == "NET_A"
    assert footprint.pads[1].net.name == "NET_B"


def test_parse_footprint_marks_dnp_for_bom_and_position_exclusion():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    component.dnp = True
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert footprint.attr == [
        "exclude_from_pos_files",
        "exclude_from_bom",
        "dnp",
    ]


def test_parse_imported_dnp_footprint_preserves_existing_attributes():
    design = Design("TEST")
    component = cmp.Component("U")
    component.name = "ImportedDnp"
    component.footprint = KicadFootprint(
        "Test",
        "ImportedDnp",
        """
        (footprint "ImportedDnp"
          (version 20240108)
          (generator "test")
          (layer "F.Cu")
          (attr smd))
        """.strip(),
    )
    component.dnp = True
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert footprint.attr == [
        "smd",
        "exclude_from_pos_files",
        "exclude_from_bom",
        "dnp",
    ]


def test_parse_native_footprint_adds_courtyard_from_bounding_box():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    bbox = component.footprint.get_bbox()
    courtyard = [item for item in footprint.fp_line if item.layer == "F.CrtYd"]
    assert len(courtyard) == 4
    assert {
        (line.start.x, line.start.y, line.end.x, line.end.y) for line in courtyard
    } == {
        (bbox.x1 - 0.2, bbox.y1 - 0.2, bbox.x2 + 0.2, bbox.y1 - 0.2),
        (bbox.x2 + 0.2, bbox.y1 - 0.2, bbox.x2 + 0.2, bbox.y2 + 0.2),
        (bbox.x2 + 0.2, bbox.y2 + 0.2, bbox.x1 - 0.2, bbox.y2 + 0.2),
        (bbox.x1 - 0.2, bbox.y2 + 0.2, bbox.x1 - 0.2, bbox.y1 - 0.2),
    }
    assert all(line.stroke.width == 0.05 for line in courtyard)


def test_parse_native_footprint_exports_non_plated_holes_without_nets():
    design = Design("TEST")
    component = cmp.Component("H")
    component.name = "ToolingHole"
    component.footprint = ft.BaseFootprint()
    component.footprint.name = "ToolingHole_1.5mm"
    component.footprint.description = "1.5 mm non-plated tooling hole"
    component.footprint.holes.append(ft.NPTH(location=[3, -2], diameter=1.5))
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert len(footprint.pads) == 1
    hole = footprint.pads[0]
    assert hole.number == ""
    assert hole.pad_type == "np_thru_hole"
    assert hole.shape == "circle"
    assert hole.at == pcb.Position(x=3, y=-2, angle=0)
    assert hole.size == pcb.Size(width=1.5, height=1.5)
    assert hole.drill == pcb.PadDrill(diameter=1.5)
    assert hole.layers == ["*.Cu", "*.Mask"]
    assert hole.net is None


def test_parse_native_footprint_rejects_invalid_non_plated_hole_diameter():
    design = Design("TEST")
    component = cmp.Component("H")
    component.name = "ToolingHole"
    component.footprint = ft.BaseFootprint()
    component.footprint.name = "InvalidHole"
    component.footprint.holes.append(ft.NPTH(location=[0, 0], diameter=0))
    design.add_component(component)

    with pytest.raises(ValueError, match="NPTH diameter must be a positive"):
        kicad.KicadExporter(design).parse_footprint(design, component)


def test_parse_imported_kicad_footprint_does_not_add_courtyard():
    design = Design("TEST")
    component = cmp.Component("U")
    component.footprint = KicadFootprint(
        "Test",
        "Imported",
        """
        (footprint "Imported"
          (version 20240108)
          (generator "test")
          (layer "F.Cu")
          (fp_text reference "REF**" (at 0 1 0) (layer "F.SilkS")
            (effects (font (size 1 1) (thickness 0.15))))
        )
        """.strip(),
    )
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert not [item for item in footprint.fp_line if item.layer.endswith(".CrtYd")]


def test_strict_export_rejects_fallback_placement():
    design = Design("STRICT")
    design.add_component(cmp.Resistor("1k"))

    with pytest.raises(ValueError, match="explicit placement for: R1"):
        kicad.KicadExporter(design, strict_placement=True).convert_to_kicad(design)

    design.layout.placement["R1"] = layout_lib.Placement.identity()
    kicad.KicadExporter(design, strict_placement=True).convert_to_kicad(design)


def test_kicad_export_applies_module_child_override_without_changing_flatten():
    module = Design("Child", "CH")
    module.add_component(cmp.Resistor("1k"))
    module.layout.placement["R1"] = layout_lib.Placement(layout_lib.Position(1, 2, 0))
    design = Design("Parent")
    design.add_module(module)
    sibling_module = Design("Child", "CH")
    sibling_module.add_component(cmp.Resistor("1k"))
    sibling_module.layout.placement["R1"] = layout_lib.Placement(
        layout_lib.Position(1, 2, 0)
    )
    design.add_module(sibling_module)
    design.layout.placement["CH1"] = layout_lib.Placement(
        layout_lib.Position(10, 20, 90)
    )
    design.layout.placement["CH2"] = layout_lib.Placement(
        layout_lib.Position(30, 40, 0)
    )
    design.layout.placement_overrides["CH1_R1"] = layout_lib.Placement(
        layout_lib.Position(3, 4, 180),
        layer=layout_lib.Layer.BOTTOM,
    )

    ordinary = design.layout.flatten()["CH1_R1"][0]
    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)
    footprint = next(
        item for item in exporter.board.footprint if kicad.get_index(item) == "CH1_R1"
    )
    sibling_footprint = next(
        item for item in exporter.board.footprint if kicad.get_index(item) == "CH2_R1"
    )

    assert ordinary.component == layout_lib.Position(8, 21, 90)
    assert ordinary.layer is layout_lib.Layer.TOP
    assert footprint.at.x == pytest.approx(6)
    assert footprint.at.y == pytest.approx(23)
    assert footprint.at.angle % 360 == pytest.approx(90)
    assert footprint.layer == "B.Cu"
    assert sibling_footprint.at.x == pytest.approx(31)
    assert sibling_footprint.at.y == pytest.approx(42)
    assert sibling_footprint.layer == "F.Cu"


def test_kicad_export_composes_nested_override_with_immediate_parent_frame():
    inner = Design("Inner", "IN")
    inner.add_component(cmp.Resistor("1k"))
    middle = Design("Middle", "MID")
    middle.add_module(inner)
    middle.layout.placement["IN1"] = layout_lib.Placement(
        layout_lib.Position(2, 3, 90),
        layer=layout_lib.Layer.BOTTOM,
    )
    design = Design("Parent")
    design.add_module(middle)
    design.layout.placement["MID1"] = layout_lib.Placement(
        layout_lib.Position(10, 20, 90),
        layer=layout_lib.Layer.BOTTOM,
    )
    design.layout.placement_overrides["MID1_IN1_R1"] = layout_lib.Placement(
        layout_lib.Position(4, 5, 180),
        layer=layout_lib.Layer.BOTTOM,
    )

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)
    footprint = next(
        item
        for item in exporter.board.footprint
        if kicad.get_index(item) == "MID1_IN1_R1"
    )

    assert footprint.at.x == pytest.approx(11)
    assert footprint.at.y == pytest.approx(23)
    assert footprint.at.angle % 360 == pytest.approx(180)
    assert footprint.layer == "B.Cu"


def test_strict_kicad_export_treats_loaded_child_override_as_explicit(tmp_path):
    module = Design("Child", "CH")
    module.add_component(cmp.Resistor("1k"))
    design = Design("Parent")
    design.add_module(module)
    yaml_path = tmp_path / "layout.yaml"
    yaml_path.write_text(
        """
schema_version: 1
placements:
  CH1: {x: 0, y: 0, rotation: 0}
overrides:
  CH1_R1: {x: 3, y: 4, rotation: 0}
""".lstrip()
    )
    design.layout.load_layout_from_yaml(yaml_path)

    kicad.KicadExporter(design, strict_placement=True).convert_to_kicad(design)


def test_parse_footprint_exports_provenance_and_distributor_metadata():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    component.datasheet = "https://example.test/resistor.pdf"
    component.datasheet_revision = "Rev C"
    component.datasheet_sha256 = "abc123"
    component.lifecycle = cmp.Lifecycle.ACTIVE
    component.distributor_ids["lcsc"] = "C123"
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(design, component)

    assert _property(footprint, "Datasheet").value == component.datasheet
    assert _property(footprint, "Datasheet Revision").value == "Rev C"
    assert _property(footprint, "Datasheet SHA256").value == "abc123"
    assert _property(footprint, "Lifecycle").value == "Active"
    assert _property(footprint, "Distributor:lcsc").value == "C123"


def test_parse_footprint_can_skip_silkscreen_text():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(
        design,
        component,
        add_silkscreen_text=False,
    )

    text_items = _text_items(footprint)
    silk_text = [item for item in text_items if item.layer.endswith(".SilkS")]
    fab_text = [item for item in text_items if item.layer.endswith(".Fab")]
    assert silk_text
    assert all(_is_hidden(item) for item in silk_text)
    assert any(not _is_hidden(item) for item in fab_text)


def test_hidden_imported_reference_text_still_gets_component_refdes():
    design = Design("TEST")
    component = cmp.Component("U")
    component.name = "Imported"
    component.footprint = KicadFootprint(
        "Test",
        "Imported",
        """
        (footprint "Imported"
          (version 20240108)
          (generator "test")
          (layer "F.Cu")
          (fp_text reference "REF**" (at 0 1 0) (layer "F.SilkS")
            (effects (font (size 1 1) (thickness 0.15))))
          (fp_text value "Imported" (at 0 -1 0) (layer "F.Fab")
            (effects (font (size 1 1) (thickness 0.15))))
        )
        """.strip(),
    )
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(
        "U99",
        component,
        schematic=design,
        add_silkscreen_text=False,
    )
    reference = kicad.get_index_fptext(footprint)

    assert reference.value == "U99"
    assert reference.layer == "F.SilkS"
    assert _is_hidden(reference)


def test_parse_footprint_can_skip_fab_text():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    design.add_component(component)

    footprint = kicad.KicadExporter(design).parse_footprint(
        design,
        component,
        add_fab_text=False,
    )

    text_items = _text_items(footprint)
    silk_text = [item for item in text_items if item.layer.endswith(".SilkS")]
    fab_text = [item for item in text_items if item.layer.endswith(".Fab")]
    assert any(not _is_hidden(item) for item in silk_text)
    assert fab_text
    assert all(_is_hidden(item) for item in fab_text)


def test_exporter_text_flags_apply_to_converted_footprints():
    design = Design("TEST")
    component = cmp.Resistor(100)
    component.footprint = pfp.PassiveSmd(pfp.PassivePackage.R0805)
    design.add_component(component)

    exporter = kicad.KicadExporter(
        design,
        add_silkscreen_text=False,
        add_fab_text=False,
    )
    exporter.convert_to_kicad(design)

    text_items = [
        item
        for footprint in exporter.board.footprint
        for item in _text_items(footprint)
    ]
    assert all(
        _is_hidden(item)
        for item in text_items
        if item.layer.endswith((".SilkS", ".Fab"))
    )


def test_draw_fab_lines_adds_board_graphics_on_fab_layer():
    design = Design("TEST")
    design.layout.fab.append(
        layout_lib.FabLine(
            start=layout_lib.Position(x=1, y=2, angle=0),
            end=layout_lib.Position(x=3, y=4, angle=0),
        )
    )

    exporter = kicad.KicadExporter(design)
    exporter.draw_fab_lines()

    fab_line = exporter.board.graphic_item[0]
    assert fab_line.layer == "F.Fab"
    assert fab_line.start == Point(x=1, y=2)
    assert fab_line.end == Point(x=3, y=4)


def test_draw_board_outline_preserves_default_rectangle():
    design = Design("TEST")
    design.layout.outline = layout_lib.BoundingBox(x1=1, y1=2, x2=11, y2=22)

    exporter = kicad.KicadExporter(design)
    exporter.draw_board_outline()

    assert design.layout.outline_corner_radius == 0.0
    assert len(exporter.board.graphic_item) == 1
    outline = exporter.board.graphic_item[0]
    assert isinstance(outline, pcb.GraphicRect)
    assert outline.start == Point(x=1, y=2)
    assert outline.end == Point(x=11, y=22)
    assert outline.layer == "Edge.Cuts"
    assert outline.stroke.width == 0.05


def test_draw_board_outline_adds_tangent_lines_and_arcs():
    design = Design("TEST")
    design.layout.outline = layout_lib.BoundingBox(x1=0, y1=0, x2=20, y2=10)
    design.layout.outline_corner_radius = 2

    exporter = kicad.KicadExporter(design)
    exporter.draw_board_outline()

    diagonal = 2 / math.sqrt(2)
    expected = [
        (pcb.GraphicLine, Point(x=2, y=0), None, Point(x=18, y=0)),
        (
            pcb.GraphicArc,
            Point(x=18, y=0),
            Point(x=18 + diagonal, y=2 - diagonal),
            Point(x=20, y=2),
        ),
        (pcb.GraphicLine, Point(x=20, y=2), None, Point(x=20, y=8)),
        (
            pcb.GraphicArc,
            Point(x=20, y=8),
            Point(x=18 + diagonal, y=8 + diagonal),
            Point(x=18, y=10),
        ),
        (pcb.GraphicLine, Point(x=18, y=10), None, Point(x=2, y=10)),
        (
            pcb.GraphicArc,
            Point(x=2, y=10),
            Point(x=2 - diagonal, y=8 + diagonal),
            Point(x=0, y=8),
        ),
        (pcb.GraphicLine, Point(x=0, y=8), None, Point(x=0, y=2)),
        (
            pcb.GraphicArc,
            Point(x=0, y=2),
            Point(x=2 - diagonal, y=2 - diagonal),
            Point(x=2, y=0),
        ),
    ]
    assert len(exporter.board.graphic_item) == len(expected)
    for item, (expected_type, start, mid, end) in zip(
        exporter.board.graphic_item, expected
    ):
        assert isinstance(item, expected_type)
        assert item.start == start
        assert item.end == end
        if mid is not None:
            assert item.mid == mid
        assert item.layer == "Edge.Cuts"
        assert item.stroke.width == 0.05


@pytest.mark.parametrize("radius", [True, "2", float("nan"), float("inf")])
def test_draw_board_outline_rejects_non_finite_numeric_radius(radius):
    design = Design("TEST")
    design.layout.outline_corner_radius = radius

    with pytest.raises(ValueError, match="finite number"):
        kicad.KicadExporter(design).draw_board_outline()


def test_draw_board_outline_rejects_negative_radius():
    design = Design("TEST")
    design.layout.outline_corner_radius = -0.1

    with pytest.raises(ValueError, match="non-negative"):
        kicad.KicadExporter(design).draw_board_outline()


@pytest.mark.parametrize("radius", [5, 5.1])
def test_draw_board_outline_rejects_radius_at_or_above_half_shorter_side(radius):
    design = Design("TEST")
    design.layout.outline = layout_lib.BoundingBox(x1=0, y1=0, x2=20, y2=10)
    design.layout.outline_corner_radius = radius

    with pytest.raises(ValueError, match="must be less than 5.0"):
        kicad.KicadExporter(design).draw_board_outline()


def test_draw_board_outline_rejects_positive_radius_for_degenerate_outline():
    design = Design("TEST")
    design.layout.outline_corner_radius = 1

    with pytest.raises(ValueError, match="positive width and height"):
        kicad.KicadExporter(design).draw_board_outline()


def test_draw_fab_text_adds_board_text_on_fab_layer():
    design = Design("TEST")
    design.layout.fab.append(
        layout_lib.FabText(
            text="FAB NOTE",
            position=layout_lib.Position(x=5, y=6, angle=90),
            height=1.5,
            width=1.2,
            thickness=0.2,
        )
    )

    exporter = kicad.KicadExporter(design)
    exporter.draw_fab_lines()

    fab_text = exporter.board.graphic_item[0]
    assert fab_text.layer == "F.Fab"
    assert fab_text.text == "FAB NOTE"
    assert fab_text.at == pcb.Position(x=5, y=6, angle=90)
    assert fab_text.effects.font.size.height == 1.5
    assert fab_text.effects.font.size.width == 1.2
    assert fab_text.effects.font.thickness == 0.2


def test_module_graphics_are_transformed_and_flipped():
    parent = Design("Parent")
    module = Design("Graphics", "GR")
    module.layout.silk.append(
        layout_lib.SilkLine(
            start=layout_lib.Position(x=1, y=2, angle=0),
            end=layout_lib.Position(x=3, y=2, angle=0),
        )
    )
    module.layout.fab.append(
        layout_lib.FabLine(
            start=layout_lib.Position(x=1, y=0, angle=0),
            end=layout_lib.Position(x=1, y=2, angle=0),
        )
    )
    parent.add_module(module)
    parent.layout.placement["GR1"] = layout_lib.Placement(
        position=layout_lib.Position(x=10, y=20, angle=90),
        layer=layout_lib.Layer.BOTTOM,
    )

    exporter = kicad.KicadExporter(parent)
    exporter.draw_silkscreen_lines()
    exporter.draw_fab_lines()

    silk_line = exporter.board.graphic_item[0]
    fab_line = exporter.board.graphic_item[1]
    assert silk_line.layer == "B.SilkS"
    assert silk_line.start == Point(x=8, y=19)
    assert silk_line.end == Point(x=8, y=17)
    assert fab_line.layer == "B.Fab"
    assert fab_line.start == Point(x=10, y=19)
    assert fab_line.end == Point(x=8, y=19)


def test_add_pour_sets_zone_net_name():
    design = Design("TEST")
    design.layout.outline = layout_lib.BoundingBox(x1=0, y1=0, x2=10, y2=20)
    design.layout.pours.append(layout_lib.PourLayer(net_name="GND", layer=2))

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)

    zone = exporter.board.zone[0]
    assert zone.net == "GND"
    assert exporter.builder.ensure_net("GND").name == "GND"
    assert zone.layer == "B.Cu"


def test_exporter_adds_tracks_arcs_and_polygonal_zones():
    design = Design("TEST")
    design.layout.tracks.extend(
        [
            layout_lib.TrackSegment(
                start=layout_lib.LayoutPoint(1, 2),
                end=layout_lib.LayoutPoint(3, 4),
                width=0.25,
                layer="F.Cu",
                net_name="GND",
            ),
            layout_lib.TrackArc(
                start=layout_lib.LayoutPoint(3, 4),
                mid=layout_lib.LayoutPoint(4, 5),
                end=layout_lib.LayoutPoint(5, 4),
                width=0.15,
                layer="B.Cu",
                net_name="SIG",
                locked=True,
            ),
        ]
    )
    design.layout.zones.append(
        layout_lib.Zone(
            net_name="GND",
            layers=("B.Cu",),
            outline=(
                layout_lib.LayoutPoint(0, 0),
                layout_lib.LayoutPoint(10, 0),
                layout_lib.LayoutPoint(10, 10),
                layout_lib.LayoutPoint(0, 10),
            ),
            name="Ground plane",
            priority=2,
            locked=True,
        )
    )

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)

    assert isinstance(exporter.board.track[0], pcb.Segment)
    assert exporter.board.track[0].net == "GND"
    assert exporter.board.track[0].width == 0.25
    assert isinstance(exporter.board.track[1], pcb.Arc)
    assert exporter.board.track[1].mid == Point(x=4, y=5)
    assert exporter.board.track[1].locked is True
    zone = exporter.board.zone[0]
    assert zone.net == "GND"
    assert zone.layer == "B.Cu"
    assert zone.name == "Ground plane"
    assert zone.priority == 2
    assert zone.locked is True


def test_exporter_flattens_module_copper_with_placement_and_net_scope():
    module = Design("Routing module", "RT")
    module.add_net("SIG")
    module.layout.tracks.extend(
        [
            layout_lib.TrackSegment(
                start=layout_lib.LayoutPoint(1, 2),
                end=layout_lib.LayoutPoint(3, 4),
                width=0.25,
                layer="F.Cu",
                net_name="SIG",
            ),
            layout_lib.TrackArc(
                start=layout_lib.LayoutPoint(3, 4),
                mid=layout_lib.LayoutPoint(4, 5),
                end=layout_lib.LayoutPoint(5, 4),
                width=0.2,
                layer="B.Cu",
                net_name="SIG",
            ),
        ]
    )
    module.layout.vias.append(
        layout_lib.ViaConfig(
            location=layout_lib.Position(2, 3, 0),
            net_name="SIG",
            hole_size=0.6,
            drill_size=0.3,
        )
    )
    module.layout.zones.append(
        layout_lib.Zone(
            net_name="SIG",
            layers=("F.Cu",),
            outline=(
                layout_lib.LayoutPoint(0, 0),
                layout_lib.LayoutPoint(2, 0),
                layout_lib.LayoutPoint(0, 2),
            ),
        )
    )
    module.layout.pours.append(layout_lib.PourLayer(net_name="SIG", layer=1))

    design = Design("TEST")
    design.add_module(module)
    design.layout.outline = layout_lib.BoundingBox(x1=0, y1=0, x2=30, y2=40)
    design.layout.placement["RT1"] = layout_lib.Placement(
        position=layout_lib.Position(10, 20, 90),
        layer=layout_lib.Layer.BOTTOM,
    )

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)

    segment, arc = exporter.board.track[:2]
    assert segment.start == Point(x=8, y=19)
    assert segment.end == Point(x=6, y=17)
    assert segment.layer == "B.Cu"
    assert segment.net == "RT1_SIG"
    assert arc.mid == Point(x=5, y=16)
    assert arc.layer == "F.Cu"
    assert arc.net == "RT1_SIG"
    via = next(item for item in exporter.board.track if isinstance(item, pcb.TrackVia))
    assert via.at == pcb.Position(x=7, y=18)
    assert via.net == "RT1_SIG"
    pour, zone = exporter.board.zone
    assert pour.layer == "B.Cu"
    assert pour.net == "RT1_SIG"
    assert zone.layer == "B.Cu"
    assert zone.net == "RT1_SIG"
    assert zone.polygon == [
        Point(x=10, y=20),
        Point(x=10, y=18),
        Point(x=8, y=20),
    ]


def test_exporter_keeps_same_prefix_parent_and_child_pads_connected():
    child = Design("Child", "PD", ports=["OUT"])
    child_resistor = child.add_component(cmp.Resistor("1k"))
    child.connect([child_resistor.pins[1], child.port["OUT"]], "OUT")
    child.connect([child_resistor.pins[2]], "GND")

    parent = Design("Parent", "PD")
    child = parent.add_module(child)
    parent.connect([child.port["OUT"]], "PD_GATE_DRV")
    parent_resistor = parent.add_component(cmp.Resistor("100k"))
    parent.connect([parent_resistor.pins[1], child.port["OUT"]])
    parent.connect([parent_resistor.pins[2]], "GND")

    board = Design("Board", "BRD")
    board.add_module(parent)
    exporter = kicad.KicadExporter(board)
    exporter.convert_to_kicad(board)

    footprints = {kicad.get_index(item): item for item in exporter.board.footprint}
    assert footprints["PD1_PD1_R1"].pads[0].net.name == "PD1_GATE_DRV"
    assert footprints["PD1_R1"].pads[0].net.name == "PD1_GATE_DRV"
    assert "PD1_PD1_GATE_DRV" not in {item.name for item in exporter.board.net}


def test_exporter_keeps_set_ports_ancestor_renamed_net_connected():
    leaf = Design("Leaf", "LEAF", ports=["VOUT", "GND"])
    leaf_resistor = leaf.add_component(cmp.Resistor("1k"))
    leaf.connect([leaf_resistor.pins[1], leaf.port["VOUT"]], "VOUT")
    leaf.connect([leaf_resistor.pins[2], leaf.port["GND"]], "GND")

    board = Design("Board", "BRD", ports=["P5V0", "GND"])
    child = board.add_module(leaf)
    child.set_ports({"VOUT": "P5V0", "GND": "GND"})

    top = Design("Top", "TOP")
    board = top.add_module(board)
    board.set_ports({"P5V0": "P5V0_FC", "GND": "GND"})
    load = top.add_component(cmp.Resistor("10k"))
    top.connect([load.pins[1]], "P5V0_FC")
    top.connect([load.pins[2]], "GND")

    exporter = kicad.KicadExporter(top)
    exporter.convert_to_kicad(top)

    footprints = {kicad.get_index(item): item for item in exporter.board.footprint}
    assert footprints["BRD1_LEAF1_R1"].pads[0].net.name == "P5V0_FC"
    assert footprints["R1"].pads[0].net.name == "P5V0_FC"
    assert "BRD1_LEAF1_P5V0" not in {item.name for item in exporter.board.net}


def test_exporter_resolves_sibling_local_net_aliases_for_pads_and_copper():
    design = Design("Alias board", "TOP")
    design.layout.outline = layout_lib.BoundingBox(x1=0, y1=0, x2=30, y2=40)
    left = design.add_module(Design("Alias module", "AL", ports=["OUT"]))
    right = design.add_module(Design("Alias module", "AL", ports=["OUT"]))
    design.connect([left.port["OUT"]], "LEFT_OUT")
    design.connect([right.port["OUT"]], "RIGHT_OUT")

    for module in (left, right):
        resistor = module.add_component(cmp.Resistor("1k"))
        module.connect([resistor.pins[1], module.port["OUT"]], "LOCAL_OUT")
        module.connect([resistor.pins[2]], "GND")
        module.layout.tracks.append(
            layout_lib.TrackSegment(
                start=layout_lib.LayoutPoint(0, 0),
                end=layout_lib.LayoutPoint(1, 0),
                width=0.25,
                layer="F.Cu",
                net_name="LOCAL_OUT",
            )
        )
        module.layout.vias.append(
            layout_lib.ViaConfig(
                location=layout_lib.Position(0.5, 0, 0),
                net_name="LOCAL_OUT",
                hole_size=0.6,
                drill_size=0.3,
            )
        )
        module.layout.zones.append(
            layout_lib.Zone(
                net_name="LOCAL_OUT",
                layers=("F.Cu",),
                outline=(
                    layout_lib.LayoutPoint(0, 0),
                    layout_lib.LayoutPoint(1, 0),
                    layout_lib.LayoutPoint(0, 1),
                ),
            )
        )
        module.layout.pours.append(layout_lib.PourLayer(net_name="LOCAL_OUT", layer=1))

    bridge = design.add_component(cmp.Resistor("1k"))
    design.connect([bridge.pins[1]], "LEFT_OUT")
    design.connect([bridge.pins[2]], "RIGHT_OUT")

    assert left.pin_to_net[left.port["OUT"]].name == "LOCAL_OUT"
    assert right.pin_to_net[right.port["OUT"]].name == "LOCAL_OUT"

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)

    footprints = {kicad.get_index(item): item for item in exporter.board.footprint}
    assert footprints["AL1_R1"].pads[0].net.name == "LEFT_OUT"
    assert footprints["AL2_R1"].pads[0].net.name == "RIGHT_OUT"
    assert footprints["R1"].pads[0].net.name == "LEFT_OUT"
    assert footprints["R1"].pads[1].net.name == "RIGHT_OUT"

    segments = [item for item in exporter.board.track if isinstance(item, pcb.Segment)]
    vias = [item for item in exporter.board.track if isinstance(item, pcb.TrackVia)]
    assert sorted(item.net for item in segments) == ["LEFT_OUT", "RIGHT_OUT"]
    assert sorted(item.net for item in vias) == ["LEFT_OUT", "RIGHT_OUT"]
    assert sorted(item.net for item in exporter.board.zone) == [
        "LEFT_OUT",
        "LEFT_OUT",
        "RIGHT_OUT",
        "RIGHT_OUT",
    ]
    assert "LOCAL_OUT" not in {item.name for item in exporter.board.net}


def test_exporter_rejects_track_on_unavailable_copper_layer():
    design = Design("TEST")
    design.layout.tracks.append(
        layout_lib.TrackSegment(
            start=layout_lib.LayoutPoint(1, 2),
            end=layout_lib.LayoutPoint(3, 4),
            width=0.25,
            layer="In1.Cu",
            net_name="GND",
        )
    )

    with pytest.raises(ValueError, match="In1.Cu.*not available"):
        kicad.KicadExporter(design).convert_to_kicad(design)


def test_layout_net_references_reject_non_string_names():
    design = Design("TEST")
    component = design.add_component(cmp.Component())
    pin = cmp.Pin("CB", 1, component)

    with pytest.raises(TypeError, match="PourLayer.*net_name.*str.*Pin"):
        layout_lib.PourLayer(net_name=pin, layer=1)
    with pytest.raises(TypeError, match="ViaConfig.*net_name.*str.*Pin"):
        layout_lib.ViaConfig(
            location=layout_lib.Position(0, 0, 0),
            net_name=pin,
            hole_size=0.6,
            drill_size=0.3,
        )


def test_layout_net_references_preserve_named_tuple_behavior():
    position = layout_lib.Position(1, 2, 0)
    via = layout_lib.ViaConfig(position, "GND", 0.6, 0.3)
    pour = layout_lib.PourLayer("GND", 1)

    assert tuple(via) == (position, "GND", 0.6, 0.3)
    assert tuple(pour) == ("GND", 1)
    assert via[1] == "GND"
    assert pour[0] == "GND"
    assert pour._replace(layer=2) == layout_lib.PourLayer("GND", 2)

    with pytest.raises(TypeError, match="PourLayer.*net_name.*str.*object"):
        pour._replace(net_name=object())
    with pytest.raises(TypeError, match="ViaConfig.*net_name.*str.*object"):
        layout_lib.ViaConfig._make((position, object(), 0.6, 0.3))


def test_kicad_export_keeps_module_port_connected_resistors_on_parent_net():
    module = Design("LS", "LS", ports=["SIG", "GND"])
    module.add_series_res(module.port["SIG"], "10k", module.port["GND"])
    pulldown = module.add_component(cmp.Resistor("4.7k"))
    module.connect([pulldown.pins[1], module.port["SIG"]], "SIG")
    module.connect([pulldown.pins[2], module.port["GND"]], "GND")

    design = Design("TEST")
    level_shifter = design.add_module(module)
    design.join_net(level_shifter.port["SIG"], "SIG_0")
    design.join_net(level_shifter.port["GND"], "GND")

    exporter = kicad.KicadExporter(design)
    exporter.convert_to_kicad(design)

    pad_nets_by_reference = {
        kicad.get_index(footprint): [
            pad.net.name if pad.net else None for pad in footprint.pads
        ]
        for footprint in exporter.board.footprint
    }
    assert pad_nets_by_reference["LS1_R1"][0] == "SIG_0"
    assert pad_nets_by_reference["LS1_R2"][0] == "SIG_0"
