"""Shared board-frame geometry for placement, export, and analysis."""

from __future__ import annotations

import dataclasses
import math
from collections import defaultdict
from typing import TYPE_CHECKING, Iterable

import pygerber.aperture as ap_lib

import earthground.components as cmp
from earthground.footprint_types import BoundingBox
from earthground.importers.kicad import KicadFootprint
from earthground.layout import (
    ComponentLayout,
    Layer,
    LayoutPoint,
    Position,
    rotate_position,
)

if TYPE_CHECKING:
    from earthground.schematic import Design


@dataclasses.dataclass(frozen=True)
class PadReference:
    component: cmp.Component
    number: str

    def __str__(self) -> str:
        return f"{self.component.refdes}.pad({self.number})"


@dataclasses.dataclass(frozen=True)
class ResolvedPad:
    component: str
    pad: str
    center: LayoutPoint
    width: float
    height: float
    rotation: float
    net: str | None
    layer: str

    def as_dict(self) -> dict[str, object]:
        return {
            "pad": self.pad,
            "center": {"x": self.center.x, "y": self.center.y},
            "size": {"width": self.width, "height": self.height},
            "rotation": self.rotation,
            "net": self.net,
            "layer": self.layer,
        }


def _pin_for_pad(component: cmp.Component, number: str):
    candidates: list[object] = [number]
    try:
        candidates.append(int(number))
    except ValueError:
        pass
    for candidate in candidates:
        try:
            return component.pins.by_index(candidate)
        except ValueError:
            continue
    return None


def pad_net(component: cmp.Component, number: str) -> str | None:
    pin = _pin_for_pad(component, number)
    if pin is None or component.parent is None:
        return None
    net = component.parent.pin_to_net.get(pin)
    return net.name if net is not None else None


def _aperture_size(aperture) -> tuple[float, float, float]:
    if isinstance(aperture, ap_lib.ApertureCircle):
        return aperture.diameter, aperture.diameter, 0.0
    if isinstance(aperture, ap_lib.ApertureRectangle):
        return aperture.width, aperture.height, aperture.rotation
    raise NotImplementedError(f"Unsupported pad aperture: {type(aperture).__name__}")


def _local_pad_records(component: cmp.Component) -> list[tuple]:
    footprint = component.footprint
    if footprint is None:
        return []
    if isinstance(footprint, KicadFootprint):
        records = []
        for pad in footprint.footprint.pads:
            if not pad.number or pad.pad_type == "np_thru_hole" or pad.size is None:
                continue
            at = pad.at
            records.append(
                (
                    str(pad.number),
                    0.0 if at is None else at.x,
                    0.0 if at is None else at.y,
                    pad.size.width,
                    pad.size.height,
                    0.0 if at is None else at.angle,
                    pad.pad_type,
                )
            )
        return records
    records = []
    for number, pad in footprint.pads.items():
        width, height, rotation = _aperture_size(pad.aperture)
        records.append(
            (
                str(number),
                pad.location[0],
                pad.location[1],
                width,
                height,
                rotation,
                "thru_hole" if getattr(pad.aperture, "hole", None) else "smd",
            )
        )
    return records


def transform_local_point(
    point: LayoutPoint, placement: ComponentLayout
) -> LayoutPoint:
    """Transform a footprint-local point exactly as board export places it."""
    x = -point.x if placement.layer is Layer.BOTTOM else point.x
    transformed = rotate_position(Position(x, point.y, 0), placement.component.angle)
    return LayoutPoint(
        transformed.x + placement.component.x,
        transformed.y + placement.component.y,
    )


def pads_for_component(
    refdes: str, component: cmp.Component, placement: ComponentLayout
) -> list[ResolvedPad]:
    result = []
    for number, x, y, width, height, rotation, pad_type in _local_pad_records(
        component
    ):
        if pad_type == "smd":
            layer = "B.Cu" if placement.layer is Layer.BOTTOM else "F.Cu"
        else:
            layer = "*.Cu"
        local_rotation = -rotation if placement.layer is Layer.BOTTOM else rotation
        result.append(
            ResolvedPad(
                component=refdes,
                pad=number,
                center=transform_local_point(LayoutPoint(x, y), placement),
                width=width,
                height=height,
                rotation=(placement.component.angle + local_rotation) % 360,
                net=pad_net(component, number),
                layer=layer,
            )
        )
    return result


def flattened_pads(design: "Design") -> dict[str, list[ResolvedPad]]:
    return {
        refdes: pads_for_component(refdes, item.component, item.layout)
        for refdes, item in design.layout.flatten_with_provenance(
            warn_on_fallback=False
        ).items()
        if not item.component.virtual
    }


def resolve_pad_in_layout(layout, reference: PadReference) -> ResolvedPad:
    cid = next(
        (
            cid
            for cid, component in layout.design.components.items()
            if component is reference.component
        ),
        None,
    )
    if cid is None or isinstance(reference.component, cmp.ModuleComponent):
        raise ValueError(
            f"{reference} is not a leaf component in layout {layout.design.name}"
        )
    matches = [
        pad
        for pad in pads_for_component(
            cid, reference.component, layout.get_placement(cid, warn_on_fallback=False)
        )
        if pad.pad == reference.number
    ]
    if not matches:
        raise ValueError(f"Pad {reference.number!r} does not exist on {cid}")
    centers = {(round(item.center.x, 9), round(item.center.y, 9)) for item in matches}
    if len(centers) != 1:
        raise ValueError(
            f"Pad {reference.number!r} on {cid} has multiple physical locations; "
            "the anchor is ambiguous"
        )
    return matches[0]


def transform_bbox(bbox: BoundingBox, placement: ComponentLayout) -> BoundingBox:
    points = [
        transform_local_point(LayoutPoint(x, y), placement)
        for x, y in (
            (bbox.x1, bbox.y1),
            (bbox.x1, bbox.y2),
            (bbox.x2, bbox.y1),
            (bbox.x2, bbox.y2),
        )
    ]
    return BoundingBox(
        min(point.x for point in points),
        min(point.y for point in points),
        max(point.x for point in points),
        max(point.y for point in points),
    )


def component_courtyard_bbox(
    component: cmp.Component, placement: ComponentLayout
) -> BoundingBox:
    if component.footprint is None:
        raise ValueError(f"{component} has no footprint")
    bbox = component.footprint.get_courtyard_bbox()
    if bbox is None:
        raise ValueError(f"Footprint {component.footprint.name!r} has no courtyard")
    return transform_bbox(bbox, placement)


def union_bboxes(boxes: Iterable[BoundingBox]) -> BoundingBox | None:
    boxes = list(boxes)
    if not boxes:
        return None
    return BoundingBox(
        min(box.x1 for box in boxes),
        min(box.y1 for box in boxes),
        max(box.x2 for box in boxes),
        max(box.y2 for box in boxes),
    )


def courtyard_bboxes(design: "Design") -> dict[str, BoundingBox]:
    result = {}
    for refdes, item in design.layout.flatten_with_provenance(
        warn_on_fallback=False
    ).items():
        if item.component.virtual or item.component.footprint is None:
            continue
        bbox = item.component.footprint.get_courtyard_bbox()
        if bbox is not None:
            result[refdes] = transform_bbox(bbox, item.layout)
    return result


def block_courtyard_bbox(layout, cid: str) -> BoundingBox:
    """Return a direct component/module's descendant courtyard union."""
    boxes = courtyard_bboxes(layout.design)
    bbox = union_bboxes(
        box
        for refdes, box in boxes.items()
        if refdes == cid or refdes.startswith(f"{cid}_")
    )
    if bbox is None:
        raise ValueError(f"Placement block {cid!r} has no courtyard geometry")
    return bbox


def airwire_lengths(design: "Design") -> dict[str, float]:
    """Return a deterministic Euclidean MST length for every board net."""
    by_net: dict[str, list[LayoutPoint]] = defaultdict(list)
    for pads in flattened_pads(design).values():
        for pad in pads:
            if pad.net is not None:
                by_net[pad.net].append(pad.center)

    lengths: dict[str, float] = {}
    for net, points in sorted(by_net.items()):
        remaining = list(range(1, len(points)))
        connected = {0} if points else set()
        length = 0.0
        while remaining:
            distance, target = min(
                (
                    (
                        math.hypot(
                            points[source].x - points[candidate].x,
                            points[source].y - points[candidate].y,
                        ),
                        candidate,
                    )
                    for source in connected
                    for candidate in remaining
                ),
                key=lambda item: (item[0], item[1]),
            )
            length += distance
            connected.add(target)
            remaining.remove(target)
        lengths[net] = length
    return lengths
