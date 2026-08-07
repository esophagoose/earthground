"""Placement iteration CLI."""

from __future__ import annotations

import sys

from earthground.cli.compile_project import CompileProjectError, compile_design_file
from earthground.placement import iterate_placement
from earthground.schematic import SchematicValidationError


def configure_place_workflow_parser(parser) -> None:
    commands = parser.add_subparsers(dest="place_command", required=True)
    iterate = commands.add_parser(
        "iterate", help="Export, DRC, check gaps, render, and compare placement"
    )
    iterate.add_argument("design_file", help="Python file containing the design")
    iterate.add_argument(
        "--baseline", help="YAML file of justified DRC violation waivers"
    )
    iterate.add_argument(
        "--worst-n", type=int, default=10, help="Number of worst airwire nets to show"
    )
    iterate.add_argument(
        "--courtyard-gap",
        type=float,
        default=0.0,
        help="Required courtyard margin in mm (default: 0)",
    )


def _print_summary(summary) -> None:
    airwires = summary["airwires"]
    change = airwires["change_percent"]
    change_text = ""
    if change is not None:
        change_text = f" ({change:+.1f}%)"
    print(f"total airwire: {airwires['total_mm']:.3f} mm{change_text}")
    for net, length in airwires["worst_nets_mm"].items():
        print(f"  {net}: {length:.3f} mm")
    for net_class, length in airwires["net_classes_mm"].items():
        print(f"  class {net_class}: {length:.3f} mm")
    for violation in summary["violations"]:
        footprints = ",".join(violation["footprints"]) or "board"
        marker = " NEW" if violation["fingerprint"] in summary["new_violations"] else ""
        print(
            f"DRC{marker} {violation['fingerprint']} {violation['rule']} "
            f"[{footprints}]: {violation['description']}"
        )
    if summary["fixed_violations"]:
        print("fixed DRC: " + ", ".join(summary["fixed_violations"]))
    for pair, gap in summary["courtyard_violations_mm"].items():
        print(
            f"courtyard gap {pair}: {gap:.3f} mm "
            f"(minimum {summary['minimum_courtyard_gap_mm']:.3f} mm)"
        )
    for pair, change in summary["gap_regressions_mm"].items():
        print(f"gap regression {pair}: {change:.3f} mm")
    utilization = summary["outline_utilization"]
    if utilization is not None:
        print(f"outline utilization: {utilization * 100:.1f}%")
    print(f"top render: {summary['renders']['top']}")
    print(f"bottom render: {summary['renders']['bottom']}")


def run_parsed_args(args) -> int:
    try:
        if args.worst_n <= 0:
            raise ValueError("--worst-n must be greater than zero")
        if args.courtyard_gap < 0:
            raise ValueError("--courtyard-gap must be non-negative")
        loaded = compile_design_file(args.design_file, initialize_config=True)
        summary = iterate_placement(
            loaded,
            baseline=args.baseline,
            worst_n=args.worst_n,
            minimum_courtyard_gap=args.courtyard_gap,
        )
    except CompileProjectError as exc:
        print(f"earthground place iterate: error: {exc}", file=sys.stderr)
        return 2
    except SchematicValidationError as exc:
        print(f"Placement validation failed for {exc.design_name}:", file=sys.stderr)
        for error in exc.errors:
            print(f" - {error}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"earthground place iterate: error: {exc}", file=sys.stderr)
        return 1
    _print_summary(summary)
    return 1 if summary["violations"] or summary["courtyard_violations_mm"] else 0
