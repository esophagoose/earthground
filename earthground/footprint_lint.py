"""Footprint hygiene and intrinsic-clearance checks."""

from __future__ import annotations

import dataclasses
import itertools
import math
import pathlib
from typing import Iterable

import pygerber.aperture as ap_lib
import yaml

from earthground.footprint_types import BoundingBox
from earthground.importers.kicad import KicadFootprint


@dataclasses.dataclass(frozen=True)
class FootprintLintIssue:
    severity: str
    check: str
    footprint: str
    message: str
    fingerprint: str
    path: str | None = None

    def __str__(self) -> str:
        location = f"{self.path}: " if self.path else ""
        return f"{location}{self.severity.upper()} [{self.check}] {self.message}"


def _rotated_pad_bbox(x, y, width, height, rotation) -> BoundingBox:
    angle = math.radians(rotation)
    half_width = abs(math.cos(angle)) * width / 2 + abs(math.sin(angle)) * height / 2
    half_height = abs(math.sin(angle)) * width / 2 + abs(math.cos(angle)) * height / 2
    return BoundingBox(x - half_width, y - half_height, x + half_width, y + half_height)


def _pads(footprint) -> list[tuple[str, BoundingBox, float, float]]:
    if isinstance(footprint, KicadFootprint):
        result = []
        for pad in footprint.footprint.pads:
            if pad.pad_type == "np_thru_hole" or not pad.number:
                continue
            at = pad.at
            x, y, angle = (0.0, 0.0, 0.0) if at is None else (at.x, at.y, at.angle)
            width = 0.0 if pad.size is None else pad.size.width
            height = 0.0 if pad.size is None else pad.size.height
            result.append(
                (
                    str(pad.number),
                    _rotated_pad_bbox(x, y, width, height, angle),
                    width,
                    height,
                )
            )
        return result
    result = []
    for number, pad in footprint.pads.items():
        aperture = pad.aperture
        if isinstance(aperture, ap_lib.ApertureCircle):
            width = height = aperture.diameter
            angle = 0.0
        elif isinstance(aperture, ap_lib.ApertureRectangle):
            width, height, angle = aperture.width, aperture.height, aperture.rotation
        else:
            continue
        result.append(
            (
                str(number),
                _rotated_pad_bbox(
                    pad.location[0], pad.location[1], width, height, angle
                ),
                width,
                height,
            )
        )
    return result


def _clearance(first: BoundingBox, second: BoundingBox) -> float:
    dx = max(first.x1 - second.x2, second.x1 - first.x2, 0.0)
    dy = max(first.y1 - second.y2, second.y1 - first.y2, 0.0)
    return math.hypot(dx, dy)


def _contains(outer: BoundingBox, inner: BoundingBox, tolerance=1e-6) -> bool:
    return (
        inner.x1 >= outer.x1 - tolerance
        and inner.y1 >= outer.y1 - tolerance
        and inner.x2 <= outer.x2 + tolerance
        and inner.y2 <= outer.y2 + tolerance
    )


def lint_footprint(
    footprint,
    *,
    house_clearance: float = 0.2,
    path: str | None = None,
    has_3d_model: bool | None = None,
) -> list[FootprintLintIssue]:
    name = getattr(footprint, "name", "") or "<unnamed>"
    issues: list[FootprintLintIssue] = []

    def add(severity, check, message, suffix=""):
        fingerprint = f"{check}:{name}{':' + suffix if suffix else ''}"
        issues.append(
            FootprintLintIssue(severity, check, name, message, fingerprint, path=path)
        )

    if not getattr(footprint, "name", ""):
        add("error", "metadata-name", "footprint is missing a name")
    if not getattr(footprint, "description", ""):
        add("error", "metadata-description", f"{name} is missing a description")

    pads = _pads(footprint)
    courtyard = footprint.get_courtyard_bbox()
    if courtyard is None:
        add("error", "courtyard-missing", f"{name} has no courtyard")
    else:
        outside = [
            number for number, bbox, _, _ in pads if not _contains(courtyard, bbox)
        ]
        if outside:
            joined = ",".join(sorted(outside))
            add(
                "error",
                "pads-outside-courtyard",
                f"{name} pads outside courtyard: {', '.join(sorted(outside))}",
                joined,
            )
            add(
                "warning",
                "courtyard-smaller-than-pads",
                f"{name} courtyard does not contain the pad bounding box",
            )

    for number, _, width, height in pads:
        if width <= 0 or height <= 0:
            add(
                "warning", "zero-size-pad", f"{name} pad {number} has zero size", number
            )

    for first, second in itertools.combinations(pads, 2):
        first_number, first_bbox, _, _ = first
        second_number, second_bbox, _, _ = second
        if first_number == second_number:
            continue
        clearance = _clearance(first_bbox, second_bbox)
        if clearance + 1e-9 < house_clearance:
            pad_pair = ":".join(sorted((first_number, second_number)))
            add(
                "error",
                "pad-clearance",
                f"{name} pads {first_number}/{second_number} have "
                f"{clearance:.3f} mm clearance (minimum {house_clearance:.3f} mm)",
                pad_pair,
            )

    if has_3d_model is False:
        add("warning", "model-missing", f"{name} has no 3D model reference")
    return issues


def _load_waivers(path: pathlib.Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = document.get("waivers", document if isinstance(document, list) else [])
    if not isinstance(entries, list):
        raise ValueError(f"{path} must contain a 'waivers' list")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid waiver in {path}: expected a mapping")
        fingerprint = entry.get("fingerprint")
        justification = entry.get("justification")
        if not fingerprint or not justification:
            raise ValueError(
                f"Every waiver in {path} requires fingerprint and justification"
            )
        result[str(fingerprint)] = str(justification)
    return result


def find_footprint_files(paths: Iterable[str | pathlib.Path]) -> list[pathlib.Path]:
    result = []
    for raw_path in paths:
        path = pathlib.Path(raw_path).expanduser()
        if path.is_file() and path.suffix == ".kicad_mod":
            result.append(path)
        elif path.is_dir():
            result.extend(path.rglob("*.kicad_mod"))
        else:
            raise FileNotFoundError(f"Footprint path not found: {path}")
    return sorted({path.resolve() for path in result})


def lint_footprint_files(
    paths: Iterable[str | pathlib.Path],
    *,
    house_clearance: float = 0.2,
    waiver_file: str | pathlib.Path | None = None,
) -> tuple[list[FootprintLintIssue], int]:
    waiver_path = pathlib.Path(waiver_file) if waiver_file is not None else None
    waivers = _load_waivers(waiver_path)
    issues = []
    files = find_footprint_files(paths)
    for path in files:
        text = path.read_text(encoding="utf-8")
        footprint = KicadFootprint(path.parent.stem, path.stem, text)
        footprint.description = footprint.footprint.description or ""
        file_issues = lint_footprint(
            footprint,
            house_clearance=house_clearance,
            path=str(path),
            has_3d_model="(model " in text,
        )
        issues.extend(
            issue for issue in file_issues if issue.fingerprint not in waivers
        )
    return issues, len(files)
