import math
import shutil
import subprocess

import pytest
from pykicad import read_from_file
from pykicad.models.base import Point
import pykicad.models.pcb as pcb
import yaml

from earthground.exporters.kicad import KicadExporter
from earthground.layout import (
    BoundingBox,
    Layer,
    LayoutPoint,
    Placement,
    Position,
    SolderMaskOpening,
)
from earthground.schematic import Design
from earthground.tools.place_with_kicad import PlaceWithKicad


@pytest.mark.parametrize("layer", [Layer.TOP, Layer.BOTTOM])
@pytest.mark.parametrize("stroke_width", [0, 0.2])
def test_standalone_opening_exports_only_a_filled_mask_polygon(
    tmp_path, layer, stroke_width
):
    design = Design("THERMAL_PATCH")
    design.layout.outline = BoundingBox(0, 0, 20, 10)
    opening = SolderMaskOpening.rectangle(
        BoundingBox(1, 2, 4, 6), layer=layer, stroke_width=stroke_width
    )
    design.layout.solder_mask_openings.append(opening)

    KicadExporter(design).save(tmp_path)
    board = read_from_file(tmp_path / "THERMAL_PATCH.kicad_pcb").model

    mask_items = [item for item in board.graphic_item if item.layer.endswith(".Mask")]
    assert len(mask_items) == 1
    polygon = mask_items[0]
    assert isinstance(polygon, pcb.GraphicPoly)
    assert polygon.layer == ("F.Mask" if layer is Layer.TOP else "B.Mask")
    assert polygon.fill == "solid"
    assert polygon.stroke.width == stroke_width
    assert polygon.points == [
        Point(x=1, y=2),
        Point(x=4, y=2),
        Point(x=4, y=6),
        Point(x=1, y=6),
    ]
    assert not board.footprint
    assert not board.track
    assert not board.zone
    assert not board.net
    assert not any(item.layer.endswith(".Paste") for item in board.graphic_item)


@pytest.mark.parametrize("parent_side", [Layer.TOP, Layer.BOTTOM])
@pytest.mark.parametrize("opening_side", [Layer.TOP, Layer.BOTTOM])
def test_module_opening_follows_rotation_translation_and_board_side(
    parent_side, opening_side
):
    module = Design("Thermal module", "TH")
    opening = SolderMaskOpening.rectangle(BoundingBox(1, 2, 4, 3), layer=opening_side)
    module.layout.solder_mask_openings.append(opening)
    design = Design("Board")
    design.add_module(module)
    design.layout.placement["TH1"] = Placement(Position(10, 20, 90), layer=parent_side)

    exporter = KicadExporter(design)
    exporter.convert_to_kicad(design)

    polygon = exporter.board.graphic_item[0]
    expected_y = (21, 24, 24, 21) if parent_side is Layer.TOP else (19, 16, 16, 19)
    for point, x, y in zip(polygon.points, (8, 8, 7, 7), expected_y):
        assert point.x == pytest.approx(x)
        assert point.y == pytest.approx(y)
    assert polygon.layer == ("F.Mask" if parent_side is opening_side else "B.Mask")
    assert module.layout.solder_mask_openings == [opening]


def test_nested_openings_compose_two_bottom_side_module_transforms():
    inner = Design("Inner", "IN")
    inner.layout.solder_mask_openings.append(
        SolderMaskOpening.rectangle(BoundingBox(1, 2, 4, 3))
    )
    middle = Design("Middle", "MID")
    middle.add_module(inner)
    middle.layout.placement["IN1"] = Placement(Position(2, 3, 90), layer=Layer.BOTTOM)
    design = Design("Board")
    design.add_module(middle)
    design.layout.placement["MID1"] = Placement(
        Position(10, 20, 90), layer=Layer.BOTTOM
    )
    root_opening = SolderMaskOpening.rectangle(BoundingBox(0, 0, 1, 1))
    design.layout.solder_mask_openings.append(root_opening)

    root, nested = design.layout.flatten_solder_mask_openings()

    assert root is root_opening
    assert nested.layer is Layer.TOP
    for actual, expected in zip(nested.outline, ((8, 20), (11, 20), (11, 21), (8, 21))):
        assert (actual.x, actual.y) == pytest.approx(expected)


def test_yaml_openings_load_preserve_when_omitted_and_clear_when_empty(tmp_path):
    design = Design("Board")
    path = tmp_path / "layout.yaml"
    # A mask-only document must be recognized as structured layout YAML.
    document = {
        "solder_mask_openings": [
            {
                "outline": [{"x": 1, "y": 2}, {"x": 4, "y": 2}, {"x": 1, "y": 3}],
                "layer": "bottom",
            },
            {"outline": [{"x": 5, "y": 2}, {"x": 8, "y": 2}, {"x": 5, "y": 3}]},
        ]
    }
    path.write_text(yaml.safe_dump(document))

    design.layout.load_layout_from_yaml(path)

    expected = [
        SolderMaskOpening(
            (LayoutPoint(1, 2), LayoutPoint(4, 2), LayoutPoint(1, 3)),
            layer=Layer.BOTTOM,
        ),
        SolderMaskOpening((LayoutPoint(5, 2), LayoutPoint(8, 2), LayoutPoint(5, 3))),
    ]
    assert design.layout.solder_mask_openings == expected
    assert PlaceWithKicad.normalize_yaml_document(document) == {
        "schema_version": 1,
        "placements": {},
        **document,
    }

    path.write_text("placements: {}\n")
    design.layout.load_layout_from_yaml(path)
    assert design.layout.solder_mask_openings == expected

    path.write_text("solder_mask_openings: []\n")
    design.layout.load_layout_from_yaml(path)
    assert design.layout.solder_mask_openings == []


@pytest.mark.parametrize(
    "opening, error",
    [
        ({"outline": [{"x": 0, "y": 0}]}, "at least 3"),
        (
            {"outline": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 2, "y": 0}]},
            "non-zero area",
        ),
        (
            {"outline": [{"x": 0, "y": 0}, {"x": math.inf, "y": 0}, {"x": 0, "y": 1}]},
            "finite",
        ),
        (
            {
                "outline": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 0, "y": 1}],
                "layer": "F.Cu",
            },
            "Invalid layer",
        ),
    ],
)
def test_invalid_yaml_opening_does_not_partially_mutate_layout(
    tmp_path, opening, error
):
    design = Design("Board")
    original = SolderMaskOpening.rectangle(BoundingBox(1, 2, 4, 6))
    design.layout.solder_mask_openings.append(original)
    design.layout.placement["TH1"] = Placement.identity()
    path = tmp_path / "layout.yaml"
    path.write_text(
        yaml.safe_dump({"placements": {}, "solder_mask_openings": [opening]})
    )

    with pytest.raises(ValueError, match=error):
        design.layout.load_layout_from_yaml(path)

    assert design.layout.placement == {"TH1": Placement.identity()}
    assert design.layout.solder_mask_openings == [original]


@pytest.mark.parametrize(
    "outline, error",
    [
        ([], "at least three"),
        ([LayoutPoint(0, 0), LayoutPoint(1, 0), LayoutPoint(2, 0)], "non-zero area"),
        ([LayoutPoint(0, 0), LayoutPoint(math.nan, 0), LayoutPoint(0, 1)], "finite"),
    ],
)
def test_programmatic_opening_rejects_invalid_outline(outline, error):
    with pytest.raises(ValueError, match=error):
        SolderMaskOpening(outline)


def test_programmatic_opening_rejects_invalid_layer():
    with pytest.raises(ValueError, match="Layer.TOP or Layer.BOTTOM"):
        SolderMaskOpening.rectangle(BoundingBox(0, 0, 1, 1), layer="F.Cu")


@pytest.mark.parametrize("bounds", [BoundingBox(0, 0, 0, 1), BoundingBox(2, 0, 1, 1)])
def test_rectangle_rejects_nonpositive_dimensions(bounds):
    with pytest.raises(ValueError, match="positive width and height"):
        SolderMaskOpening.rectangle(bounds)


@pytest.mark.parametrize("stroke_width", [0, 0.2])
def test_kicad_plots_standalone_openings_as_filled_mask_regions(tmp_path, stroke_width):
    executable = shutil.which("kicad-cli")
    if executable is None:
        pytest.skip("kicad-cli is not installed")
    design = Design("THERMAL_PATCH")
    design.layout.outline = BoundingBox(0, 0, 20, 10)
    for layer in (Layer.TOP, Layer.BOTTOM):
        design.layout.solder_mask_openings.append(
            SolderMaskOpening.rectangle(
                BoundingBox(1, 2, 4, 6), layer=layer, stroke_width=stroke_width
            )
        )
    KicadExporter(design).save(tmp_path)

    result = subprocess.run(
        [
            executable,
            "pcb",
            "export",
            "gerbers",
            "--layers",
            "F.Mask,B.Mask",
            "--output",
            str(tmp_path / "gerbers"),
            str(tmp_path / "THERMAL_PATCH.kicad_pcb"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    gerbers = list((tmp_path / "gerbers").iterdir())
    for side in ("F", "B"):
        mask_file = next(path for path in gerbers if f"{side}_Mask" in path.name)
        contents = mask_file.read_text()
        assert "G36*" in contents
        assert "G37*" in contents
