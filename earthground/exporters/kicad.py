import logging
import math
import pathlib
import uuid
from typing import Dict, Optional

import pygerber.aperture as ap_lib
from pykicad import (
    BoardSide,
    FootprintBuilder,
    Pcb,
    PcbBuilder,
    read_from_file,
    text_effects,
    write_to_file,
)
from pykicad.models.base import Point
import pykicad.models.pcb as pcb

import earthground.components as cmp
import earthground.layout as layout_lib
import earthground.schematic as sch_lib
import earthground.signal_integrity as signal_integrity
from earthground.exporters.kicad_project import save_constraints
from earthground.importers.kicad import KicadFootprint

log = logging.getLogger(__name__)

DNP_FOOTPRINT_ATTRIBUTES = (
    "exclude_from_pos_files",
    "exclude_from_bom",
    "dnp",
)


def _to_kicad_position(position: layout_lib.Position | pcb.Position) -> pcb.Position:
    if isinstance(position, pcb.Position):
        return position
    return pcb.Position(x=position.x, y=position.y, angle=position.angle)


def _is_bottom_layer(layer: layout_lib.Layer) -> bool:
    return layer == layout_lib.Layer.BOTTOM


def _board_side(layer: layout_lib.Layer) -> BoardSide:
    return BoardSide.BACK if _is_bottom_layer(layer) else BoardSide.FRONT


def aperture_to_shape_size(aperture):
    if isinstance(aperture, ap_lib.ApertureRectangle):
        return "rect", pcb.Size(width=aperture.width, height=aperture.height)
    if isinstance(aperture, ap_lib.ApertureCircle):
        return "circle", pcb.Size(
            width=aperture.diameter,
            height=aperture.diameter,
        )
    raise NotImplementedError(f"Unsupported aperture: {aperture}")


def _reference_justify(
    orientation: layout_lib.Orientation,
    layer: layout_lib.Layer,
) -> pcb.Justify:
    horizontal = None
    vertical = None
    if orientation == layout_lib.Orientation.TOP:
        vertical = "bottom"
    elif orientation == layout_lib.Orientation.BOTTOM:
        vertical = "top"
    elif orientation == layout_lib.Orientation.LEFT:
        horizontal = "right"
    elif orientation == layout_lib.Orientation.RIGHT:
        horizontal = "left"
    return pcb.Justify(
        horizontal=horizontal,
        vertical=vertical,
        mirror=_is_bottom_layer(layer),
    )


def get_index(footprint: pcb.Footprint) -> Optional[str]:
    reference = FootprintBuilder(footprint).reference
    return reference.value if reference is not None else None


def get_index_fptext(
    footprint: pcb.Footprint,
) -> Optional[pcb.Property | pcb.FpText]:
    return FootprintBuilder(footprint).reference


def _set_text_hidden(item: pcb.Property | pcb.FpText, hidden: bool) -> None:
    if isinstance(item, pcb.Property):
        item.hide = hidden
        return
    if item.effects is None:
        item.effects = text_effects()
    item.effects.hide = hidden


def _hide_text_on_layer(footprint: pcb.Footprint, suffix: str) -> None:
    for item in FootprintBuilder(footprint).iter_text():
        if item.layer and item.layer.endswith(suffix):
            _set_text_hidden(item, True)


def _add_footprint_attributes(
    footprint: pcb.Footprint, attributes: tuple[str, ...]
) -> None:
    raw_attributes = getattr(footprint, "attr", ()) or ()
    existing = (
        [raw_attributes] if isinstance(raw_attributes, str) else list(raw_attributes)
    )
    for attribute in attributes:
        if attribute not in existing:
            existing.append(attribute)
    setattr(footprint, "attr", existing)


class KicadExporter:
    def __init__(
        self,
        schematic: sch_lib.Design,
        pcb_path: Optional[pathlib.Path] = None,
        add_silkscreen_text: bool = True,
        add_fab_text: bool = True,
        strict_placement: bool = False,
    ):
        self.schematic = schematic
        self.add_silkscreen_text = add_silkscreen_text
        self.add_fab_text = add_fab_text
        self.strict_placement = strict_placement
        self.assigned_layout: Dict[str, layout_lib.ComponentLayout] = (
            schematic.layout.placement
        )
        self._canonical_net_names: Dict[sch_lib.Design, Dict[str, str]] = {}
        self._resolved_net_names: tuple[str, ...] = ()
        self.module_solder_mask_opening_ids: set[str] = set()
        self._refresh_resolved_net_names(schematic)

        if pcb_path:
            board = read_from_file(pcb_path).model
            if not isinstance(board, Pcb):
                raise TypeError(f"Expected a KiCad PCB document: {pcb_path}")
            self.builder = PcbBuilder(board)
        else:
            self.builder = PcbBuilder.create(
                generator="earthground",
                copper_layer_count=self.schematic.layout.layer_count,
            )
        self.board = self.builder.model

    def _refresh_resolved_net_names(self, schematic: sch_lib.Design) -> None:
        resolved_connections = schematic._resolved_net_connections()
        canonical_name_by_pin = {}
        for canonical_name, connections in resolved_connections.items():
            for pin in connections:
                previous_name = canonical_name_by_pin.setdefault(pin, canonical_name)
                if previous_name != canonical_name:
                    raise RuntimeError(
                        f"Pin {pin} resolves to multiple nets: "
                        f"{previous_name!r}, {canonical_name!r}"
                    )

        canonical_net_names = {}
        for design in schematic.iter_designs():
            design_names = {}
            for local_name, net in design.nets.items():
                resolved_names = {
                    canonical_name_by_pin[pin]
                    for pin in net.connections
                    if pin in canonical_name_by_pin
                }
                if len(resolved_names) > 1:
                    raise RuntimeError(
                        f"Net {local_name!r} in design {design.name!r} resolves "
                        f"to multiple nets: {sorted(resolved_names)!r}"
                    )
                design_names[local_name] = (
                    next(iter(resolved_names)) if resolved_names else local_name
                )
            canonical_net_names[design] = design_names

        self._canonical_net_names = canonical_net_names
        self._resolved_net_names = tuple(resolved_connections)

    def resolve_net_name(self, schematic: sch_lib.Design, local_name: str) -> str:
        """Return the board-level name emitted for a design-local net."""
        return self._canonical_net_names.get(schematic, {}).get(local_name, local_name)

    def _canonical_net_name(self, schematic: sch_lib.Design, local_name: str) -> str:
        """Compatibility alias for the formerly private resolver."""
        return self.resolve_net_name(schematic, local_name)

    def convert_to_kicad(self, schematic: sch_lib.Design):
        self._refresh_resolved_net_names(schematic)
        resolved_layout = schematic.layout.flatten_with_provenance(
            placement_overrides=schematic.layout.placement_overrides
        )
        if self.strict_placement:
            fallback = [
                refdes
                for refdes, item in resolved_layout.items()
                if item.provenance is layout_lib.PlacementProvenance.FALLBACK
            ]
            if fallback:
                raise ValueError(
                    "Strict KiCad export requires explicit placement for: "
                    + ", ".join(fallback)
                )
        flattened_layout = {
            refdes: (item.layout, item.component)
            for refdes, item in resolved_layout.items()
        }

        for net_name in self._resolved_net_names:
            self.builder.ensure_net(net_name)

        for cid, (component_layout, component) in flattened_layout.items():
            if component.virtual:
                continue
            footprint = self.parse_footprint(
                cid,
                component,
                _to_kicad_position(component_layout.component),
                _to_kicad_position(component_layout.id),
                component.parent,
                component_layout.id_orientation,
                component_layout.layer,
                add_silkscreen_text=self.add_silkscreen_text,
                add_fab_text=self.add_fab_text,
            )
            self.builder.add_footprint(footprint)

        for track in schematic.layout.flatten_tracks(
            net_name_resolver=self.resolve_net_name
        ):
            self.add_track(track)

        for pour in schematic.layout.flatten_pours(
            net_name_resolver=self.resolve_net_name
        ):
            self.add_pours(pour)

        for zone in schematic.layout.flatten_zones(
            net_name_resolver=self.resolve_net_name
        ):
            self.add_zone(zone)

        # Flattening emits root-owned openings first. Keep module UUIDs so the
        # placement tool can exclude those graphics even after a KiCad edit.
        root_opening_count = len(schematic.layout.solder_mask_openings)
        for index, opening in enumerate(
            schematic.layout.flatten_solder_mask_openings()
        ):
            graphic = self.add_solder_mask_opening(opening)
            if index >= root_opening_count:
                self.module_solder_mask_opening_ids.add(graphic.uuid)

        for via in schematic.layout.flatten_vias(
            net_name_resolver=self.resolve_net_name
        ):
            log.info("Adding via: %s", via)
            self.add_via(via)

    def parse_footprint(
        self,
        cid: str | sch_lib.Design,
        component: cmp.Component,
        component_position: Optional[pcb.Position] = None,
        id_position: Optional[pcb.Position] = None,
        schematic: Optional[sch_lib.Design] = None,
        id_orientation: layout_lib.Orientation = layout_lib.Orientation.CENTER,
        layer: layout_lib.Layer = layout_lib.Layer.TOP,
        add_silkscreen_text: bool = True,
        add_fab_text: bool = True,
    ) -> pcb.Footprint:
        if isinstance(cid, sch_lib.Design):
            schematic = cid
            cid = next(
                (
                    design_cid
                    for design_cid, design_component in schematic.components.items()
                    if design_component is component
                ),
                component.refdes,
            )
        component_position = component_position or pcb.Position(x=0, y=0, angle=0)
        id_position = id_position or pcb.Position(x=0, y=0, angle=0)
        schematic = schematic or component.parent
        if schematic is None:
            raise ValueError("schematic is required to parse a footprint")

        self._validate_component(component)
        reference_justify = _reference_justify(id_orientation, layer)

        if isinstance(component.footprint, KicadFootprint):
            footprint_builder = FootprintBuilder(
                component.footprint.footprint
            ).instantiate(
                reference=str(cid),
                at=pcb.Position(
                    x=component_position.x,
                    y=component_position.y,
                    angle=-component_position.angle,
                ),
                side=_board_side(layer),
                reference_at=id_position,
                reference_layer="F.SilkS",
                reference_effects=text_effects(justify=reference_justify),
            )
            footprint = footprint_builder.model
            if component.mpn:
                footprint.description = component.mpn

            # KiCad board instances store pad orientation in board coordinates,
            # while pad positions remain footprint-local. FootprintBuilder.place()
            # handles side mirroring but does not compose the placement rotation.
            footprint_angle = footprint.at.angle if footprint.at is not None else 0.0
            for pad in footprint.pads:
                if pad.at is not None:
                    pad.at.angle += footprint_angle

            for pad in footprint.pads:
                if pad.pad_type == "np_thru_hole":
                    continue
                try:
                    index = int(pad.number)
                except (ValueError, TypeError):
                    index = pad.number
                try:
                    pin = component.pins[index]
                except (KeyError, TypeError, ValueError):
                    # PinContainer.by_index raises ValueError for an unknown
                    # index. Pads with no matching pin are normal KiCad
                    # geometry, including unnumbered paste apertures and
                    # mechanical or shield pads; preserve them without a net.
                    continue
                net = schematic.pin_to_net.get(pin)
                if net:
                    pad.net = self.builder.ensure_net(
                        self.resolve_net_name(schematic, net.name)
                    )

        else:
            footprint_builder = FootprintBuilder.create(
                component.name,
                description=component.mpn or None,
            )
            footprint_builder.set_reference(
                str(cid),
                at=id_position,
                layer="F.SilkS",
                effects=text_effects(justify=reference_justify),
            )
            footprint_builder.set_property(
                "Value",
                component.footprint.name,
                at=pcb.Position(x=0, y=0),
                layer="F.Fab",
                hide=not add_fab_text,
            )

            for index, pad in component.footprint.pads.items():
                shape, size = aperture_to_shape_size(pad.aperture)
                pin = component.pins[index]
                net = schematic.pin_to_net.get(pin)
                net_ref = (
                    self.builder.ensure_net(self.resolve_net_name(schematic, net.name))
                    if net
                    else None
                )
                hole = getattr(pad.aperture, "hole", None)
                pad_layer_prefix = "*" if hole else "F"
                pad_layers = [f"{pad_layer_prefix}.Cu", f"{pad_layer_prefix}.Mask"]
                if not hole:
                    pad_layers.append(f"{pad_layer_prefix}.Paste")
                footprint_builder.add_pad(
                    str(index),
                    pad_type="thru_hole" if hole else "smd",
                    shape=shape,
                    at=pcb.Position(
                        x=pad.location[0],
                        y=pad.location[1],
                        angle=component_position.angle,
                    ),
                    size=size,
                    drill=pcb.PadDrill(diameter=hole) if hole else None,
                    layers=pad_layers,
                    net=net_ref,
                )

            for hole in getattr(component.footprint, "holes", ()):
                if not math.isfinite(hole.diameter) or hole.diameter <= 0:
                    raise ValueError(
                        f"NPTH diameter must be a positive finite number: "
                        f"{hole.diameter!r}"
                    )
                footprint_builder.add_pad(
                    "",
                    pad_type="np_thru_hole",
                    shape="circle",
                    at=pcb.Position(
                        x=hole.location[0],
                        y=hole.location[1],
                        angle=component_position.angle,
                    ),
                    size=pcb.Size(width=hole.diameter, height=hole.diameter),
                    drill=pcb.PadDrill(diameter=hole.diameter),
                    layers=["*.Cu", "*.Mask"],
                    net=None,
                )

            for polysilk in component.footprint.silk:
                for index in range(len(polysilk) - 1):
                    previous, current = polysilk[index : index + 2]
                    footprint_builder.add_line(
                        Point(x=previous[0], y=previous[1]),
                        Point(x=current[0], y=current[1]),
                        layer="F.SilkS",
                    )

            bbox = component.footprint.get_bbox()
            courtyard_clearance = 0.2
            courtyard_corners = [
                Point(
                    x=bbox.x1 - courtyard_clearance,
                    y=bbox.y1 - courtyard_clearance,
                ),
                Point(
                    x=bbox.x2 + courtyard_clearance,
                    y=bbox.y1 - courtyard_clearance,
                ),
                Point(
                    x=bbox.x2 + courtyard_clearance,
                    y=bbox.y2 + courtyard_clearance,
                ),
                Point(
                    x=bbox.x1 - courtyard_clearance,
                    y=bbox.y2 + courtyard_clearance,
                ),
            ]
            for start, end in zip(
                courtyard_corners,
                courtyard_corners[1:] + courtyard_corners[:1],
            ):
                footprint_builder.add_line(
                    start,
                    end,
                    layer="F.CrtYd",
                    width=0.05,
                )

        reference = footprint_builder.reference
        if reference is not None:
            _set_text_hidden(reference, not add_silkscreen_text)
        if not add_silkscreen_text:
            _hide_text_on_layer(footprint_builder.model, ".SilkS")
        if not add_fab_text:
            _hide_text_on_layer(footprint_builder.model, ".Fab")

        footprint_builder.set_property(
            "MPN",
            component.mpn or "",
            at=pcb.Position(x=0, y=0),
            layer=f"{'B' if _is_bottom_layer(layer) else 'F'}.Fab",
            hide=True,
        )
        footprint_builder.set_property(
            "Manufacturer",
            component.manufacturer or "",
            at=pcb.Position(x=0, y=0),
            layer=f"{'B' if _is_bottom_layer(layer) else 'F'}.Fab",
            hide=True,
        )
        metadata = {
            "Datasheet": component.datasheet,
            "Datasheet Revision": component.datasheet_revision,
            "Datasheet SHA256": component.datasheet_sha256,
            "Lifecycle": component.lifecycle.value,
        }
        metadata.update(
            {
                f"Distributor:{name.lower()}": identifier
                for name, identifier in sorted(component.distributor_ids.items())
            }
        )
        for name, value in metadata.items():
            footprint_builder.set_property(
                name,
                value or "",
                at=pcb.Position(x=0, y=0),
                layer=f"{'B' if _is_bottom_layer(layer) else 'F'}.Fab",
                hide=True,
            )
        if component.dnp:
            _add_footprint_attributes(footprint_builder.model, DNP_FOOTPRINT_ATTRIBUTES)
        if not isinstance(component.footprint, KicadFootprint):
            footprint_builder.place(
                pcb.Position(
                    x=component_position.x,
                    y=component_position.y,
                    angle=-component_position.angle,
                ),
                side=_board_side(layer),
            )
        return footprint_builder.model

    def _validate_component(self, component: cmp.Component):
        if not component.footprint:
            raise RuntimeError(f"No footprint defined for: {component.name}")

    def draw_board_outline(self):
        outline = self.schematic.layout.outline
        radius = self.schematic.layout.outline_corner_radius
        if isinstance(radius, bool) or not isinstance(radius, (int, float)):
            raise ValueError("Board outline corner radius must be a finite number")
        if not math.isfinite(radius):
            raise ValueError("Board outline corner radius must be a finite number")
        if radius < 0:
            raise ValueError("Board outline corner radius must be non-negative")
        if radius == 0:
            self.builder.add_graphic_rect(
                Point(x=outline.x1, y=outline.y1),
                Point(x=outline.x2, y=outline.y2),
                layer="Edge.Cuts",
            )
            return

        width = outline.width()
        height = outline.height()
        if width <= 0 or height <= 0:
            raise ValueError(
                "A rounded board outline requires positive width and height"
            )
        maximum_radius = min(width, height) / 2
        if radius >= maximum_radius:
            raise ValueError(
                f"Board outline corner radius {radius} must be less than "
                f"{maximum_radius} (half the shorter outline side)"
            )

        x1, y1, x2, y2 = outline
        diagonal = radius / math.sqrt(2)
        edge_width = 0.05
        segments = (
            (
                Point(x=x1 + radius, y=y1),
                Point(x=x2 - radius, y=y1),
                Point(x=x2 - radius + diagonal, y=y1 + radius - diagonal),
                Point(x=x2, y=y1 + radius),
            ),
            (
                Point(x=x2, y=y1 + radius),
                Point(x=x2, y=y2 - radius),
                Point(x=x2 - radius + diagonal, y=y2 - radius + diagonal),
                Point(x=x2 - radius, y=y2),
            ),
            (
                Point(x=x2 - radius, y=y2),
                Point(x=x1 + radius, y=y2),
                Point(x=x1 + radius - diagonal, y=y2 - radius + diagonal),
                Point(x=x1, y=y2 - radius),
            ),
            (
                Point(x=x1, y=y2 - radius),
                Point(x=x1, y=y1 + radius),
                Point(x=x1 + radius - diagonal, y=y1 + radius - diagonal),
                Point(x=x1 + radius, y=y1),
            ),
        )
        for line_start, line_end, arc_mid, arc_end in segments:
            self.builder.add_graphic_line(
                line_start,
                line_end,
                layer="Edge.Cuts",
                width=edge_width,
            )
            self.builder.add_graphic_arc(
                line_end,
                arc_mid,
                arc_end,
                layer="Edge.Cuts",
                width=edge_width,
            )

    def draw_fab_lines(self):
        for item in self.schematic.layout.flatten_fab():
            if isinstance(item, layout_lib.FabLine):
                self.builder.add_graphic_line(
                    Point(x=item.start.x, y=item.start.y),
                    Point(x=item.end.x, y=item.end.y),
                    layer=f"{'B' if _is_bottom_layer(item.layer) else 'F'}.Fab",
                )
            elif isinstance(item, layout_lib.FabText):
                self.builder.add_graphic_text(
                    item.text,
                    pcb.Position(
                        x=item.position.x,
                        y=item.position.y,
                        angle=item.position.angle,
                    ),
                    layer=f"{'B' if _is_bottom_layer(item.layer) else 'F'}.Fab",
                    effects=text_effects(
                        width=item.width,
                        height=item.height,
                        thickness=item.thickness,
                    ),
                )
            else:
                raise TypeError(f"Unsupported fab item: {type(item)}")

    def draw_silkscreen_lines(self):
        for item in self.schematic.layout.flatten_silk():
            self.builder.add_graphic_line(
                Point(x=item.start.x, y=item.start.y),
                Point(x=item.end.x, y=item.end.y),
                layer=f"{'B' if _is_bottom_layer(item.layer) else 'F'}.SilkS",
            )

    def add_pours(self, config: layout_lib.PourLayer):
        outline = self.schematic.layout.outline
        net_name = cmp.validate_net_name(config.net_name, owner="add_pours()")
        self.builder.add_zone(
            [
                Point(x=outline.x1, y=outline.y1),
                Point(x=outline.x2, y=outline.y1),
                Point(x=outline.x2, y=outline.y2),
                Point(x=outline.x1, y=outline.y2),
            ],
            layer=self.builder.copper_layer(config.layer).name,
            net=net_name,
        )

    def _validate_copper_layer(self, layer: str) -> str:
        available = {item.name for item in self.builder.copper_layers}
        if layer not in available:
            raise ValueError(
                f"Copper layer {layer!r} is not available; expected one of "
                + ", ".join(sorted(available))
            )
        return layer

    def add_track(self, config: layout_lib.Track):
        layer = self._validate_copper_layer(config.layer)
        net_name = cmp.validate_net_name(config.net_name, owner="add_track()")
        net = self.builder.net_value(net_name)
        identifier = str(uuid.uuid4())
        common = {
            "start": Point(x=config.start.x, y=config.start.y),
            "end": Point(x=config.end.x, y=config.end.y),
            "width": config.width,
            "layer": layer,
            "net": net,
            "locked": config.locked,
        }
        if isinstance(config, layout_lib.TrackSegment):
            item = pcb.Segment(**common, uuid=identifier)
        elif isinstance(config, layout_lib.TrackArc):
            item = pcb.Arc(
                **common,
                mid=Point(x=config.mid.x, y=config.mid.y),
                uuid=identifier,
            )
        else:
            raise TypeError(f"Unsupported track: {type(config)}")
        self.board.track.append(item)
        return item

    def add_zone(self, config: layout_lib.Zone):
        layers = tuple(self._validate_copper_layer(layer) for layer in config.layers)
        net_name = cmp.validate_net_name(config.net_name, owner="add_zone()")
        zone = self.builder.add_zone(
            [Point(x=point.x, y=point.y) for point in config.outline],
            layer=layers[0],
            net=net_name,
            clearance=config.clearance,
            min_thickness=config.min_thickness,
            fill=config.fill,
        )
        if len(layers) > 1:
            zone.layer = None
            zone.layers = list(layers)
        zone.name = config.name
        zone.priority = config.priority
        zone.locked = config.locked
        return zone

    def add_solder_mask_opening(self, config: layout_lib.SolderMaskOpening):
        opening = pcb.GraphicPoly(
            points=[Point(x=point.x, y=point.y) for point in config.outline],
            layer=f"{'B' if _is_bottom_layer(config.layer) else 'F'}.Mask",
            stroke=pcb.Stroke(width=config.stroke_width),
            fill="solid",
            uuid=str(uuid.uuid4()),
        )
        self.board.graphic_item.append(opening)
        return opening

    def add_via(self, config: layout_lib.ViaConfig):
        net_name = cmp.validate_net_name(config.net_name, owner="add_via()")
        self.builder.add_via(
            pcb.Position(x=config.location[0], y=config.location[1]),
            size=config.hole_size,
            drill=config.drill_size,
            net=net_name,
        )

    def save(self, output_folder="./generated_outputs/", overwrite=False):
        path = pathlib.Path(output_folder) / f"{self.schematic.name}.kicad_pcb"
        constraint_errors = signal_integrity.validate_design(self.schematic)
        if constraint_errors:
            raise ValueError("; ".join(constraint_errors))
        self.convert_to_kicad(self.schematic)
        self.draw_board_outline()
        self.draw_fab_lines()
        self.draw_silkscreen_lines()
        write_to_file(self.board, path)
        save_constraints(self.schematic, output_folder)
        print(f"{'Overwrote' if overwrite else 'Wrote'} board file: {path}")
