"""One-command placement iteration and DRC baseline support."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import pathlib
import re
import shutil
import subprocess
from typing import Any

import yaml

from earthground.exporters.kicad import KicadExporter
from earthground.geometry import airwire_lengths, courtyard_bboxes


@dataclasses.dataclass(frozen=True)
class DrcViolation:
    fingerprint: str
    rule: str
    description: str
    severity: str
    footprints: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return dataclasses.asdict(self)


def _descriptions(value: Any) -> list[str]:
    if isinstance(value, dict):
        result = []
        for key, item in value.items():
            if key in {"description", "message"} and isinstance(item, str):
                result.append(item)
            elif key not in {"pos", "position", "x", "y", "uuid"}:
                result.extend(_descriptions(item))
        return result
    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(_descriptions(item))
        return result
    return []


def _footprints(value: dict) -> tuple[str, ...]:
    candidates = []
    for text in _descriptions(value):
        candidates.extend(
            re.findall(
                r"(?:Reference|Footprint|Pad of footprint)\s*[: ]\s*([A-Z][A-Z0-9_]*\d+[A-Z0-9_]*)",
                text,
                flags=re.IGNORECASE,
            )
        )
        candidates.extend(
            re.findall(
                r"\bof\s+([A-Z][A-Z0-9_]*\d+[A-Z0-9_]*)\s+on\s+",
                text,
                flags=re.IGNORECASE,
            )
        )
    for item in value.get("items", ()) if isinstance(value, dict) else ():
        if isinstance(item, dict):
            for key in ("ref", "reference", "footprint"):
                if isinstance(item.get(key), str):
                    candidates.append(item[key])
    return tuple(sorted(set(candidates)))


def parse_drc_report(path: pathlib.Path | str) -> list[DrcViolation]:
    path = pathlib.Path(path)
    document = json.loads(path.read_text(encoding="utf-8"))
    raw_violations = []
    for section in ("violations", "unconnected_items", "schematic_parity"):
        values = document.get(section, [])
        if isinstance(values, list):
            raw_violations.extend(values)
        elif values:
            raw_violations.append(values)
    if isinstance(raw_violations, dict):
        raw_violations = [
            {"type": rule, **item}
            for rule, values in raw_violations.items()
            for item in (values if isinstance(values, list) else [values])
        ]
    result = []
    for violation in raw_violations:
        if not isinstance(violation, dict):
            continue
        rule = str(
            violation.get("type")
            or violation.get("rule")
            or violation.get("category")
            or "unknown"
        )
        descriptions = _descriptions(violation)
        description = str(
            violation.get("description")
            or violation.get("message")
            or (descriptions[0] if descriptions else rule)
        )
        canonical = json.dumps(
            {
                "rule": rule,
                "descriptions": sorted(set(descriptions)),
                "footprints": _footprints(violation),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()[:16]
        result.append(
            DrcViolation(
                fingerprint=fingerprint,
                rule=rule,
                description=description,
                severity=str(violation.get("severity") or "error"),
                footprints=_footprints(violation),
            )
        )
    return sorted(result, key=lambda item: (item.rule, item.fingerprint))


def load_drc_waivers(path: pathlib.Path | str | None) -> list[dict[str, str]]:
    if path is None:
        return []
    path = pathlib.Path(path)
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = document.get("waivers", document if isinstance(document, list) else [])
    if not isinstance(entries, list):
        raise ValueError(f"{path} must contain a 'waivers' list")
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid DRC waiver in {path}: expected a mapping")
        if not entry.get("fingerprint") or not entry.get("justification"):
            raise ValueError(
                f"Every DRC waiver in {path} requires fingerprint and justification"
            )
        result.append({key: str(value) for key, value in entry.items()})
    return result


def apply_drc_waivers(
    violations: list[DrcViolation], waivers: list[dict[str, str]]
) -> list[DrcViolation]:
    def waived(violation):
        for waiver in waivers:
            if waiver["fingerprint"] != violation.fingerprint:
                continue
            footprint = waiver.get("footprint")
            if footprint is None or footprint in violation.footprints:
                return True
        return False

    return [violation for violation in violations if not waived(violation)]


def courtyard_gap_report(design) -> dict[str, float]:
    boxes = courtyard_bboxes(design)
    placements = design.layout.flatten_with_provenance(warn_on_fallback=False)
    result = {}
    for index, first_name in enumerate(sorted(boxes)):
        first = boxes[first_name]
        for second_name in sorted(boxes)[index + 1 :]:
            if (
                placements[first_name].layout.layer
                != placements[second_name].layout.layer
            ):
                continue
            second = boxes[second_name]
            dx = max(first.x1 - second.x2, second.x1 - first.x2, 0.0)
            dy = max(first.y1 - second.y2, second.y1 - first.y2, 0.0)
            if dx == 0 and dy == 0:
                overlap_x = min(first.x2, second.x2) - max(first.x1, second.x1)
                overlap_y = min(first.y2, second.y2) - max(first.y1, second.y1)
                gap = -min(overlap_x, overlap_y)
            else:
                gap = math.hypot(dx, dy)
            result[f"{first_name}|{second_name}"] = gap
    return result


def _net_class_totals(design, lengths: dict[str, float]) -> dict[str, float]:
    totals = {}
    assigned = set()
    for name, net_class in sorted(design._net_classes.items()):
        totals[name] = sum(lengths.get(net, 0.0) for net in net_class.nets)
        assigned.update(net_class.nets)
    totals["unclassified"] = sum(
        length for net, length in lengths.items() if net not in assigned
    )
    return totals


def _outline_utilization(design, boxes) -> float | None:
    outline = design.layout.outline
    area = outline.width() * outline.height()
    if area <= 0 or not boxes:
        return None
    x1 = min(box.x1 for box in boxes.values())
    y1 = min(box.y1 for box in boxes.values())
    x2 = max(box.x2 for box in boxes.values())
    y2 = max(box.y2 for box in boxes.values())
    return ((x2 - x1) * (y2 - y1)) / area


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True, text=True, capture_output=True)


def iterate_placement(
    loaded,
    *,
    baseline: pathlib.Path | str | None = None,
    worst_n: int = 10,
    minimum_courtyard_gap: float = 0.0,
) -> dict[str, object]:
    if shutil.which("kicad-cli") is None:
        raise RuntimeError("kicad-cli was not found on PATH")
    design = loaded.design
    output_directory = loaded.project_root / "generated_outputs"
    output_directory.mkdir(parents=True, exist_ok=True)
    board_path = output_directory / f"{design.name}.kicad_pcb"
    exporter = KicadExporter(design, strict_placement=True)
    exporter.save(output_folder=output_directory, overwrite=board_path.exists())

    state_directory = loaded.project_root / ".earthground" / "placement"
    state_directory.mkdir(parents=True, exist_ok=True)
    report_path = state_directory / f"{design.name}-drc.json"
    _run(
        [
            "kicad-cli",
            "pcb",
            "drc",
            "--format",
            "json",
            "--output",
            str(report_path),
            str(board_path),
        ]
    )
    violations = apply_drc_waivers(
        parse_drc_report(report_path), load_drc_waivers(baseline)
    )

    renders = {}
    for side in ("top", "bottom"):
        render_path = state_directory / f"{design.name}-{side}.png"
        _run(
            [
                "kicad-cli",
                "pcb",
                "render",
                "--side",
                side,
                "--output",
                str(render_path),
                str(board_path),
            ]
        )
        renders[side] = str(render_path)

    lengths = airwire_lengths(design)
    gaps = courtyard_gap_report(design)
    boxes = courtyard_bboxes(design)
    state_path = state_directory / f"{design.name}-previous.json"
    previous = {}
    if state_path.exists():
        previous = json.loads(state_path.read_text(encoding="utf-8"))
    previous_fingerprints = {
        item["fingerprint"] for item in previous.get("violations", [])
    }
    current_fingerprints = {item.fingerprint for item in violations}
    previous_gaps = previous.get("courtyard_gaps_mm", {})
    regressions = {
        pair: gap - previous_gaps[pair]
        for pair, gap in gaps.items()
        if pair in previous_gaps and gap < previous_gaps[pair] - 1e-9
    }
    gap_violations = {
        pair: gap for pair, gap in gaps.items() if gap < minimum_courtyard_gap - 1e-9
    }
    total = sum(lengths.values())
    previous_total = previous.get("airwires", {}).get("total_mm")
    summary = {
        "design": design.name,
        "board": str(board_path),
        "renders": renders,
        "violations": [item.as_dict() for item in violations],
        "new_violations": sorted(current_fingerprints - previous_fingerprints),
        "fixed_violations": sorted(previous_fingerprints - current_fingerprints),
        "courtyard_gaps_mm": gaps,
        "minimum_courtyard_gap_mm": minimum_courtyard_gap,
        "courtyard_violations_mm": gap_violations,
        "gap_regressions_mm": regressions,
        "outline_utilization": _outline_utilization(design, boxes),
        "airwires": {
            "total_mm": total,
            "change_percent": (
                None
                if not previous_total
                else (total - previous_total) / previous_total * 100
            ),
            "worst_nets_mm": dict(
                sorted(lengths.items(), key=lambda item: (-item[1], item[0]))[:worst_n]
            ),
            "net_classes_mm": _net_class_totals(design, lengths),
        },
    }
    state_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    return summary
