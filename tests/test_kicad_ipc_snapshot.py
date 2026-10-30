from types import SimpleNamespace

import pytest
from kipy.board_types import (
    BoardCircle,
    BoardPolygon,
    BoardRectangle,
    FootprintInstance,
    Zone,
)
from kipy.proto.board.board_types_pb2 import BoardLayer, ZoneFillMode, ZoneType
from kipy.proto.common.types.enums_pb2 import StrokeLineStyle
from kipy.geometry import (
    ArcStartMidEnd,
    PolyLine,
    PolyLineNode,
    PolygonWithHoles,
    Vector2,
)

import earthground.layout as layout_lib
from earthground.ipc.kicad_ipc import KicadIpc


def _net(name):
    return SimpleNamespace(name=name)


def test_ipc_converts_straight_and_arc_tracks_to_layout_geometry():
    segment = SimpleNamespace(
        start=Vector2.from_xy_mm(1, 2),
        end=Vector2.from_xy_mm(3, 4),
        width=250_000,
        layer=BoardLayer.Value("BL_F_Cu"),
        net=_net("GND"),
        locked=False,
    )
    arc = SimpleNamespace(
        start=Vector2.from_xy_mm(3, 4),
        mid=Vector2.from_xy_mm(4, 5),
        end=Vector2.from_xy_mm(5, 4),
        width=150_000,
        layer=BoardLayer.Value("BL_B_Cu"),
        net=_net("SIG"),
        locked=True,
    )

    converted_segment = KicadIpc._track(segment)
    converted_arc = KicadIpc._track(arc)

    assert converted_segment == layout_lib.TrackSegment(
        start=layout_lib.LayoutPoint(1, 2),
        end=layout_lib.LayoutPoint(3, 4),
        width=0.25,
        layer="F.Cu",
        net_name="GND",
    )
    assert isinstance(converted_arc, layout_lib.TrackArc)
    assert converted_arc.mid == layout_lib.LayoutPoint(4, 5)
    assert converted_arc.layer == "B.Cu"
    assert converted_arc.locked is True


def test_ipc_converts_single_layer_zone_source_outline():
    points = [
        Vector2.from_xy_mm(0, 0),
        Vector2.from_xy_mm(10, 0),
        Vector2.from_xy_mm(10, 10),
        Vector2.from_xy_mm(0, 0),
    ]
    zone = SimpleNamespace(
        is_rule_area=lambda: False,
        layers=[BoardLayer.Value("BL_B_Cu")],
        outline=SimpleNamespace(
            outline=[SimpleNamespace(has_point=True, point=point) for point in points],
            holes=[],
        ),
        net=_net("GND"),
        name="Ground plane",
        clearance=500_000,
        min_thickness=250_000,
        priority=2,
        filled=True,
        locked=False,
    )

    converted = KicadIpc._zone(zone)

    assert converted.layers == ("B.Cu",)
    assert converted.outline == (
        layout_lib.LayoutPoint(0, 0),
        layout_lib.LayoutPoint(10, 0),
        layout_lib.LayoutPoint(10, 10),
    )
    assert converted.clearance == 0.5
    assert converted.priority == 2


def test_ipc_preserves_all_layers_of_multilayer_zone():
    points = [
        Vector2.from_xy_mm(0, 0),
        Vector2.from_xy_mm(10, 0),
        Vector2.from_xy_mm(10, 10),
    ]
    zone = SimpleNamespace(
        is_rule_area=lambda: False,
        layers=[
            BoardLayer.Value("BL_F_Cu"),
            BoardLayer.Value("BL_In1_Cu"),
            BoardLayer.Value("BL_B_Cu"),
        ],
        outline=SimpleNamespace(outline=points, holes=[]),
        net=_net("GND"),
        name="Multilayer ground plane",
        clearance=500_000,
        min_thickness=250_000,
        priority=0,
        filled=True,
        locked=False,
    )

    converted = KicadIpc._zone(zone)

    assert converted.layers == ("F.Cu", "In1.Cu", "B.Cu")


def test_ipc_converts_through_via():
    via = SimpleNamespace(
        type=1,
        position=Vector2.from_xy_mm(3, 4),
        net=_net("GND"),
        diameter=800_000,
        drill_diameter=400_000,
    )

    assert KicadIpc._via(via) == layout_lib.ViaConfig(
        layout_lib.Position(3, 4, 0), "GND", 0.8, 0.4
    )


def _mask_rectangle(identifier="rectangle", layer="BL_F_Mask"):
    shape = BoardRectangle()
    shape.id.value = identifier
    shape.layer = BoardLayer.Value(layer)
    shape.top_left = Vector2.from_xy_mm(1, 2)
    shape.bottom_right = Vector2.from_xy_mm(4, 6)
    shape.attributes.fill.filled = True
    shape.attributes.stroke.width = 200_000
    shape.attributes.stroke.style = StrokeLineStyle.SLS_SOLID
    return shape


def _mask_polygon():
    shape = BoardPolygon()
    shape.id.value = "polygon"
    shape.layer = BoardLayer.BL_B_Mask
    shape.attributes.fill.filled = True
    contour = PolyLine()
    for x, y in [(1, 2), (4, 2), (2, 6), (1, 2)]:
        contour.append(PolyLineNode.from_point(Vector2.from_xy_mm(x, y)))
    polygon = PolygonWithHoles()
    polygon.outline = contour
    shape.polygons.append(polygon)
    return shape


@pytest.mark.parametrize(
    "layer, side",
    [("BL_F_Mask", layout_lib.Layer.TOP), ("BL_B_Mask", layout_lib.Layer.BOTTOM)],
)
def test_ipc_converts_real_mask_rectangle_with_border_width(layer, side):
    shape = _mask_rectangle(layer=layer)

    opening = KicadIpc._solder_mask_opening(shape)

    assert opening == layout_lib.SolderMaskOpening.rectangle(
        layout_lib.BoundingBox(1, 2, 4, 6), layer=side, stroke_width=0.2
    )


def test_ipc_converts_real_mask_polygon_and_removes_closing_vertex():
    opening = KicadIpc._solder_mask_opening(_mask_polygon())

    assert opening == layout_lib.SolderMaskOpening(
        (
            layout_lib.LayoutPoint(1, 2),
            layout_lib.LayoutPoint(4, 2),
            layout_lib.LayoutPoint(2, 6),
        ),
        layer=layout_lib.Layer.BOTTOM,
    )


def test_ipc_ignores_graphics_on_other_layers():
    shape = _mask_rectangle(layer="BL_Edge_Cuts")
    shape.attributes.fill.filled = False

    assert KicadIpc._solder_mask_opening(shape) is None


def test_ipc_rejects_unfilled_mask_shapes():
    shape = _mask_rectangle()
    shape.attributes.fill.filled = False

    with pytest.raises(ValueError, match="Only filled mask rectangles and polygons"):
        KicadIpc._solder_mask_opening(shape)


def test_ipc_rejects_circular_mask_shapes():
    shape = BoardCircle()
    shape.layer = BoardLayer.BL_F_Mask
    shape.attributes.fill.filled = True

    with pytest.raises(ValueError, match="Only filled mask rectangles and polygons"):
        KicadIpc._solder_mask_opening(shape)


def test_ipc_rejects_mask_polygons_with_holes():
    shape = _mask_polygon()
    shape.polygons[0].add_hole(shape.polygons[0].outline)

    with pytest.raises(ValueError, match="no holes"):
        KicadIpc._solder_mask_opening(shape)


def test_ipc_rejects_mask_polygons_with_multiple_outlines():
    shape = _mask_polygon()
    shape.polygons.append(shape.polygons[0])

    with pytest.raises(ValueError, match="one outline"):
        KicadIpc._solder_mask_opening(shape)


def test_ipc_rejects_mask_polygons_with_curved_edges():
    shape = _mask_polygon()
    contour = shape.polygons[0].outline
    arc = PolyLineNode()
    arc.arc = ArcStartMidEnd()
    contour[0] = arc

    with pytest.raises(ValueError, match="Mask polygons with curved outline"):
        KicadIpc._solder_mask_opening(shape)


def test_ipc_rejects_dashed_mask_borders():
    shape = _mask_rectangle()
    shape.attributes.stroke.style = StrokeLineStyle.SLS_DASH

    with pytest.raises(ValueError, match="dashed borders"):
        KicadIpc._solder_mask_opening(shape)


def test_board_snapshot_captures_only_standalone_mask_shapes_by_uuid():
    standalone = _mask_rectangle()
    footprint_shape = _mask_rectangle(identifier="footprint-shape")
    footprint = FootprintInstance()
    footprint.reference_field.text.value = "U1"
    footprint.definition.items = [footprint_shape]
    ipc = object.__new__(KicadIpc)
    ipc._board = SimpleNamespace(
        get_footprints=lambda: [footprint],
        get_tracks=lambda: [],
        get_vias=lambda: [],
        get_zones=lambda: [],
        get_shapes=lambda: [
            standalone,
            footprint_shape,
            _mask_rectangle(layer="BL_F_SilkS"),
        ],
    )

    snapshot = ipc.get_board_snapshot()

    assert snapshot.solder_mask_openings == {
        "rectangle": layout_lib.SolderMaskOpening.rectangle(
            layout_lib.BoundingBox(1, 2, 4, 6), stroke_width=0.2
        )
    }


def _zone_snapshot(zone):
    ipc = object.__new__(KicadIpc)
    ipc._board = SimpleNamespace(
        get_footprints=lambda: [],
        get_tracks=lambda: [],
        get_vias=lambda: [],
        get_zones=lambda: [zone],
        get_shapes=lambda: [],
    )
    return ipc.get_board_snapshot()


def _mask_zone():
    zone = Zone()
    zone.id.value = "mask-zone"
    zone.type = ZoneType.ZT_GRAPHICAL
    zone.layers = [BoardLayer.BL_B_Mask]
    zone.outline = _mask_polygon().polygons[0]
    zone.proto.copper_settings.fill_mode = ZoneFillMode.ZFM_SOLID
    return zone


def test_snapshot_captures_graphical_mask_zone_without_a_net():
    zone = _mask_zone()

    snapshot = _zone_snapshot(zone)

    assert snapshot.zones == ()
    assert list(snapshot.solder_mask_openings.values()) == [
        KicadIpc._solder_mask_opening(_mask_polygon())
    ]


def test_snapshot_captures_zone_on_both_mask_layers():
    zone = _mask_zone()
    zone.layers = [BoardLayer.BL_F_Mask, BoardLayer.BL_B_Mask]

    snapshot = _zone_snapshot(zone)

    assert len(snapshot.solder_mask_openings) == 2
    assert {opening.layer for opening in snapshot.solder_mask_openings.values()} == {
        layout_lib.Layer.TOP,
        layout_lib.Layer.BOTTOM,
    }


@pytest.mark.parametrize(
    "unsupported",
    ["holes", "curves", "hatch", "multiple_outlines", "rule_area", "mixed_layers"],
)
def test_snapshot_rejects_unsupported_mask_zones(unsupported):
    zone = _mask_zone()
    if unsupported == "holes":
        zone.outline.add_hole(zone.outline.outline)
    elif unsupported == "curves":
        node = PolyLineNode()
        node.arc = ArcStartMidEnd()
        zone.outline.outline[0] = node
    elif unsupported == "hatch":
        zone.proto.copper_settings.fill_mode = ZoneFillMode.ZFM_HATCHED
    elif unsupported == "multiple_outlines":
        zone.proto.outline.polygons.add().CopyFrom(zone.outline.proto)
    elif unsupported == "rule_area":
        zone.type = ZoneType.ZT_RULE_AREA
    elif unsupported == "mixed_layers":
        zone.layers = [BoardLayer.BL_B_Mask, BoardLayer.BL_B_Cu]

    with pytest.raises(ValueError, match="[Mm]ask"):
        _zone_snapshot(zone)
