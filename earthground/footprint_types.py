import math
from enum import Enum
from typing import Dict, List, NamedTuple

import pygerber.aperture as ap_lib


class KicadFootprintRef(str, Enum):
    """An exact ``Library:Footprint`` reference from a KiCad catalog."""

    library: str
    footprint_name: str

    def __new__(cls, library: str, footprint_name: str):
        value = f"{library}:{footprint_name}"
        member = str.__new__(cls, value)
        member._value_ = value
        member.library = library
        member.footprint_name = footprint_name
        return member

    def __str__(self) -> str:
        return self.value


class Pad(NamedTuple):
    location: list
    aperture: ap_lib.Aperture


class NonPlatedHole(NamedTuple):
    """A circular, non-plated mechanical hole in a native footprint."""

    location: list
    diameter: float


# Keep the common fabrication abbreviation available at the construction site.
NPTH = NonPlatedHole


class Point(NamedTuple):
    x: float
    y: float


class BoundingBox(NamedTuple):
    x1: float
    y1: float
    x2: float
    y2: float

    def width(self) -> float:
        return self.x2 - self.x1

    def height(self) -> float:
        return self.y2 - self.y1

    def center(self) -> Point:
        return Point((self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2)

    @classmethod
    def from_height_width(
        cls, x: float, y: float, height: float, width: float
    ) -> "BoundingBox":
        return cls(x, y, x + width, y + height)


class BaseFootprint:
    def __init__(self) -> None:
        self.name = ""
        self.description = ""
        self.pads: Dict[str, Pad] = {}
        self.holes: List[NonPlatedHole] = []
        self.paste = 0  # None = no paste, 1 == 1mm reduction from pad
        self.silk = []
        self.vias: List[Point] = []

    def __str__(self):
        return self.name

    def add_pin1_marker(self, side: str = "left", clearance: float = 0.375) -> None:
        """Add a short silkscreen line beside pad 1.

        Native footprints do not receive orientation graphics from the exporter,
        so directional packages must include their own pin-1 indication.
        """
        pad = self.pads.get(1, self.pads.get("1"))
        if pad is None:
            raise ValueError("Cannot add a pin-1 marker without pad 1")

        if isinstance(pad.aperture, ap_lib.ApertureCircle):
            half_width = half_height = pad.aperture.r
        elif isinstance(pad.aperture, ap_lib.ApertureRectangle):
            angle = math.radians(pad.aperture.rotation)
            cos_angle = abs(math.cos(angle))
            sin_angle = abs(math.sin(angle))
            half_width = (
                cos_angle * pad.aperture.width / 2 + sin_angle * pad.aperture.height / 2
            )
            half_height = (
                sin_angle * pad.aperture.width / 2 + cos_angle * pad.aperture.height / 2
            )
        else:
            raise TypeError(
                f"Unsupported pad aperture for pin-1 marker: {pad.aperture!r}"
            )

        x, y = pad.location
        if side == "left":
            marker_x = x - half_width - clearance
            marker = [(marker_x, y - half_height), (marker_x, y + half_height)]
        elif side == "right":
            marker_x = x + half_width + clearance
            marker = [(marker_x, y - half_height), (marker_x, y + half_height)]
        elif side == "top":
            marker_y = y - half_height - clearance
            marker = [(x - half_width, marker_y), (x + half_width, marker_y)]
        elif side == "bottom":
            marker_y = y + half_height + clearance
            marker = [(x - half_width, marker_y), (x + half_width, marker_y)]
        else:
            raise ValueError(f"Invalid pin-1 marker side: {side!r}")
        self.silk.append(marker)

    def get_bbox(self) -> BoundingBox:
        min_x, min_y = float("inf"), float("inf")
        max_x, max_y = float("-inf"), float("-inf")
        for pad in self.pads.values():
            if isinstance(pad.aperture, ap_lib.ApertureCircle):
                r = pad.aperture.r
                hw, hh = r, r
            elif isinstance(pad.aperture, ap_lib.ApertureRectangle):
                angle = math.radians(pad.aperture.rotation)
                cos_angle = abs(math.cos(angle))
                sin_angle = abs(math.sin(angle))
                hw = (
                    cos_angle * pad.aperture.width / 2
                    + sin_angle * pad.aperture.height / 2
                )
                hh = (
                    sin_angle * pad.aperture.width / 2
                    + cos_angle * pad.aperture.height / 2
                )
            min_x = min(min_x, pad.location[0] - hw)
            min_y = min(min_y, pad.location[1] - hh)
            max_x = max(max_x, pad.location[0] + hw)
            max_y = max(max_y, pad.location[1] + hh)
        for hole in getattr(self, "holes", ()):
            radius = hole.diameter / 2
            min_x = min(min_x, hole.location[0] - radius)
            min_y = min(min_y, hole.location[1] - radius)
            max_x = max(max_x, hole.location[0] + radius)
            max_y = max(max_y, hole.location[1] + radius)
        return BoundingBox(min_x, min_y, max_x, max_y)

    def get_courtyard_bbox(self) -> BoundingBox | None:
        """Return the local courtyard bounds used by generated footprints.

        Earthground's KiCad exporter emits a 0.2 mm courtyard around the pad
        bounds for native footprints, so this is the same geometry placement
        tooling should use before export.
        """
        if not self.pads and not getattr(self, "holes", ()):
            return None
        bbox = self.get_bbox()
        return BoundingBox(
            bbox.x1 - 0.2,
            bbox.y1 - 0.2,
            bbox.x2 + 0.2,
            bbox.y2 + 0.2,
        )


class EP(NamedTuple):
    aperture: ap_lib.ApertureRectangle
    via_count: int


def get_dual_side_locations(count, width, pitch):
    """
    Generate x, y locations for footprint pads on a dual column IC.

            .-------.
        1 --|       |-- 8
        2 --|       |-- 7
        3 --|       |-- 6
        4 --|       |-- 5
            '_______'

    Args:
        count (int): Total pin count
        width (float): The width between the centers of the left and right pads
        pitch (float): The distance between each vertical pad

    Yields:
        tuple: A tuple containing the pad index and x, y coordinates of the pad location
    """
    for index in range(count):
        x_position = abs(width) / 2
        x = -x_position if index < count / 2 else x_position
        normalized_i = index % (count / 2)
        start = -pitch * ((count / 2) - 1) / 2
        y = start + normalized_i * pitch
        y = -y if index >= count / 2 else y
        yield index + 1, x, y


def get_quad_side_locations(
    count: int, width: float, pitch: float, pad: ap_lib.ApertureRectangle
):
    """
    Generate x, y locations for footprint pads on a quad column IC.

              12 11 10
              |  |  |
            .---------.
        1 --|         |-- 9
        2 --|         |-- 8
        3 --|         |-- 7
            '_________'
              |  |  |
              4  5  6

    Args:
        count (int): Total pin count
        width (float): The width between the centers of the left and right pads
        pitch (float): The distance between each vertical pad

    Yields:
        tuple: A tuple containing the pad index and x, y coordinates of the pad location
    """
    rotated = ap_lib.ApertureRectangle(
        width=pad.height,
        height=pad.width,
        radius=pad.radius,
        rotation=pad.rotation + 90,
    )
    hcount = math.floor(count / 4)
    wcount = math.ceil(count / 4)
    assert 2 * hcount + 2 * wcount == count
    constant = abs(width) / 2
    i = 1
    for sign in [-1, 1]:
        for index in range(hcount):
            x = sign * constant
            start = -pitch * (hcount - 1) / 2
            y = start + index * pitch
            y = -sign * y
            yield index + i, Pad([x, y], pad)
        i += hcount
        for index in range(wcount):
            start = -pitch * (wcount - 1) / 2
            x = start + index * pitch
            x = -sign * x
            y = -sign * constant
            yield index + i, Pad([x, y], rotated)
        i += wcount
