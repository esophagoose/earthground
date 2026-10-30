from types import SimpleNamespace

import pytest
from pykicad import read_from_file
import pykicad.models.pcb as pcb
import yaml

import earthground.components as cmp
import earthground.layout as layout_lib
import earthground.tools.place_with_kicad as place_module
from earthground.cli import main as cli_main
from earthground.ipc.kicad_ipc import BoardSnapshot
from earthground.schematic import Design
from earthground.library.integrated_circuits.voltage_regulators.linear import lm317
from earthground.tools.place_with_kicad import PlaceWithKicad


class SnapshotIpc:
    def __init__(self, snapshots):
        self.snapshots = iter(snapshots)

    def get_board_snapshot(self):
        try:
            return next(self.snapshots)
        except StopIteration:
            raise KeyboardInterrupt


def _mask_snapshot(openings):
    return BoardSnapshot(
        positions={}, tracks=(), vias=(), zones=(), solder_mask_openings=openings
    )


def test_load_design_from_script_uses_shared_design_class_discovery(tmp_path):
    config = tmp_path / ".earthground" / "config.yaml"
    config.parent.mkdir()
    config.write_text("kicad: {}\n", encoding="utf-8")
    design_file = tmp_path / "board.py"
    design_file.write_text(
        """
from earthground.schematic import Design

class PlacementBoard(Design):
    def __init__(self):
        super().__init__("Placement board")
""".lstrip(),
        encoding="utf-8",
    )

    design = PlaceWithKicad.load_design_from_script(design_file)

    assert isinstance(design, Design)
    assert design.name == "Placement board"


def test_load_design_from_script_uses_shared_project_import_root(tmp_path):
    tmp_path.joinpath(".git").mkdir()
    config = tmp_path / ".earthground" / "config.yaml"
    config.parent.mkdir()
    config.write_text("kicad: {}\n", encoding="utf-8")
    settings = tmp_path / "library" / "settings.py"
    settings.parent.mkdir()
    settings.write_text("DESIGN_NAME = 'Imported placement board'\n", encoding="utf-8")
    design_file = tmp_path / "boards" / "board.py"
    design_file.parent.mkdir()
    design_file.write_text(
        """
from earthground.schematic import Design
from library.settings import DESIGN_NAME

design = Design(DESIGN_NAME)
""".lstrip(),
        encoding="utf-8",
    )

    design = PlaceWithKicad.load_design_from_script(design_file)

    assert design.name == "Imported placement board"


def test_export_board_hides_silkscreen_and_fab_text(tmp_path, monkeypatch):
    observed = {}

    class FakeExporter:
        module_solder_mask_opening_ids = set()

        def __init__(self, design, **kwargs):
            observed["design"] = design
            observed["options"] = kwargs

        def save(self, *, output_folder):
            observed["output_folder"] = output_folder

    monkeypatch.setattr(place_module.kicad_exporter, "KicadExporter", FakeExporter)
    tool = PlaceWithKicad(script_path=tmp_path / "board.py")
    tool.design = Design("Placement board")

    output = tool.export_board()

    assert observed == {
        "design": tool.design,
        "options": {
            "add_silkscreen_text": False,
            "add_fab_text": False,
        },
        "output_folder": str(tmp_path),
    }
    assert output == tmp_path / "Placement board.kicad_pcb"


def test_merge_yaml_changes_updates_only_changed_entries():
    existing = {
        "R1": {"x": 1.0, "y": 2.0, "layer": "TOP", "rotation": 0.0},
        "C1": {"x": 3.0, "y": 4.0, "layer": "TOP", "rotation": 0.0},
    }
    snapshot = {
        "R1": {"x": 10.0, "y": 20.0, "layer": "BOTTOM", "rotation": 90.0},
        "C1": {"x": 30.0, "y": 40.0, "layer": "TOP", "rotation": 180.0},
    }

    merged = PlaceWithKicad.merge_yaml_changes(existing, snapshot, {"R1"})

    assert merged == {
        "R1": {"x": 10.0, "y": 20.0, "layer": "BOTTOM", "rotation": 90.0},
        "C1": {"x": 3.0, "y": 4.0, "layer": "TOP", "rotation": 0.0},
    }


def test_position_changed_uses_same_thresholds_as_polling():
    old = SimpleNamespace(x_mm=1.0, y_mm=2.0, angle_deg=0.0, layer="F.Cu")
    same = SimpleNamespace(x_mm=1.0005, y_mm=2.0005, angle_deg=0.04, layer="F.Cu")
    changed = SimpleNamespace(x_mm=1.0, y_mm=2.002, angle_deg=0.0, layer="F.Cu")

    assert PlaceWithKicad.position_changed(old, same) is False
    assert PlaceWithKicad.position_changed(old, changed) is True


def test_changed_refs_reuses_position_changed_logic():
    old = {
        "R1": SimpleNamespace(x_mm=1.0, y_mm=2.0, angle_deg=0.0, layer="F.Cu"),
        "C1": SimpleNamespace(x_mm=3.0, y_mm=4.0, angle_deg=0.0, layer="F.Cu"),
    }
    new = {
        "R1": SimpleNamespace(x_mm=1.0, y_mm=2.0, angle_deg=0.0, layer="F.Cu"),
        "C1": SimpleNamespace(x_mm=3.0, y_mm=4.1, angle_deg=0.0, layer="F.Cu"),
        "U1": SimpleNamespace(x_mm=5.0, y_mm=6.0, angle_deg=0.0, layer="F.Cu"),
    }

    assert PlaceWithKicad.changed_refs(old, new) == ["C1", "U1"]


def test_position_to_yaml_entry_converts_kicad_angle_to_layout_angle():
    pos = SimpleNamespace(x_mm=1.0, y_mm=2.0, angle_deg=-90.0, layer="F.Cu")

    entry = PlaceWithKicad.position_to_yaml_entry("R1", pos, {"R1": "resistor"})

    assert entry == {
        "description": "resistor",
        "layer": "TOP",
        "x": 1.0,
        "y": 2.0,
        "rotation": 90.0,
    }


def test_changed_yaml_keys_collapses_module_child_to_parent():
    design = lm317.LM317AMDTX.generate_design(3.3)
    design.add_module(lm317.LM317AMDTX.generate_design(3.3))

    changed_keys = PlaceWithKicad.changed_yaml_keys(
        ["REG1_U1", "R1"],
        design=design,
    )

    assert changed_keys == {"REG1", "R1"}


def test_positions_to_yaml_dict_writes_module_entry_from_child_translation():
    design = lm317.LM317AMDTX.generate_design(3.3)
    design.add_module(lm317.LM317AMDTX.generate_design(3.3))
    descriptions = PlaceWithKicad.build_description_map(design)
    module_spec = PlaceWithKicad.build_module_specs(design)["REG1"]

    positions = {}
    for refdes, layout in module_spec.child_layouts.items():
        layer = "B.Cu" if layout.layer.name == "BOTTOM" else "F.Cu"
        positions[refdes] = SimpleNamespace(
            x_mm=layout.component.x,
            y_mm=layout.component.y + 5.0,
            angle_deg=-layout.component.angle,
            layer=layer,
        )

    yaml_data = PlaceWithKicad.positions_to_yaml_dict(
        positions,
        descriptions,
        design=design,
    )

    assert "REG1" in yaml_data
    assert "REG1_U1" not in yaml_data
    assert yaml_data["REG1"]["y"] == 5.0


def test_positions_to_yaml_dict_prefers_changed_child_for_module_entry():
    design = lm317.LM317AMDTX.generate_design(3.3)
    design.add_module(lm317.LM317AMDTX.generate_design(3.3))
    descriptions = PlaceWithKicad.build_description_map(design)
    module_spec = PlaceWithKicad.build_module_specs(design)["REG1"]

    positions = {}
    for refdes, layout in module_spec.child_layouts.items():
        layer = "B.Cu" if layout.layer.name == "BOTTOM" else "F.Cu"
        y_offset = 5.0 if refdes == "REG1_C1" else 0.0
        positions[refdes] = SimpleNamespace(
            x_mm=layout.component.x,
            y_mm=layout.component.y + y_offset,
            angle_deg=-layout.component.angle,
            layer=layer,
        )

    yaml_data = PlaceWithKicad.positions_to_yaml_dict(
        positions,
        descriptions,
        design=design,
        preferred_children_by_module={"REG1": "REG1_C1"},
    )

    assert yaml_data["REG1"]["y"] == 5.0


def test_positions_to_yaml_dict_infers_module_layout_rotation_from_kicad_angle():
    design = lm317.LM317AMDTX.generate_design(3.3)
    design.add_module(lm317.LM317AMDTX.generate_design(3.3))
    descriptions = PlaceWithKicad.build_description_map(design)
    module_spec = PlaceWithKicad.build_module_specs(design)["REG1"]
    module_rotation = 90.0
    module_translation = (10.0, 20.0)

    positions = {}
    for refdes, component_layout in module_spec.child_layouts.items():
        rotated = component_layout.component.rotate(module_rotation)
        layer = "B.Cu" if component_layout.layer == layout_lib.Layer.BOTTOM else "F.Cu"
        positions[refdes] = SimpleNamespace(
            x_mm=rotated.x + module_translation[0],
            y_mm=rotated.y + module_translation[1],
            angle_deg=-(component_layout.component.angle + module_rotation),
            layer=layer,
        )

    yaml_data = PlaceWithKicad.positions_to_yaml_dict(
        positions,
        descriptions,
        design=design,
    )

    assert yaml_data["REG1"]["x"] == 10.0
    assert yaml_data["REG1"]["y"] == 20.0
    assert yaml_data["REG1"]["rotation"] == 90.0


def test_prune_module_child_entries_removes_existing_child_keys():
    design = lm317.LM317AMDTX.generate_design(3.3)
    design.add_module(lm317.LM317AMDTX.generate_design(3.3))

    pruned = PlaceWithKicad.prune_module_child_entries(
        {
            "REG1": {"y": 5.0},
            "REG1_U1": {"y": 10.0},
            "R1": {"y": 1.0},
        },
        design=design,
    )

    assert pruned == {
        "REG1": {"y": 5.0},
        "R1": {"y": 1.0},
    }


def test_normalize_yaml_document_migrates_legacy_placements():
    legacy = {"R1": {"x": 1, "y": 2, "rotation": 0}}

    assert PlaceWithKicad.normalize_yaml_document(legacy) == {
        "schema_version": 1,
        "placements": legacy,
    }


def test_normalize_yaml_document_recognizes_override_section():
    overrides = {"REG1_R1": {"x": 1, "y": 2, "rotation": 0}}

    assert PlaceWithKicad.normalize_yaml_document({"overrides": overrides}) == {
        "schema_version": 1,
        "placements": {},
        "overrides": overrides,
    }


def test_copper_snapshot_serialization_is_deterministic():
    snapshot = SimpleNamespace(
        tracks=(
            layout_lib.TrackSegment(
                start=layout_lib.LayoutPoint(5, 4),
                end=layout_lib.LayoutPoint(3, 2),
                width=0.25,
                layer="F.Cu",
                net_name="GND",
            ),
        ),
        vias=(layout_lib.ViaConfig(layout_lib.Position(3, 2, 0), "GND", 0.8, 0.4),),
        zones=(
            layout_lib.Zone(
                net_name="GND",
                layers=("F.Cu", "B.Cu"),
                outline=(
                    layout_lib.LayoutPoint(10, 10),
                    layout_lib.LayoutPoint(0, 10),
                    layout_lib.LayoutPoint(0, 0),
                    layout_lib.LayoutPoint(10, 0),
                ),
            ),
        ),
    )

    sections = PlaceWithKicad.copper_to_yaml_sections(snapshot)

    assert sections["tracks"][0]["start"] == {"x": 3, "y": 2}
    assert sections["tracks"][0]["end"] == {"x": 5, "y": 4}
    assert sections["vias"][0]["diameter"] == 0.8
    assert sections["zones"][0]["layers"] == ["F.Cu", "B.Cu"]
    assert sections["zones"][0]["outline"][0] == {"x": 0, "y": 0}


def test_poll_loop_does_not_write_module_copper_to_top_level_yaml(tmp_path):
    module = Design("ROUTED MODULE", "MOD")
    module_track = layout_lib.TrackSegment(
        start=layout_lib.LayoutPoint(1, 2),
        end=layout_lib.LayoutPoint(3, 4),
        width=0.25,
        layer="F.Cu",
        net_name="GND",
    )
    module.layout.tracks.append(module_track)
    design = Design("TOP")
    design.add_module(module)

    top_level_track = layout_lib.TrackSegment(
        start=layout_lib.LayoutPoint(10, 20),
        end=layout_lib.LayoutPoint(30, 40),
        width=0.5,
        layer="F.Cu",
        net_name="VCC",
    )
    snapshots = iter(
        [
            BoardSnapshot(positions={}, tracks=(module_track,), vias=(), zones=()),
            BoardSnapshot(
                positions={},
                tracks=(module_track, top_level_track),
                vias=(),
                zones=(),
            ),
        ]
    )

    class FakeIpc:
        def get_board_snapshot(self):
            try:
                return next(snapshots)
            except StopIteration:
                raise KeyboardInterrupt

    yaml_path = tmp_path / "layout.yaml"
    yaml_path.write_text("schema_version: 1\nplacements: {}\n", encoding="utf-8")
    tool = PlaceWithKicad(
        script_path=tmp_path / "design.py",
        yaml_path=yaml_path,
        poll_interval=0,
    )
    tool.design = design

    tool.poll_loop(FakeIpc())

    saved_tracks = yaml.safe_load(yaml_path.read_text())["tracks"]
    assert saved_tracks == [PlaceWithKicad.track_to_yaml_entry(top_level_track)]


def test_module_copper_subtraction_uses_exported_parent_net_names(tmp_path):
    module = Design("ROUTED MODULE", "MOD", ports=["OUT"])
    resistor = module.add_component(cmp.Resistor("1k"))
    module.connect([resistor.pins[1], module.port["OUT"]], "LOCAL_OUT")
    module_track = layout_lib.TrackSegment(
        start=layout_lib.LayoutPoint(1, 2),
        end=layout_lib.LayoutPoint(3, 4),
        width=0.25,
        layer="F.Cu",
        net_name="LOCAL_OUT",
    )
    module.layout.tracks.append(module_track)
    module.layout.vias.append(
        layout_lib.ViaConfig(layout_lib.Position(3, 4, 0), "LOCAL_OUT", 0.8, 0.4)
    )
    module.layout.zones.append(
        layout_lib.Zone(
            net_name="LOCAL_OUT",
            layers=("F.Cu",),
            outline=(
                layout_lib.LayoutPoint(0, 0),
                layout_lib.LayoutPoint(5, 0),
                layout_lib.LayoutPoint(0, 5),
            ),
        )
    )

    design = Design("TOP")
    module = design.add_module(module)
    design.connect([module.port["OUT"]], "BOARD_OUT")
    tool = PlaceWithKicad(script_path=tmp_path / "design.py")
    tool.design = design

    module_copper = tool.module_copper_sections()

    assert {item["net"] for item in module_copper["tracks"]} == {"BOARD_OUT"}
    assert {item["net"] for item in module_copper["vias"]} == {"BOARD_OUT"}
    assert {item["net"] for item in module_copper["zones"]} == {"BOARD_OUT"}


def test_poll_loop_persists_deletion_of_last_track(tmp_path):
    position = SimpleNamespace(x_mm=1.0, y_mm=2.0, angle_deg=0.0, layer="F.Cu")
    track = layout_lib.TrackSegment(
        start=layout_lib.LayoutPoint(1, 2),
        end=layout_lib.LayoutPoint(3, 4),
        width=0.25,
        layer="F.Cu",
        net_name="GND",
    )
    snapshots = iter(
        [
            BoardSnapshot(
                positions={"R1": position}, tracks=(track,), vias=(), zones=()
            ),
            BoardSnapshot(positions={"R1": position}, tracks=(), vias=(), zones=()),
        ]
    )

    class FakeIpc:
        def get_board_snapshot(self):
            try:
                return next(snapshots)
            except StopIteration:
                raise KeyboardInterrupt

    yaml_path = tmp_path / "layout.yaml"
    yaml_path.write_text("""
schema_version: 1
placements:
  R1: {x: 1, y: 2, rotation: 0}
tracks:
  - type: segment
    net: GND
    layer: F.Cu
    width: 0.25
    start: {x: 1, y: 2}
    end: {x: 3, y: 4}
""".lstrip())
    tool = PlaceWithKicad(
        script_path=tmp_path / "design.py",
        yaml_path=yaml_path,
        poll_interval=0,
    )
    tool.design = Design("TEST")

    tool.poll_loop(FakeIpc())

    assert yaml.safe_load(yaml_path.read_text())["tracks"] == []


def test_poll_loop_captures_initial_python_authored_mask_without_editor_changes(
    tmp_path,
):
    opening = layout_lib.SolderMaskOpening.rectangle(layout_lib.BoundingBox(1, 2, 4, 6))
    tool = PlaceWithKicad(tmp_path / "board.py", poll_interval=0)
    tool.design = Design("Board")
    tool.design.layout.solder_mask_openings.append(opening)
    tool.export_board()
    board = read_from_file(tool.pcb_path).model
    graphic = next(item for item in board.graphic_item if item.layer == "F.Mask")

    tool.poll_loop(SnapshotIpc([_mask_snapshot({graphic.uuid: opening})]))

    assert yaml.safe_load(tool.yaml_path.read_text())["solder_mask_openings"] == [
        {
            "layer": "TOP",
            "outline": [
                {"x": 1, "y": 2},
                {"x": 1, "y": 6},
                {"x": 4, "y": 6},
                {"x": 4, "y": 2},
            ],
        }
    ]


@pytest.mark.parametrize("action", ["add", "move", "resize", "flip", "delete"])
def test_poll_loop_captures_mask_edits_and_round_trips_yaml_to_board(tmp_path, action):
    original = layout_lib.SolderMaskOpening.rectangle(
        layout_lib.BoundingBox(1, 2, 4, 6)
    )
    changed = {
        "add": original,
        "move": layout_lib.SolderMaskOpening.rectangle(
            layout_lib.BoundingBox(11, 12, 14, 16)
        ),
        "resize": layout_lib.SolderMaskOpening.rectangle(
            layout_lib.BoundingBox(1, 2, 8, 9), stroke_width=0.2
        ),
        "flip": layout_lib.SolderMaskOpening.rectangle(
            layout_lib.BoundingBox(1, 2, 4, 6), layer=layout_lib.Layer.BOTTOM
        ),
    }.get(action)
    before = {} if action == "add" else {"mask": original}
    after = {} if action == "delete" else {"mask": changed}
    document = {"schema_version": 1, "placements": {}, "overrides": {}, "zones": []}
    if before:
        document["solder_mask_openings"] = [
            PlaceWithKicad.solder_mask_opening_to_yaml_entry(original)
        ]
    tool = PlaceWithKicad(tmp_path / "board.py", poll_interval=0)
    tool.design = Design("Board")
    tool.yaml_path.write_text(yaml.safe_dump(document))

    tool.poll_loop(SnapshotIpc([_mask_snapshot(before), _mask_snapshot(after)]))

    saved = yaml.safe_load(tool.yaml_path.read_text())
    expected = (
        []
        if changed is None
        else [PlaceWithKicad.solder_mask_opening_to_yaml_entry(changed)]
    )
    assert saved == {**document, "solder_mask_openings": expected}
    restored = Design("Restored")
    restored.layout.load_layout_from_yaml(tool.yaml_path)
    exporter = place_module.kicad_exporter.KicadExporter(restored)
    exporter.convert_to_kicad(restored)
    polygons = [
        item
        for item in exporter.board.graphic_item
        if isinstance(item, pcb.GraphicPoly)
    ]
    assert len(polygons) == len(after)
    if changed is not None:
        assert polygons[0].layer == ("B.Mask" if action == "flip" else "F.Mask")
        assert polygons[0].stroke.width == changed.stroke_width
        assert {(point.x, point.y) for point in polygons[0].points} == {
            (point.x, point.y) for point in changed.outline
        }


def test_poll_loop_excludes_module_mask_by_uuid_even_after_move_or_delete(tmp_path):
    design = Design("Board")
    opening = layout_lib.SolderMaskOpening.rectangle(layout_lib.BoundingBox(1, 2, 4, 6))
    design.layout.solder_mask_openings.append(opening)
    module = design.add_module(Design("Module", "MOD"))
    # Deliberately overlap the root aperture: ownership must use identity.
    module.layout.solder_mask_openings.append(opening)
    design.layout.placement["MOD1"] = layout_lib.Placement.identity()
    tool = PlaceWithKicad(tmp_path / "board.py", poll_interval=0)
    tool.design = design
    tool.export_board()
    board = read_from_file(tool.pcb_path).model
    mask_ids = {item.uuid for item in board.graphic_item if item.layer == "F.Mask"}
    assert len(tool.module_solder_mask_opening_ids) == 1
    module_id = next(iter(tool.module_solder_mask_opening_ids))
    root_id = next(iter(mask_ids - {module_id}))
    moved = layout_lib.SolderMaskOpening.rectangle(
        layout_lib.BoundingBox(10, 10, 20, 20)
    )

    tool.poll_loop(
        SnapshotIpc(
            [
                _mask_snapshot({root_id: opening, module_id: opening}),
                _mask_snapshot({root_id: opening, module_id: moved}),
                _mask_snapshot({root_id: opening}),
            ]
        )
    )

    saved = yaml.safe_load(tool.yaml_path.read_text())["solder_mask_openings"]
    assert saved == [PlaceWithKicad.solder_mask_opening_to_yaml_entry(opening)]


def test_mask_serialization_is_stable_across_order_winding_and_vertex_start(tmp_path):
    opening = layout_lib.SolderMaskOpening.rectangle(layout_lib.BoundingBox(1, 2, 4, 6))
    reversed_opening = layout_lib.SolderMaskOpening(
        tuple(reversed(opening.outline[2:] + opening.outline[:2]))
    )
    other = layout_lib.SolderMaskOpening.rectangle(layout_lib.BoundingBox(5, 2, 8, 6))
    tool = PlaceWithKicad(tmp_path / "board.py", poll_interval=0)

    assert tool.snapshot_solder_mask_openings(
        _mask_snapshot({"a": opening, "b": other})
    ) == tool.snapshot_solder_mask_openings(
        _mask_snapshot({"b": other, "a": reversed_opening})
    )


def test_initial_empty_mask_snapshot_preserves_existing_yaml(tmp_path):
    tool = PlaceWithKicad(tmp_path / "board.py", poll_interval=0)
    tool.design = Design("Board")
    contents = yaml.safe_dump(
        {
            "solder_mask_openings": [
                {
                    "layer": "BOTTOM",
                    "outline": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 0, "y": 1}],
                }
            ]
        }
    )
    tool.yaml_path.write_text(contents)

    tool.poll_loop(SnapshotIpc([_mask_snapshot({})]))

    assert tool.yaml_path.read_text() == contents


def test_earthground_kicad_place_dispatches_existing_workflow(tmp_path, monkeypatch):
    design_file = tmp_path / "board.py"
    output = tmp_path / "board-layout.yaml"
    observed = {}

    def fake_run(tool):
        observed.update(
            script_path=tool.script_path,
            yaml_path=tool.yaml_path,
            poll_interval=tool.poll_interval,
            no_open=tool.no_open,
        )

    monkeypatch.setattr(PlaceWithKicad, "run", fake_run)

    assert (
        cli_main(
            [
                "kicad",
                "place",
                str(design_file),
                "--output",
                str(output),
                "--poll-interval",
                "0.25",
                "--no-open",
            ]
        )
        == 0
    )
    assert observed == {
        "script_path": design_file.resolve(),
        "yaml_path": output.resolve(),
        "poll_interval": 0.25,
        "no_open": True,
    }


def test_earthground_kicad_place_reports_runtime_errors(tmp_path, monkeypatch, capsys):
    def fail(_tool):
        raise RuntimeError("KiCad is unavailable")

    monkeypatch.setattr(PlaceWithKicad, "run", fail)

    assert cli_main(["kicad", "place", str(tmp_path / "board.py")]) == 1
    assert (
        capsys.readouterr().err
        == "earthground kicad place: error: KiCad is unavailable\n"
    )
