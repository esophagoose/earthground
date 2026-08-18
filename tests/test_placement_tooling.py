import json
import math

import pygerber.aperture as aperture
import pytest
import yaml

import earthground.footprint_types as ft
import earthground.layout as layout
from earthground.cli import main
from earthground.components import Component
from earthground.footprint_lint import lint_footprint_files
from earthground.geometry import airwire_lengths, flattened_pads
from earthground.pins import PinContainer
from earthground.placement import apply_drc_waivers, parse_drc_report
from earthground.schematic import Design


def _component(pad_x=1.0):
    component = Component()
    component.name = "Test component"
    component.description = "Test component"
    component.pins = PinContainer.from_count(2, component)
    footprint = ft.BaseFootprint()
    footprint.name = "TestFootprint"
    footprint.description = "Test footprint"
    footprint.pads = {
        1: ft.Pad([pad_x, 0], aperture.ApertureRectangle(width=1, height=1)),
        2: ft.Pad([-pad_x, 0], aperture.ApertureRectangle(width=1, height=1)),
    }
    component.footprint = footprint
    return component


def _connected_pair():
    design = Design("Anchors")
    first = design.add_component(_component())
    second = design.add_component(_component())
    design.connect([first.pins[1], second.pins[1]], "SENSE")
    design.layout.placement = {
        "U1": layout.Placement(layout.Position(0, 0, 0)),
        "U2": layout.Placement(layout.Position(10, 0, 0)),
    }
    return design, first, second


def test_track_between_follows_component_and_footprint_pad_moves():
    design, first, second = _connected_pair()
    design.layout.track_between(first.pad(1), second.pad(1), width=0.25, layer="F.Cu")

    assert design.layout.flatten_tracks()[0].start == layout.LayoutPoint(1, 0)
    design.layout.placement["U1"].position = layout.Position(2, 3, 0)
    first.footprint.pads[1] = first.footprint.pads[1]._replace(location=[2, 0])

    track = design.layout.flatten_tracks()[0]
    assert track.start == layout.LayoutPoint(4, 3)
    assert track.end == layout.LayoutPoint(11, 0)
    assert track.net_name == "SENSE"


def test_track_between_rejects_net_changes():
    design, first, second = _connected_pair()
    design.layout.track_between(first.pad(1), second.pad(2), width=0.25, layer="F.Cu")

    with pytest.raises(ValueError, match="net mismatch"):
        design.layout.flatten_tracks()


def test_anchored_track_rotates_with_parent_module():
    module, first, second = _connected_pair()
    module.name = "Module"
    module.layout.placement["U1"] = layout.Placement(layout.Position(1, 0, 0))
    module.layout.placement["U2"] = layout.Placement(layout.Position(4, 0, 0))
    module.layout.track_between(first.pad(1), second.pad(1), width=0.25, layer="F.Cu")
    parent = Design("Parent")
    parent.add_module(module)
    module_id = next(iter(parent.components))
    parent.layout.placement[module_id] = layout.Placement(layout.Position(10, 20, 90))

    track = parent.layout.flatten_tracks()[0]
    assert track.start.x == pytest.approx(10)
    assert track.start.y == pytest.approx(22)
    assert track.end.x == pytest.approx(10)
    assert track.end.y == pytest.approx(25)


def test_anchored_track_mirrors_with_bottom_parent_module():
    module, first, second = _connected_pair()
    module.name = "Module"
    module.layout.placement["U1"] = layout.Placement(layout.Position(1, 0, 0))
    module.layout.placement["U2"] = layout.Placement(layout.Position(4, 0, 0))
    module.layout.track_between(first.pad(1), second.pad(1), width=0.25, layer="F.Cu")
    parent = Design("Parent")
    parent.add_module(module)
    module_id = next(iter(parent.components))
    parent.layout.placement[module_id] = layout.Placement(
        layout.Position(10, 20, 90), layer=layout.Layer.BOTTOM
    )

    track = parent.layout.flatten_tracks()[0]
    pads = flattened_pads(parent)
    assert track.start == pads[f"{module_id}_U1"][0].center
    assert track.end == pads[f"{module_id}_U2"][0].center
    assert track.start.x == pytest.approx(10)
    assert track.start.y == pytest.approx(18)
    assert track.end.x == pytest.approx(10)
    assert track.end.y == pytest.approx(15)
    assert track.layer == "B.Cu"


@pytest.mark.parametrize(
    "angle,layer_name,expected",
    [
        (45, layout.Layer.TOP, (11 + math.sqrt(2), 12 + math.sqrt(2))),
        (45, layout.Layer.BOTTOM, (11 - math.sqrt(2), 12 - math.sqrt(2))),
        (90, layout.Layer.TOP, (11, 14)),
        (90, layout.Layer.BOTTOM, (11, 10)),
    ],
)
def test_board_pad_geometry_handles_arbitrary_rotation_and_board_side(
    angle, layer_name, expected
):
    design = Design("Geometry")
    component = design.add_component(_component(pad_x=2))
    design.layout.placement["U1"] = layout.Placement(
        layout.Position(11, 12, angle), layer=layer_name
    )

    pad = flattened_pads(design)["U1"][0]
    assert pad.center.x == pytest.approx(expected[0])
    assert pad.center.y == pytest.approx(expected[1])
    assert pad.layer == ("B.Cu" if layer_name is layout.Layer.BOTTOM else "F.Cu")


def test_place_beside_uses_courtyard_and_align_pads():
    design, first, second = _connected_pair()
    design.layout.place_beside(first, second, side="below", gap=0.5)
    first_box = first.footprint.get_courtyard_bbox()
    second_box = second.footprint.get_courtyard_bbox()
    expected_y = second_box.y2 + 0.5 - first_box.y1
    assert design.layout.placement["U1"].position.y == pytest.approx(expected_y)

    design.layout.align_pads(first.pad(1), second.pad(1), axis="x")
    pads = flattened_pads(design)
    assert pads["U1"][0].center.x == pytest.approx(pads["U2"][0].center.x)


def test_place_beside_accepts_module_design_objects():
    parent = Design("Parent")
    first = Design("First", "A")
    second = Design("Second", "B")
    first.add_component(_component())
    second.add_component(_component())
    first.layout.placement["U1"] = layout.Placement(layout.Position(0, 0, 0))
    second.layout.placement["U1"] = layout.Placement(layout.Position(0, 0, 0))
    parent.add_module(first)
    parent.add_module(second)
    parent.layout.placement["A1"] = layout.Placement(layout.Position(0, 0, 0))
    parent.layout.placement["B1"] = layout.Placement(layout.Position(10, 0, 0))

    parent.layout.place_beside(first, second, side="left", gap=0.5)

    first_box = first.components["U1"].footprint.get_courtyard_bbox()
    second_box = second.components["U1"].footprint.get_courtyard_bbox()
    first_origin = parent.layout.placement["A1"].position.x
    second_origin = parent.layout.placement["B1"].position.x
    assert first_origin + first_box.x2 + 0.5 == pytest.approx(
        second_origin + second_box.x1
    )


def test_airwire_metric_is_deterministic_mst():
    design = Design("Airwire")
    components = [design.add_component(_component()) for _ in range(3)]
    for component in components:
        design.join_net(component.pins[1], "BUS")
    for index, position in enumerate(((0, 0), (3, 0), (0, 4)), 1):
        design.layout.placement[f"U{index}"] = layout.Placement(
            layout.Position(*position, 0)
        )

    assert airwire_lengths(design)["BUS"] == pytest.approx(7.0)
    assert airwire_lengths(design) == airwire_lengths(design)


FOOTPRINT = """(footprint "LintMe" (version 20240108) (generator pcbnew)
  (layer "F.Cu")
  (descr "lint fixture")
  (fp_rect (start -2 -2) (end 2 2)
    (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd"))
  (pad "1" smd rect (at -0.55 0) (size 1 1) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 0.55 0) (size 1 1) (layers "F.Cu" "F.Mask")))
"""


def test_footprint_lint_requires_justified_clearance_waiver(tmp_path):
    footprint = tmp_path / "LintMe.kicad_mod"
    footprint.write_text(FOOTPRINT, encoding="utf-8")
    issues, count = lint_footprint_files([tmp_path], house_clearance=0.2)
    clearance = next(issue for issue in issues if issue.check == "pad-clearance")
    assert count == 1
    assert clearance.severity == "error"

    waivers = tmp_path / "waivers.yaml"
    waivers.write_text(
        yaml.safe_dump(
            {
                "waivers": [
                    {
                        "fingerprint": clearance.fingerprint,
                        "justification": "Vendor land pattern requires 0.1 mm",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    waived, _ = lint_footprint_files(
        [tmp_path], house_clearance=0.2, waiver_file=waivers
    )
    assert not any(issue.check == "pad-clearance" for issue in waived)


def test_drc_fingerprints_ignore_positions_and_waivers_are_silent(tmp_path):
    report = tmp_path / "drc.json"
    report.write_text(
        json.dumps(
            {
                "violations": [
                    {
                        "type": "clearance",
                        "description": "Clearance violation",
                        "items": [
                            {
                                "description": "Pad of footprint U1",
                                "pos": {"x": 10, "y": 20},
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    violation = parse_drc_report(report)[0]
    assert violation.footprints == ("U1",)
    assert (
        apply_drc_waivers(
            [violation],
            [
                {
                    "fingerprint": violation.fingerprint,
                    "footprint": "U1",
                    "justification": "Reviewed vendor land pattern",
                }
            ],
        )
        == []
    )


def test_new_cli_commands_are_registered(capsys):
    assert main(["query", "missing.py", "--blocks"]) == 2
    assert "earthground query: error" in capsys.readouterr().err
