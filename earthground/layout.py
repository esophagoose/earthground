import dataclasses
import enum
import logging
import math
from collections import namedtuple
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
    Dict,
    Iterable,
    Mapping,
    NamedTuple,
    Optional,
    Tuple,
)

import yaml

import earthground.components as cmp
from earthground.footprint_types import BoundingBox
from earthground.models.layout_models import (
    LayoutFileModel,
    LayoutTrackArcModel,
    LayoutTrackSegmentModel,
    normalize_copper_layer,
)

if TYPE_CHECKING:
    import earthground.schematic as sch_lib
    from earthground.geometry import PadReference


NetNameResolver = Callable[["sch_lib.Design", str], str]


log = logging.getLogger(__name__)


SCHEMATIC_WIDTH = 600
GRID_SIZE = 0.5
TEXT_HEIGHT = 1
TEXT_PADDING = 0.5


class Position(NamedTuple):
    x: float
    y: float
    angle: float

    def rotate(self, angle: float, origin: Tuple[float, float] = (0, 0)) -> "Position":
        """
        Return a new Position rotated by 'angle' radians about 'origin'.
        """
        if angle % 90 != 0:
            raise ValueError("Angle must be a multiple of 90 degrees")
        ox, oy = origin
        # Translate position to origin
        tx = self.x - ox
        ty = self.y - oy
        # Rotate
        cos_a = math.cos(math.radians(angle))
        sin_a = math.sin(math.radians(angle))
        rx = tx * cos_a - ty * sin_a
        ry = tx * sin_a + ty * cos_a
        # Translate back
        new_x = rx + ox
        new_y = ry + oy
        return Position(new_x, new_y, self.angle + angle)

    def translate(self, x: float, y: float) -> "Position":
        return Position(self.x + x, self.y + y, self.angle)


_ViaConfigBase = namedtuple(
    "ViaConfig",
    ["location", "net_name", "hole_size", "drill_size"],
)


class _ValidatedNetTuple:
    __slots__ = ()

    def __new__(cls, *args, **kwargs):
        value = super().__new__(cls, *args, **kwargs)
        cmp.validate_net_name(value.net_name, owner=f"{cls.__name__}()")
        return value

    @classmethod
    def _make(cls, iterable):
        return cls(*tuple(iterable))

    def _replace(self, **kwargs):
        return type(self)(*super()._replace(**kwargs))


class ViaConfig(_ValidatedNetTuple, _ViaConfigBase):
    __slots__ = ()
    location: Position
    net_name: str
    hole_size: float
    drill_size: float


_PourLayerBase = namedtuple("PourLayer", ["net_name", "layer"])


class PourLayer(_ValidatedNetTuple, _PourLayerBase):
    __slots__ = ()
    net_name: str
    layer: int


@dataclasses.dataclass(frozen=True)
class LayoutPoint:
    x: float
    y: float


@dataclasses.dataclass(frozen=True)
class TrackSegment:
    start: LayoutPoint
    end: LayoutPoint
    width: float
    layer: str
    net_name: str
    locked: bool = False

    def __post_init__(self) -> None:
        cmp.validate_net_name(self.net_name, owner="TrackSegment()")
        if self.width <= 0:
            raise ValueError("TrackSegment width must be greater than 0")
        object.__setattr__(self, "layer", normalize_copper_layer(self.layer))


@dataclasses.dataclass(frozen=True)
class TrackArc:
    start: LayoutPoint
    mid: LayoutPoint
    end: LayoutPoint
    width: float
    layer: str
    net_name: str
    locked: bool = False

    def __post_init__(self) -> None:
        cmp.validate_net_name(self.net_name, owner="TrackArc()")
        if self.width <= 0:
            raise ValueError("TrackArc width must be greater than 0")
        object.__setattr__(self, "layer", normalize_copper_layer(self.layer))


Track = TrackSegment | TrackArc


@dataclasses.dataclass(frozen=True)
class AnchoredTrack:
    """Copper whose endpoints are resolved from live footprint pads."""

    start: "PadReference"
    end: "PadReference"
    width: float
    layer: str
    waypoints: tuple[LayoutPoint, ...] = ()
    locked: bool = False

    def __post_init__(self) -> None:
        if self.width <= 0:
            raise ValueError("AnchoredTrack width must be greater than 0")
        object.__setattr__(self, "layer", normalize_copper_layer(self.layer))
        object.__setattr__(self, "waypoints", tuple(self.waypoints))


@dataclasses.dataclass(frozen=True)
class Zone:
    net_name: str
    layers: tuple[str, ...]
    outline: tuple[LayoutPoint, ...]
    name: str | None = None
    clearance: float = 0.5
    min_thickness: float = 0.25
    priority: int = 0
    fill: bool = True
    locked: bool = False

    def __post_init__(self) -> None:
        cmp.validate_net_name(self.net_name, owner="Zone()")
        if not self.layers:
            raise ValueError("Zone must contain at least one copper layer")
        if len(self.outline) < 3:
            raise ValueError("Zone outline must contain at least three points")
        if self.clearance < 0 or self.min_thickness <= 0 or self.priority < 0:
            raise ValueError(
                "Zone clearance and priority must be non-negative and minimum "
                "thickness must be greater than 0"
            )
        object.__setattr__(
            self,
            "layers",
            tuple(normalize_copper_layer(layer) for layer in self.layers),
        )


class Layer(enum.Enum):
    TOP = enum.auto()
    BOTTOM = enum.auto()


@dataclasses.dataclass(frozen=True)
class SolderMaskOpening:
    """Filled mask aperture in layout-local millimeters, independent of copper."""

    outline: tuple[LayoutPoint, ...]
    layer: Layer = Layer.TOP
    stroke_width: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "outline", tuple(self.outline))
        if not isinstance(self.layer, Layer):
            raise ValueError(
                "SolderMaskOpening layer must be Layer.TOP or Layer.BOTTOM"
            )
        if not math.isfinite(self.stroke_width) or self.stroke_width < 0:
            raise ValueError(
                "SolderMaskOpening stroke_width must be finite and non-negative"
            )
        if len(self.outline) < 3:
            raise ValueError(
                "SolderMaskOpening outline must contain at least three points"
            )
        if not all(
            math.isfinite(point.x) and math.isfinite(point.y) for point in self.outline
        ):
            raise ValueError("SolderMaskOpening outline coordinates must be finite")
        twice_area = sum(
            start.x * end.y - end.x * start.y
            for start, end in zip(self.outline, self.outline[1:] + self.outline[:1])
        )
        if twice_area == 0:
            raise ValueError("SolderMaskOpening outline must have non-zero area")

    @classmethod
    def rectangle(
        cls,
        bounds: BoundingBox,
        *,
        layer: Layer = Layer.TOP,
        stroke_width: float = 0.0,
    ) -> "SolderMaskOpening":
        """Create a rectangular opening from bounds in layout-local millimeters."""
        if bounds.width() <= 0 or bounds.height() <= 0:
            raise ValueError(
                "SolderMaskOpening rectangle must have positive width and height"
            )
        return cls(
            outline=(
                LayoutPoint(bounds.x1, bounds.y1),
                LayoutPoint(bounds.x2, bounds.y1),
                LayoutPoint(bounds.x2, bounds.y2),
                LayoutPoint(bounds.x1, bounds.y2),
            ),
            layer=layer,
            stroke_width=stroke_width,
        )


class FabLine(NamedTuple):
    start: Position
    end: Position
    layer: Layer = Layer.TOP


class SilkLine(NamedTuple):
    start: Position
    end: Position
    layer: Layer = Layer.TOP


class FabText(NamedTuple):
    text: str
    position: Position
    height: float = 1.0
    width: float = 1.0
    thickness: Optional[float] = None
    layer: Layer = Layer.TOP


class Orientation(enum.Enum):
    TOP = enum.auto()
    BOTTOM = enum.auto()
    LEFT = enum.auto()
    RIGHT = enum.auto()
    CENTER = enum.auto()


@dataclasses.dataclass
class Placement:
    position: Position
    id: Optional[Orientation] = None
    layer: Layer = Layer.TOP

    @classmethod
    def identity(cls, *, layer: Layer = Layer.TOP) -> "Placement":
        return cls(Position(0, 0, 0), layer=layer)


class ComponentLayout(NamedTuple):
    id: Position
    id_orientation: Orientation
    component: Position
    layer: Layer = Layer.TOP


class PlacementProvenance(enum.Enum):
    EXPLICIT = "Explicit"
    FALLBACK = "Fallback"


class FlattenedPlacement(NamedTuple):
    layout: ComponentLayout
    component: "cmp.Component"
    provenance: PlacementProvenance


def round_to_nearest(x: float, step: float) -> float:
    """Round x to the nearest given float step."""
    return math.ceil(x / step) * step


def combine_layer(parent_layer: Layer, child_layer: Layer) -> Layer:
    if parent_layer == Layer.TOP:
        return child_layer
    return Layer.BOTTOM if child_layer == Layer.TOP else Layer.TOP


def rotate_position(position: Position, angle: float) -> Position:
    rotation_radians = math.radians(angle)
    cos_a = math.cos(rotation_radians)
    sin_a = math.sin(rotation_radians)
    new_x = position.x * cos_a - position.y * sin_a
    new_y = position.x * sin_a + position.y * cos_a
    return Position(x=new_x, y=new_y, angle=position.angle + angle)


def transform_position(
    position: Position, origin: Position, *, reflect_x: bool = False
) -> Position:
    """Transform a local position into a parent frame.

    Bottom-side module frames are reflected across their local y-axis before
    rotation and translation. Reflection reverses orientation as well as the
    local x coordinate.
    """
    if reflect_x:
        position = Position(-position.x, position.y, -position.angle)
    return rotate_position(position, origin.angle).translate(origin.x, origin.y)


def transform_point(
    point: LayoutPoint, origin: Position, *, reflect_x: bool = False
) -> LayoutPoint:
    transformed = transform_position(
        Position(point.x, point.y, 0), origin, reflect_x=reflect_x
    )
    return LayoutPoint(transformed.x, transformed.y)


def combine_copper_layer(
    parent_layer: Layer, child_layer: str, layer_count: int
) -> str:
    if parent_layer == Layer.TOP:
        return child_layer
    if child_layer == "F.Cu":
        return "B.Cu"
    if child_layer == "B.Cu":
        return "F.Cu"
    if child_layer.startswith("In") and child_layer.endswith(".Cu"):
        index = int(child_layer[2:-3])
        return f"In{layer_count - 1 - index}.Cu"
    return child_layer


class Layout:
    def __init__(self, design: "sch_lib.Design") -> None:
        self.design: sch_lib.Design = design
        self.placement: Dict[str, Placement] = {}
        self.placement_overrides: Dict[str, Placement] = {}
        self.outline: BoundingBox = BoundingBox(x1=0, y1=0, x2=0, y2=0)
        self.outline_corner_radius: float = 0.0
        self.layer_count: int = 2
        self.tracks: list[Track] = []
        self.anchored_tracks: list[AnchoredTrack] = []
        self.vias: list[ViaConfig] = []
        self.pours: list[PourLayer] = []
        self.zones: list[Zone] = []
        self.solder_mask_openings: list[SolderMaskOpening] = []
        self.silk: list[SilkLine] = []
        self.fab: list[FabLine | FabText] = []

    @property
    def traces(self) -> list[Track]:
        """Compatibility alias for the formerly untyped trace collection."""
        return self.tracks

    @traces.setter
    def traces(self, value: list[Track]) -> None:
        self.tracks = value

    def get_placement(
        self, id: str, *, warn_on_fallback: bool = True
    ) -> ComponentLayout:
        floating_components = sorted(
            set(self.design.components.keys()) - set(self.placement.keys())
        )
        if id not in self.placement and id not in self.design.components:
            raise ValueError(
                f"Cannot get placement for {id}. Component not in {self.design.name}"
            )
        elif id in floating_components:
            if warn_on_fallback:
                log.warning("Component %s is floating in %s", id, self.design.name)
            index = floating_components.index(id)
            x = 0
            for f in floating_components[:index]:
                if self.design.components[f].virtual:
                    continue
                footprint = self.design.components[f].footprint
                x += (1 if footprint is None else footprint.get_bbox().width()) + 1
            x = x % SCHEMATIC_WIDTH
            y = x // SCHEMATIC_WIDTH
            return ComponentLayout(
                id=Position(x=0, y=0, angle=0),
                id_orientation=Orientation.CENTER,
                component=Position(x=x, y=y, angle=0),
                layer=Layer.TOP,
            )
        if id not in self.design.components:
            raise ValueError(
                f"Component {id} is not found in the design: {list(self.design.components.keys())}"
            )
        return self._component_layout_for_placement(id, self.placement[id])

    def _component_layout_for_placement(
        self, id: str, placement: Placement
    ) -> ComponentLayout:
        """Resolve a supplied placement using this layout's reference-text rules."""
        if not placement.id or self.design.components[id].virtual:
            if self.design.components[id].virtual and placement.id:
                log.warning("Placement ID is set but ignored on modules: %s", id)
            return ComponentLayout(
                id=Position(x=0, y=0, angle=0),
                id_orientation=Orientation.CENTER,
                component=placement.position,
                layer=placement.layer,
            )

        component = self.design.components[id]
        component_position = placement.position
        ref_id = placement.id
        angle = component_position.angle % 360
        x, y = 0, 0
        if ref_id in [Orientation.TOP, Orientation.BOTTOM]:
            # Vertical label offset from component origin
            y = round_to_nearest(
                (component.footprint.get_bbox().height() + GRID_SIZE) / 2,
                GRID_SIZE,
            )
            # Place above or below the component depending on reference edge
            y *= -1 if ref_id == Orientation.TOP else 1
            # Flip when the component is effectively upside-down (rotated past 90°)
            if 90 < angle < 270:
                y *= -1
        elif ref_id in [Orientation.LEFT, Orientation.RIGHT]:
            # Horizontal label offset from component origin
            x = round_to_nearest(
                (component.footprint.get_bbox().width() + GRID_SIZE) / 2,
                GRID_SIZE,
            )
            # Place left or right of the component depending on reference edge
            x *= -1 if ref_id == Orientation.LEFT else 1
            # Flip when the component is effectively upside-down so LEFT/RIGHT
            # stays visually attached to the same board-side edge.
            if 90 < angle < 270:
                x *= -1
        return ComponentLayout(
            id=Position(x=x, y=y, angle=component_position.angle),
            id_orientation=ref_id,
            component=component_position,
            layer=placement.layer,
        )

    def _physical_module_child_refdes(self) -> set[str]:
        """Return physical flattened refdes values owned by a module instance."""
        result = set()

        def visit(design, prefix="", inside_module=False):
            for cid, component in design.components.items():
                refdes = f"{prefix}_{cid}" if prefix else cid
                if isinstance(component, cmp.ModuleComponent):
                    visit(component.parent, refdes, True)
                elif inside_module and not component.virtual:
                    result.add(refdes)

        visit(self.design)
        return result

    def _component_id(self, component) -> str:
        module_symbol = getattr(getattr(component, "port", None), "symbol", None)
        for cid, candidate in self.design.components.items():
            if candidate is component or candidate is module_symbol:
                return cid
        raise ValueError(f"{component} is not a component in {self.design.name}")

    def place_beside(
        self,
        component,
        anchor,
        *,
        side: str,
        gap: float = 0.0,
    ) -> Placement:
        """Place ``component`` beside ``anchor`` using courtyard extents."""
        from earthground.geometry import block_courtyard_bbox

        if gap < 0:
            raise ValueError("place_beside gap must be non-negative")
        moving_id = self._component_id(component)
        anchor_id = self._component_id(anchor)
        moving_layout = self.get_placement(moving_id, warn_on_fallback=False)
        anchor_layout = self.get_placement(anchor_id, warn_on_fallback=False)
        moving_bbox = block_courtyard_bbox(self, moving_id)
        anchor_bbox = block_courtyard_bbox(self, anchor_id)

        side = side.strip().lower()
        dx = dy = 0.0
        if side in {"below", "bottom"}:
            dy = anchor_bbox.y2 + gap - moving_bbox.y1
        elif side in {"above", "top"}:
            dy = anchor_bbox.y1 - gap - moving_bbox.y2
        elif side in {"left"}:
            dx = anchor_bbox.x1 - gap - moving_bbox.x2
        elif side in {"right"}:
            dx = anchor_bbox.x2 + gap - moving_bbox.x1
        else:
            raise ValueError("side must be above, below, left, or right")

        current = moving_layout.component
        placement = Placement(
            Position(current.x + dx, current.y + dy, current.angle),
            id=self.placement.get(moving_id, Placement.identity()).id,
            layer=moving_layout.layer,
        )
        self.placement[moving_id] = placement
        return placement

    def align_pads(
        self,
        moving: "PadReference",
        anchor: "PadReference",
        *,
        axis: str,
    ) -> Placement:
        """Move the first component until its pad aligns with the second."""
        from earthground.geometry import resolve_pad_in_layout

        moving_pad = resolve_pad_in_layout(self, moving)
        anchor_pad = resolve_pad_in_layout(self, anchor)
        moving_id = self._component_id(moving.component)
        current = self.get_placement(moving_id, warn_on_fallback=False)
        axis = axis.strip().lower()
        x, y = current.component.x, current.component.y
        if axis == "x":
            x += anchor_pad.center.x - moving_pad.center.x
        elif axis == "y":
            y += anchor_pad.center.y - moving_pad.center.y
        else:
            raise ValueError("axis must be 'x' or 'y'")
        placement = Placement(
            Position(x, y, current.component.angle),
            id=self.placement.get(moving_id, Placement.identity()).id,
            layer=current.layer,
        )
        self.placement[moving_id] = placement
        return placement

    def track_between(
        self,
        start: "PadReference",
        end: "PadReference",
        *,
        width: float,
        layer: str,
        waypoints: Iterable[LayoutPoint] = (),
        locked: bool = False,
    ) -> AnchoredTrack:
        """Add pad-terminated copper, resolved and net-checked at flatten time."""
        from earthground.geometry import PadReference

        if not isinstance(start, PadReference) or not isinstance(end, PadReference):
            raise TypeError(
                "track_between endpoints must be component.pad(...) anchors"
            )
        item = AnchoredTrack(
            start=start,
            end=end,
            width=width,
            layer=layer,
            waypoints=tuple(waypoints),
            locked=locked,
        )
        self.anchored_tracks.append(item)
        return item

    def _resolve_anchored_tracks(self) -> list[TrackSegment]:
        from earthground.geometry import resolve_pad_in_layout

        resolved: list[TrackSegment] = []
        for item in self.anchored_tracks:
            start = resolve_pad_in_layout(self, item.start)
            end = resolve_pad_in_layout(self, item.end)
            if start.net != end.net:
                raise ValueError(
                    f"track_between net mismatch: {item.start} is on {start.net!r}, "
                    f"but {item.end} is on {end.net!r}"
                )
            if start.net is None:
                raise ValueError(
                    f"track_between endpoints {item.start} and {item.end} are unconnected"
                )
            points = [start.center, *item.waypoints, end.center]
            for segment_start, segment_end in zip(points, points[1:]):
                resolved.append(
                    TrackSegment(
                        start=segment_start,
                        end=segment_end,
                        width=item.width,
                        layer=item.layer,
                        net_name=start.net,
                        locked=item.locked,
                    )
                )
        return resolved

    def load_layout_from_yaml(self, path: str | Path) -> Dict[str, Placement]:
        with open(path, encoding="utf-8") as f:
            raw_layout = yaml.safe_load(f) or {}
        layout_file = LayoutFileModel.model_validate(raw_layout)

        placements = {
            refdes: Placement(
                position=Position(
                    x=placement.x,
                    y=placement.y,
                    angle=placement.rotation,
                ),
                id=None,
                layer=Layer[placement.layer],
            )
            for refdes, placement in layout_file.placements.items()
        }
        override_targets = self._physical_module_child_refdes()
        invalid_overrides = sorted(set(layout_file.overrides) - override_targets)
        if invalid_overrides:
            raise ValueError(
                "Layout placement overrides must name physical module children: "
                + ", ".join(invalid_overrides)
            )
        placement_overrides = {
            refdes: Placement(
                position=Position(
                    x=placement.x,
                    y=placement.y,
                    angle=placement.rotation,
                ),
                id=None,
                layer=Layer[placement.layer],
            )
            for refdes, placement in layout_file.overrides.items()
        }

        tracks: list[Track] | None = None
        if layout_file.tracks is not None:
            tracks = []
            for track in layout_file.tracks:
                common = {
                    "start": LayoutPoint(track.start.x, track.start.y),
                    "end": LayoutPoint(track.end.x, track.end.y),
                    "width": track.width,
                    "layer": track.layer,
                    "net_name": track.net,
                    "locked": track.locked,
                }
                if isinstance(track, LayoutTrackSegmentModel):
                    tracks.append(TrackSegment(**common))
                elif isinstance(track, LayoutTrackArcModel):
                    tracks.append(
                        TrackArc(
                            **common,
                            mid=LayoutPoint(track.mid.x, track.mid.y),
                        )
                    )
                else:  # pragma: no cover - protected by the discriminated union
                    raise TypeError(f"Unsupported track type: {type(track)}")

        vias = None
        if layout_file.vias is not None:
            vias = [
                ViaConfig(
                    location=Position(via.position.x, via.position.y, 0),
                    net_name=via.net,
                    hole_size=via.diameter,
                    drill_size=via.drill,
                )
                for via in layout_file.vias
            ]

        zones = None
        if layout_file.zones is not None:
            zones = [
                Zone(
                    net_name=zone.net,
                    layers=tuple(zone.layers),
                    outline=tuple(
                        LayoutPoint(point.x, point.y) for point in zone.outline
                    ),
                    name=zone.name,
                    clearance=zone.clearance,
                    min_thickness=zone.min_thickness,
                    priority=zone.priority,
                    fill=zone.fill,
                    locked=zone.locked,
                )
                for zone in layout_file.zones
            ]

        solder_mask_openings = None
        if layout_file.solder_mask_openings is not None:
            solder_mask_openings = [
                SolderMaskOpening(
                    outline=tuple(
                        LayoutPoint(point.x, point.y) for point in opening.outline
                    ),
                    layer=Layer[opening.layer],
                    stroke_width=opening.stroke_width,
                )
                for opening in layout_file.solder_mask_openings
            ]

        # Mutate only after the complete document has validated and converted.
        self.placement = placements
        self.placement_overrides = placement_overrides
        if tracks is not None:
            self.tracks = tracks
        if vias is not None:
            self.vias = vias
        if zones is not None:
            self.zones = zones
            # Structured zones supersede legacy full-board pours.
            self.pours = []
        if solder_mask_openings is not None:
            self.solder_mask_openings = solder_mask_openings
        return placements

    def load_placements_from_yaml(self, path: str | Path) -> Dict[str, Placement]:
        """Load a legacy placement map or a versioned layout sidecar."""
        return self.load_layout_from_yaml(path)

    def flatten(self) -> Dict[str, Tuple[ComponentLayout, cmp.Component]]:
        """
        Flatten the layout into a dictionary of component layouts.
        """
        flattened = {
            refdes: (item.layout, item.component)
            for refdes, item in self.flatten_with_provenance().items()
        }
        unused_cids = list(
            set(self.placement.keys()) - set(self.design.components.keys())
        )
        if unused_cids:
            print(
                f"WARNING: Components in layout but not used in  {self.design.name}: {unused_cids}"
            )
        return flattened

    def flatten_with_provenance(
        self,
        *,
        warn_on_fallback: bool = True,
        placement_overrides: Mapping[str, Placement] | None = None,
    ) -> Dict[str, FlattenedPlacement]:
        """Flatten hierarchy while retaining whether every placement was explicit."""

        flattened: Dict[str, FlattenedPlacement] = {}
        placement_overrides = placement_overrides or {}

        def visit(design, prefix="", parent_layout=None, parent_explicit=True):
            for cid, component in design.components.items():
                refdes = f"{prefix}_{cid}" if prefix else cid
                override = placement_overrides.get(refdes)
                if override is not None and not isinstance(
                    component, cmp.ModuleComponent
                ):
                    base_placement = design.layout.placement.get(cid)
                    override_with_id = dataclasses.replace(
                        override,
                        id=None if base_placement is None else base_placement.id,
                    )
                    local = design.layout._component_layout_for_placement(
                        cid, override_with_id
                    )
                    explicit = parent_explicit
                else:
                    local = design.layout.get_placement(
                        cid, warn_on_fallback=warn_on_fallback
                    )
                    explicit = parent_explicit and cid in design.layout.placement
                if parent_layout is not None:
                    reflect_x = parent_layout.layer is Layer.BOTTOM
                    local = ComponentLayout(
                        id=rotate_position(local.id, parent_layout.component.angle),
                        id_orientation=local.id_orientation,
                        component=transform_position(
                            local.component,
                            parent_layout.component,
                            reflect_x=reflect_x,
                        ),
                        layer=combine_layer(parent_layout.layer, local.layer),
                    )
                if isinstance(component, cmp.ModuleComponent):
                    visit(component.parent, refdes, local, explicit)
                elif isinstance(component, cmp.Component):
                    flattened[refdes] = FlattenedPlacement(
                        local,
                        component,
                        (
                            PlacementProvenance.EXPLICIT
                            if explicit
                            else PlacementProvenance.FALLBACK
                        ),
                    )
                else:
                    raise ValueError(f"Invalid component type: {type(component)}")

        visit(self.design)
        return flattened

    def flatten_silk(self) -> list[SilkLine]:
        flattened = list(self.silk)
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            module_position = module_layout.component
            reflect_x = module_layout.layer is Layer.BOTTOM
            for item in component.parent.layout.flatten_silk():
                flattened.append(
                    SilkLine(
                        start=transform_position(
                            item.start, module_position, reflect_x=reflect_x
                        ),
                        end=transform_position(
                            item.end, module_position, reflect_x=reflect_x
                        ),
                        layer=combine_layer(module_layout.layer, item.layer),
                    )
                )
        return flattened

    def flatten_tracks(
        self, *, net_name_resolver: Optional[NetNameResolver] = None
    ) -> list[Track]:
        flattened = [*self.tracks, *self._resolve_anchored_tracks()]
        if net_name_resolver is not None:
            flattened = [
                dataclasses.replace(
                    item,
                    net_name=net_name_resolver(self.design, item.net_name),
                )
                for item in flattened
            ]
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            origin = module_layout.component
            reflect_x = module_layout.layer is Layer.BOTTOM
            for item in component.parent.layout.flatten_tracks(
                net_name_resolver=net_name_resolver
            ):
                common = {
                    "start": transform_point(item.start, origin, reflect_x=reflect_x),
                    "end": transform_point(item.end, origin, reflect_x=reflect_x),
                    "width": item.width,
                    "layer": combine_copper_layer(
                        module_layout.layer, item.layer, self.layer_count
                    ),
                    "net_name": item.net_name,
                    "locked": item.locked,
                }
                if isinstance(item, TrackSegment):
                    flattened.append(TrackSegment(**common))
                elif isinstance(item, TrackArc):
                    flattened.append(
                        TrackArc(
                            **common,
                            mid=transform_point(item.mid, origin, reflect_x=reflect_x),
                        )
                    )
                else:  # pragma: no cover - protected by the Track union
                    raise TypeError(f"Unsupported track: {type(item)}")
        return flattened

    def flatten_vias(
        self, *, net_name_resolver: Optional[NetNameResolver] = None
    ) -> list[ViaConfig]:
        flattened = list(self.vias)
        if net_name_resolver is not None:
            flattened = [
                item._replace(net_name=net_name_resolver(self.design, item.net_name))
                for item in flattened
            ]
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            origin = module_layout.component
            reflect_x = module_layout.layer is Layer.BOTTOM
            for item in component.parent.layout.flatten_vias(
                net_name_resolver=net_name_resolver
            ):
                flattened.append(
                    item._replace(
                        location=transform_position(
                            item.location, origin, reflect_x=reflect_x
                        )
                    )
                )
        return flattened

    def flatten_zones(
        self, *, net_name_resolver: Optional[NetNameResolver] = None
    ) -> list[Zone]:
        flattened = list(self.zones)
        if net_name_resolver is not None:
            flattened = [
                dataclasses.replace(
                    item,
                    net_name=net_name_resolver(self.design, item.net_name),
                )
                for item in flattened
            ]
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            reflect_x = module_layout.layer is Layer.BOTTOM
            for item in component.parent.layout.flatten_zones(
                net_name_resolver=net_name_resolver
            ):
                flattened.append(
                    dataclasses.replace(
                        item,
                        layers=tuple(
                            combine_copper_layer(
                                module_layout.layer, layer, self.layer_count
                            )
                            for layer in item.layers
                        ),
                        outline=tuple(
                            transform_point(
                                point,
                                module_layout.component,
                                reflect_x=reflect_x,
                            )
                            for point in item.outline
                        ),
                    )
                )
        return flattened

    def flatten_solder_mask_openings(self) -> list[SolderMaskOpening]:
        flattened = list(self.solder_mask_openings)
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            for item in component.parent.layout.flatten_solder_mask_openings():
                flattened.append(
                    dataclasses.replace(
                        item,
                        outline=tuple(
                            transform_point(
                                point,
                                module_layout.component,
                                reflect_x=module_layout.layer is Layer.BOTTOM,
                            )
                            for point in item.outline
                        ),
                        layer=combine_layer(module_layout.layer, item.layer),
                    )
                )
        return flattened

    def flatten_pours(
        self, *, net_name_resolver: Optional[NetNameResolver] = None
    ) -> list[PourLayer]:
        flattened = list(self.pours)
        if net_name_resolver is not None:
            flattened = [
                item._replace(net_name=net_name_resolver(self.design, item.net_name))
                for item in flattened
            ]
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            for item in component.parent.layout.flatten_pours(
                net_name_resolver=net_name_resolver
            ):
                layer = item.layer
                if module_layout.layer == Layer.BOTTOM:
                    layer = self.layer_count + 1 - layer
                flattened.append(item._replace(layer=layer))
        return flattened

    def flatten_fab(self) -> list[FabLine | FabText]:
        flattened: list[FabLine | FabText] = list(self.fab)
        for cid, component in self.design.components.items():
            if not isinstance(component, cmp.ModuleComponent):
                continue
            module_layout = self.get_placement(cid)
            module_position = module_layout.component
            reflect_x = module_layout.layer is Layer.BOTTOM
            for item in component.parent.layout.flatten_fab():
                layer = combine_layer(module_layout.layer, item.layer)
                if isinstance(item, FabLine):
                    flattened.append(
                        FabLine(
                            start=transform_position(
                                item.start, module_position, reflect_x=reflect_x
                            ),
                            end=transform_position(
                                item.end, module_position, reflect_x=reflect_x
                            ),
                            layer=layer,
                        )
                    )
                elif isinstance(item, FabText):
                    flattened.append(
                        FabText(
                            text=item.text,
                            position=transform_position(
                                item.position, module_position, reflect_x=reflect_x
                            ),
                            height=item.height,
                            width=item.width,
                            thickness=item.thickness,
                            layer=layer,
                        )
                    )
                else:
                    raise TypeError(f"Unsupported fab item: {type(item)}")
        return flattened
