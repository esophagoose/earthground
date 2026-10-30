#!/usr/bin/env python3
"""
Interactive placement tool: run a design script, open KiCad, and write a
YAML placement file as the user arranges footprints.

Usage:
    earthground kicad place <script.py> [--output placements.yaml]
                                        [--poll-interval 1.0]
"""

import argparse
import dataclasses
import math
import os
import pathlib
import platform
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Mapping

import yaml

import earthground.components as cmp
import earthground.exporters.kicad as kicad_exporter
import earthground.layout as layout_lib
import earthground.schematic as sch_lib


@dataclasses.dataclass(frozen=True)
class ModulePlacementSpec:
    refdes: str
    description: str
    child_layouts: dict[str, layout_lib.ComponentLayout]


@dataclasses.dataclass
class PlaceWithKicad:
    script_path: pathlib.Path
    yaml_path: pathlib.Path | None = None
    poll_interval: float = 1.0
    no_open: bool = False
    design: sch_lib.Design | None = dataclasses.field(default=None, init=False)
    descriptions: dict[str, str] = dataclasses.field(default_factory=dict, init=False)
    pcb_path: pathlib.Path | None = dataclasses.field(default=None, init=False)
    module_specs: dict[str, ModulePlacementSpec] = dataclasses.field(
        default_factory=dict, init=False
    )
    module_child_refdes: set[str] = dataclasses.field(default_factory=set, init=False)
    child_to_module: dict[str, str] = dataclasses.field(
        default_factory=dict, init=False
    )
    module_solder_mask_opening_ids: set[str] = dataclasses.field(
        default_factory=set, init=False
    )

    def __post_init__(self):
        self.script_path = pathlib.Path(self.script_path).resolve()
        if self.yaml_path is None:
            self.yaml_path = self.script_path.with_suffix(".yaml")
        else:
            self.yaml_path = pathlib.Path(self.yaml_path).resolve()

    @staticmethod
    def load_design_from_script(script_path: str | pathlib.Path) -> sch_lib.Design:
        # Import lazily to avoid a module cycle while earthground.cli registers
        # this command in its hierarchical parser.
        from earthground.cli.compile_project import load_design_file

        return load_design_file(script_path).design

    @staticmethod
    def build_description_map(design: sch_lib.Design) -> dict[str, str]:
        descriptions = {}

        def walk(current_design: sch_lib.Design, prefix: str = ""):
            for cid, component in current_design.components.items():
                refdes = f"{prefix}{cid}"
                if isinstance(component, cmp.ModuleComponent):
                    descriptions[refdes] = component.parent.name
                    walk(component.parent, prefix=f"{refdes}_")
                elif not component.virtual:
                    descriptions[refdes] = (
                        getattr(component, "description", "") or component.name
                    )

        walk(design)
        return descriptions

    @staticmethod
    def open_kicad(pcb_path: pathlib.Path):
        system = platform.system()
        if system == "Darwin":
            subprocess.Popen(["open", str(pcb_path)])
        elif system == "Windows":
            subprocess.Popen(["start", "", str(pcb_path)], shell=True)
        else:
            subprocess.Popen(["pcbnew", str(pcb_path)])

    @staticmethod
    def connect_ipc(design: sch_lib.Design, retries: int = 30, delay: float = 2.0):
        from earthground.ipc.kicad_ipc import KicadIpc

        for attempt in range(1, retries + 1):
            try:
                return KicadIpc(design)
            except Exception:
                if attempt == retries:
                    raise RuntimeError(
                        "Could not connect to KiCad API. "
                        "Make sure KiCad is running with the API enabled "
                        "(Preferences > Plugins > Enable KiCad API)."
                    )
                print(f"  Waiting for KiCad API... (attempt {attempt}/{retries})")
                time.sleep(delay)

    @staticmethod
    def layer_name(layer_str: str) -> str:
        if "B." in layer_str or "Back" in layer_str:
            return "BOTTOM"
        return "TOP"

    @staticmethod
    def round_to_right_angle(angle: float) -> float:
        return float((round(angle / 90.0) * 90) % 360)

    @staticmethod
    def kicad_angle_to_layout_angle(angle: float) -> float:
        return float((-angle) % 360)

    @staticmethod
    def angle_error(actual: float, expected: float) -> float:
        return abs(((actual - expected + 180) % 360) - 180)

    @staticmethod
    def rotate_point(x: float, y: float, angle: float) -> tuple[float, float]:
        radians = math.radians(angle)
        cos_a = math.cos(radians)
        sin_a = math.sin(radians)
        return (x * cos_a - y * sin_a, x * sin_a + y * cos_a)

    @staticmethod
    def build_module_specs(design: sch_lib.Design) -> dict[str, ModulePlacementSpec]:
        specs = {}
        for refdes, component in design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            child_layouts = {}
            for child_refdes, (
                component_layout,
                _child_component,
            ) in component.parent.layout.flatten().items():
                child_layouts[f"{refdes}_{child_refdes}"] = component_layout
            specs[refdes] = ModulePlacementSpec(
                refdes=refdes,
                description=component.parent.name,
                child_layouts=child_layouts,
            )
        return specs

    @staticmethod
    def build_module_metadata(
        design: sch_lib.Design,
    ) -> tuple[dict[str, ModulePlacementSpec], set[str], dict[str, str]]:
        module_specs = PlaceWithKicad.build_module_specs(design)
        module_child_refdes = {
            child_refdes
            for spec in module_specs.values()
            for child_refdes in spec.child_layouts
        }
        child_to_module = {
            child_refdes: module_refdes
            for module_refdes, spec in module_specs.items()
            for child_refdes in spec.child_layouts
        }
        return module_specs, module_child_refdes, child_to_module

    @classmethod
    def infer_module_yaml_entry(
        cls,
        spec: ModulePlacementSpec,
        positions: dict,
        *,
        preferred_child_refdes: str | None = None,
    ) -> dict:
        if not spec.child_layouts:
            raise ValueError(
                f"Module {spec.refdes} has no child footprints to infer placement from"
            )

        child_refdes = preferred_child_refdes
        if child_refdes is None or child_refdes not in spec.child_layouts:
            child_refdes = next(iter(spec.child_layouts))
        if child_refdes not in positions:
            raise ValueError(
                f"Module {spec.refdes} is missing child footprint {child_refdes}"
            )

        component_layout = spec.child_layouts[child_refdes]
        current = positions[child_refdes]
        inferred_rotation = cls.round_to_right_angle(
            cls.kicad_angle_to_layout_angle(current.angle_deg)
            - component_layout.component.angle
        )
        if (
            cls.angle_error(
                cls.kicad_angle_to_layout_angle(current.angle_deg),
                component_layout.component.angle + inferred_rotation,
            )
            > 0.2
        ):
            raise ValueError(
                f"Module {spec.refdes} child {child_refdes} rotation is not a rigid 90-degree transform"
            )

        local_layer = (
            "BOTTOM" if component_layout.layer == layout_lib.Layer.BOTTOM else "TOP"
        )
        current_layer = cls.layer_name(current.layer)
        inferred_layer = "TOP" if current_layer == local_layer else "BOTTOM"

        rotated_x, rotated_y = cls.rotate_point(
            component_layout.component.x,
            component_layout.component.y,
            inferred_rotation,
        )
        translation = (current.x_mm - rotated_x, current.y_mm - rotated_y)

        return {
            "description": spec.description,
            "layer": inferred_layer,
            "x": round(translation[0], 3),
            "y": round(translation[1], 3),
            "rotation": round(inferred_rotation, 1),
        }

    @classmethod
    def positions_to_yaml_dict(
        cls,
        positions: dict,
        descriptions: dict[str, str],
        *,
        design: sch_lib.Design | None = None,
        module_specs: dict[str, ModulePlacementSpec] | None = None,
        module_child_refdes: set[str] | None = None,
        preferred_children_by_module: dict[str, str] | None = None,
    ) -> dict:
        if design is not None:
            return cls.module_positions_to_yaml_dict(
                positions,
                descriptions,
                design=design,
                module_specs=module_specs,
                module_child_refdes=module_child_refdes,
                preferred_children_by_module=preferred_children_by_module,
            )

        result = {}
        for refdes in sorted(positions):
            result[refdes] = cls.position_to_yaml_entry(
                refdes, positions[refdes], descriptions
            )
        return result

    @classmethod
    def module_positions_to_yaml_dict(
        cls,
        positions: dict,
        descriptions: dict[str, str],
        *,
        design: sch_lib.Design,
        module_specs: dict[str, ModulePlacementSpec] | None = None,
        module_child_refdes: set[str] | None = None,
        preferred_children_by_module: dict[str, str] | None = None,
    ) -> dict:
        result = {}
        if module_specs is None or module_child_refdes is None:
            module_specs, module_child_refdes, _child_to_module = (
                cls.build_module_metadata(design)
            )

        for refdes in sorted(positions):
            if refdes in module_child_refdes:
                continue
            result[refdes] = cls.position_to_yaml_entry(
                refdes, positions[refdes], descriptions
            )

        for refdes in sorted(module_specs):
            result[refdes] = cls.infer_module_yaml_entry(
                module_specs[refdes],
                positions,
                preferred_child_refdes=(
                    None
                    if preferred_children_by_module is None
                    else preferred_children_by_module.get(refdes)
                ),
            )
        return result

    @classmethod
    def changed_yaml_keys(
        cls,
        changed_refs: list[str],
        *,
        design: sch_lib.Design | None = None,
        child_to_module: dict[str, str] | None = None,
    ) -> set[str]:
        if child_to_module is None:
            if design is None:
                raise ValueError("design or child_to_module is required")
            _module_specs, _module_child_refdes, child_to_module = (
                cls.build_module_metadata(design)
            )

        return {child_to_module.get(refdes, refdes) for refdes in changed_refs}

    @staticmethod
    def preferred_children_by_module(
        changed_refs: list[str],
        *,
        child_to_module: dict[str, str],
    ) -> dict[str, str]:
        preferred = {}
        for refdes in changed_refs:
            module_refdes = child_to_module.get(refdes)
            if module_refdes is not None and module_refdes not in preferred:
                preferred[module_refdes] = refdes
        return preferred

    @classmethod
    def position_to_yaml_entry(
        cls, refdes: str, pos, descriptions: dict[str, str]
    ) -> dict:
        return {
            "description": descriptions.get(refdes, ""),
            "layer": cls.layer_name(pos.layer),
            "x": round(pos.x_mm, 3),
            "y": round(pos.y_mm, 3),
            "rotation": round(cls.kicad_angle_to_layout_angle(pos.angle_deg), 1),
        }

    @staticmethod
    def normalize_yaml_document(data: dict) -> dict:
        structured_keys = {
            "schema_version",
            "placements",
            "overrides",
            "tracks",
            "vias",
            "zones",
            "solder_mask_openings",
        }
        if not data or not (structured_keys & set(data)):
            return {
                "schema_version": 1,
                "placements": dict(data),
            }
        normalized = dict(data)
        normalized.setdefault("schema_version", 1)
        normalized.setdefault("placements", {})
        return normalized

    @staticmethod
    def point_to_yaml(point) -> dict:
        return {"x": round(point.x, 6), "y": round(point.y, 6)}

    @classmethod
    def track_to_yaml_entry(cls, track: layout_lib.Track) -> dict:
        start = cls.point_to_yaml(track.start)
        end = cls.point_to_yaml(track.end)
        if isinstance(track, layout_lib.TrackSegment):
            if (end["x"], end["y"]) < (start["x"], start["y"]):
                start, end = end, start
            return {
                "type": "segment",
                "net": track.net_name,
                "layer": track.layer,
                "width": round(track.width, 6),
                "start": start,
                "end": end,
                "locked": track.locked,
            }
        if isinstance(track, layout_lib.TrackArc):
            return {
                "type": "arc",
                "net": track.net_name,
                "layer": track.layer,
                "width": round(track.width, 6),
                "start": start,
                "mid": cls.point_to_yaml(track.mid),
                "end": end,
                "locked": track.locked,
            }
        raise TypeError(f"Unsupported track: {type(track)}")

    @classmethod
    def via_to_yaml_entry(cls, via: layout_lib.ViaConfig) -> dict:
        return {
            "net": via.net_name,
            "position": {
                "x": round(via.location.x, 6),
                "y": round(via.location.y, 6),
            },
            "diameter": round(via.hole_size, 6),
            "drill": round(via.drill_size, 6),
        }

    @classmethod
    def zone_to_yaml_entry(cls, zone: layout_lib.Zone) -> dict:
        outline = [cls.point_to_yaml(point) for point in zone.outline]
        if outline:
            first = min(
                range(len(outline)),
                key=lambda index: (outline[index]["x"], outline[index]["y"]),
            )
            outline = outline[first:] + outline[:first]
        result = {
            "net": zone.net_name,
            "layers": list(zone.layers),
            "outline": outline,
            "clearance": round(zone.clearance, 6),
            "min_thickness": round(zone.min_thickness, 6),
            "priority": zone.priority,
            "fill": zone.fill,
            "locked": zone.locked,
        }
        if zone.name:
            result["name"] = zone.name
        return result

    @classmethod
    def solder_mask_opening_to_yaml_entry(
        cls, opening: layout_lib.SolderMaskOpening
    ) -> dict:
        # Normalize both the starting vertex and winding: KiCad may reverse
        # either without changing the aperture, including on flipped modules.
        points = tuple(
            (round(point.x, 6), round(point.y, 6)) for point in opening.outline
        )
        if points[0] == points[-1]:
            points = points[:-1]
        outlines = []
        for winding in (points, points[::-1]):
            first = min(range(len(winding)), key=winding.__getitem__)
            outlines.append(winding[first:] + winding[:first])
        result = {
            "layer": opening.layer.name,
            "outline": [{"x": x, "y": y} for x, y in min(outlines)],
        }
        if opening.stroke_width:
            result["stroke_width"] = round(opening.stroke_width, 6)
        return result

    def snapshot_solder_mask_openings(self, snapshot) -> list[dict]:
        entries = [
            self.solder_mask_opening_to_yaml_entry(opening)
            for identifier, opening in snapshot.solder_mask_openings.items()
            if identifier not in self.module_solder_mask_opening_ids
        ]
        entries.sort(key=lambda item: yaml.safe_dump(item, sort_keys=True))
        return entries

    @classmethod
    def copper_to_yaml_sections(cls, snapshot) -> dict[str, list[dict]]:
        return cls.copper_items_to_yaml_sections(
            snapshot.tracks,
            snapshot.vias,
            snapshot.zones,
        )

    @classmethod
    def copper_items_to_yaml_sections(
        cls,
        tracks,
        vias,
        zones,
    ) -> dict[str, list[dict]]:
        tracks = [cls.track_to_yaml_entry(track) for track in tracks]
        vias = [cls.via_to_yaml_entry(via) for via in vias]
        zones = [cls.zone_to_yaml_entry(zone) for zone in zones]
        tracks.sort(key=lambda item: yaml.safe_dump(item, sort_keys=True))
        vias.sort(key=lambda item: yaml.safe_dump(item, sort_keys=True))
        zones.sort(key=lambda item: yaml.safe_dump(item, sort_keys=True))
        return {"tracks": tracks, "vias": vias, "zones": zones}

    @staticmethod
    def copper_item_key(value):
        if isinstance(value, Mapping):
            return tuple(
                (key, PlaceWithKicad.copper_item_key(item))
                for key, item in sorted(value.items())
            )
        if isinstance(value, list):
            return tuple(PlaceWithKicad.copper_item_key(item) for item in value)
        if isinstance(value, float):
            return round(value, 4)
        return value

    @staticmethod
    def subtract_copper_sections(
        sections: dict[str, list[dict]],
        subtrahend: dict[str, list[dict]],
    ) -> dict[str, list[dict]]:
        result = {}
        for section in ("tracks", "vias", "zones"):
            remaining = Counter(
                PlaceWithKicad.copper_item_key(item) for item in subtrahend[section]
            )
            result[section] = []
            for item in sections[section]:
                key = PlaceWithKicad.copper_item_key(item)
                if remaining[key]:
                    remaining[key] -= 1
                else:
                    result[section].append(item)
        return result

    def module_copper_sections(self) -> dict[str, list[dict]]:
        if self.design is None:
            raise ValueError("design must be loaded before resolving module copper")
        design_layout = self.design.layout
        # Match the names written to the KiCad board. Module ports can make a
        # local net resolve to a differently named parent net, and subtracting
        # the unresolved name would silently retain that module-owned copper.
        net_name_resolver = kicad_exporter.KicadExporter(self.design).resolve_net_name
        flattened = self.copper_items_to_yaml_sections(
            design_layout.flatten_tracks(net_name_resolver=net_name_resolver),
            design_layout.flatten_vias(net_name_resolver=net_name_resolver),
            design_layout.flatten_zones(net_name_resolver=net_name_resolver),
        )
        top_level = self.copper_items_to_yaml_sections(
            (
                dataclasses.replace(
                    track,
                    net_name=net_name_resolver(self.design, track.net_name),
                )
                for track in design_layout.tracks
            ),
            (
                via._replace(
                    net_name=net_name_resolver(self.design, via.net_name),
                )
                for via in design_layout.vias
            ),
            (
                dataclasses.replace(
                    zone,
                    net_name=net_name_resolver(self.design, zone.net_name),
                )
                for zone in design_layout.zones
            ),
        )
        return self.subtract_copper_sections(flattened, top_level)

    @staticmethod
    def write_yaml(yaml_path: pathlib.Path, data: dict):
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=yaml_path.parent,
                prefix=f".{yaml_path.name}.",
                delete=False,
            ) as f:
                temporary_path = pathlib.Path(f.name)
                yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False)
            os.replace(temporary_path, yaml_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def read_yaml(yaml_path: pathlib.Path) -> dict:
        if not yaml_path.exists():
            return {}
        with open(yaml_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, Mapping):
            raise ValueError(f"Expected top-level mapping in {yaml_path}")
        return dict(data)

    @staticmethod
    def merge_yaml_changes(
        existing_data: dict, snapshot_data: dict, changed_keys: set[str]
    ) -> dict:
        merged = dict(existing_data)
        for refdes in sorted(changed_keys):
            if refdes in snapshot_data:
                merged[refdes] = snapshot_data[refdes]
        return merged

    @classmethod
    def prune_module_child_entries(
        cls,
        data: dict,
        *,
        design: sch_lib.Design | None = None,
        module_child_refdes: set[str] | None = None,
    ) -> dict:
        if module_child_refdes is None:
            if design is None:
                raise ValueError("design or module_child_refdes is required")
            _module_specs, module_child_refdes, _child_to_module = (
                cls.build_module_metadata(design)
            )
        return {
            refdes: value
            for refdes, value in data.items()
            if refdes not in module_child_refdes
        }

    @staticmethod
    def position_changed(old_pos, new_pos) -> bool:
        return (
            abs(old_pos.x_mm - new_pos.x_mm) > 0.001
            or abs(old_pos.y_mm - new_pos.y_mm) > 0.001
            or abs(old_pos.angle_deg - new_pos.angle_deg) > 0.05
            or old_pos.layer != new_pos.layer
        )

    @classmethod
    def changed_refs(cls, old: dict, new: dict) -> list[str]:
        changed = []
        for refdes in new:
            if refdes not in old or cls.position_changed(old[refdes], new[refdes]):
                changed.append(refdes)
        return changed

    @classmethod
    def positions_changed(cls, old: dict, new: dict) -> bool:
        if set(old.keys()) != set(new.keys()):
            return True
        for refdes in old:
            if cls.position_changed(old[refdes], new[refdes]):
                return True
        return False

    def load_design(self) -> sch_lib.Design:
        print(f"Loading design from {self.script_path}...")
        self.design = self.load_design_from_script(self.script_path)
        self.descriptions = self.build_description_map(self.design)
        self.module_specs, self.module_child_refdes, self.child_to_module = (
            self.build_module_metadata(self.design)
        )
        print(f"  Design: {self.design.name}")
        print(f"  Components: {len(self.descriptions)}")
        return self.design

    def export_board(self) -> pathlib.Path:
        if self.design is None:
            raise ValueError("design must be loaded before exporting the board")
        pcb_dir = self.script_path.parent
        exporter = kicad_exporter.KicadExporter(
            self.design,
            add_silkscreen_text=False,
            add_fab_text=False,
        )
        exporter.save(output_folder=str(pcb_dir))
        self.module_solder_mask_opening_ids = set(
            exporter.module_solder_mask_opening_ids
        )
        self.pcb_path = pcb_dir / f"{self.design.name}.kicad_pcb"
        return self.pcb_path

    def poll_loop(self, ipc):
        if self.design is None:
            raise ValueError("design must be loaded before polling")

        last_snapshot = None
        yaml_data = self.normalize_yaml_document(self.read_yaml(self.yaml_path))
        yaml_data["placements"] = self.prune_module_child_entries(
            yaml_data["placements"],
            module_child_refdes=self.module_child_refdes,
        )
        module_copper = self.module_copper_sections()
        dirty = False
        print(f"\nPolling KiCad for placement changes (every {self.poll_interval}s)...")
        print(f"YAML output: {self.yaml_path}")
        print("Press Ctrl-C to stop.\n")

        try:
            while True:
                try:
                    current = ipc.get_board_snapshot()
                except Exception as exc:
                    print(f"  IPC error: {exc} — retrying...")
                    time.sleep(self.poll_interval)
                    try:
                        ipc.refresh_board()
                    except Exception:
                        pass
                    continue

                current_positions = current.positions
                current_copper = self.subtract_copper_sections(
                    self.copper_to_yaml_sections(current), module_copper
                )
                current_mask = self.snapshot_solder_mask_openings(current)
                if last_snapshot is None:
                    print(
                        f"  Initial snapshot: {len(current_positions)} footprints, "
                        f"{len(current.tracks)} tracks, {len(current.zones)} zones, "
                        f"{len(current_mask)} solder mask openings"
                    )
                    # Capture Python-authored top-level openings even if the
                    # user makes no edits after opening the board.
                    if (
                        current_mask
                        and yaml_data.get("solder_mask_openings") != current_mask
                    ):
                        yaml_data["solder_mask_openings"] = current_mask
                        self.write_yaml(self.yaml_path, yaml_data)
                        dirty = True
                    last_snapshot = current
                    continue

                last_positions = last_snapshot.positions
                positions_changed = self.positions_changed(
                    last_positions, current_positions
                )
                last_copper = self.subtract_copper_sections(
                    self.copper_to_yaml_sections(last_snapshot), module_copper
                )
                copper_changed = {
                    section
                    for section in ("tracks", "vias", "zones")
                    if current_copper[section] != last_copper[section]
                }
                mask_changed = current_mask != self.snapshot_solder_mask_openings(
                    last_snapshot
                )

                if positions_changed or copper_changed or mask_changed:
                    changed = self.changed_refs(last_positions, current_positions)

                    if positions_changed:
                        try:
                            preferred_children_by_module = (
                                self.preferred_children_by_module(
                                    changed,
                                    child_to_module=self.child_to_module,
                                )
                            )
                            snapshot_data = self.positions_to_yaml_dict(
                                current_positions,
                                self.descriptions,
                                design=self.design,
                                module_specs=self.module_specs,
                                module_child_refdes=self.module_child_refdes,
                                preferred_children_by_module=preferred_children_by_module,
                            )
                        except ValueError as exc:
                            print(f"  Placement validation failed: {exc}")
                            time.sleep(self.poll_interval)
                            continue
                        changed_keys = self.changed_yaml_keys(
                            changed,
                            child_to_module=self.child_to_module,
                        )
                        yaml_data["placements"] = self.merge_yaml_changes(
                            yaml_data["placements"], snapshot_data, changed_keys
                        )
                        yaml_data["placements"] = self.prune_module_child_entries(
                            yaml_data["placements"],
                            module_child_refdes=self.module_child_refdes,
                        )

                        for ref in changed:
                            p = current_positions[ref]
                            print(
                                f"  {ref}: ({p.x_mm:.2f}, {p.y_mm:.2f}) "
                                f"{p.angle_deg:.0f}° {self.layer_name(p.layer)}"
                            )

                    for section in sorted(copper_changed):
                        yaml_data[section] = current_copper[section]
                        print(f"  {section}: {len(current_copper[section])} item(s)")

                    if mask_changed:
                        yaml_data["solder_mask_openings"] = current_mask
                        print(f"  solder_mask_openings: {len(current_mask)} item(s)")

                    self.write_yaml(self.yaml_path, yaml_data)
                    dirty = True

                last_snapshot = current

                time.sleep(self.poll_interval)

        except KeyboardInterrupt:
            if dirty:
                self.write_yaml(self.yaml_path, yaml_data)
                print(f"\nSaved final layout to {self.yaml_path}")
            else:
                print("\nNo layout changes to save")

    def run(self):
        design = self.load_design()
        pcb_path = self.export_board()

        if not self.no_open:
            print(f"Opening KiCad with {pcb_path}...")
            self.open_kicad(pcb_path)

        print("Connecting to KiCad API...")
        ipc = self.connect_ipc(design)
        print("  Connected!")
        self.poll_loop(ipc)


def configure_place_parser(parser: argparse.ArgumentParser) -> None:
    """Add interactive KiCad placement arguments to a CLI parser."""
    parser.description = (
        "Run an Earthground design script, open KiCad, and write a YAML "
        "layout file as you arrange footprints and routed copper."
    )
    parser.add_argument(
        "design_file",
        help="Python file containing an Earthground Design object.",
    )
    parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output YAML path (default: <design_file>.yaml).",
    )
    parser.add_argument(
        "--poll-interval",
        "-p",
        type=float,
        default=1.0,
        help="Seconds between board snapshots (default: 1.0).",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open KiCad automatically (assume it is already running).",
    )


def run_parsed_args(args) -> int:
    """Run interactive placement for already-parsed CLI arguments."""
    try:
        PlaceWithKicad(
            script_path=pathlib.Path(args.design_file),
            yaml_path=pathlib.Path(args.output) if args.output else None,
            poll_interval=args.poll_interval,
            no_open=args.no_open,
        ).run()
    except Exception as exc:
        print(f"earthground kicad place: error: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    """Run the placement command directly for development compatibility."""
    parser = argparse.ArgumentParser(
        prog="earthground kicad place",
        description="Run an earthground design script, open KiCad, and "
        "write a YAML layout file as you arrange the board.",
    )
    configure_place_parser(parser)
    return run_parsed_args(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
