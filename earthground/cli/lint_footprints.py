"""CLI for Earthground footprint hygiene checks."""

from __future__ import annotations

import sys

from earthground.footprint_lint import lint_footprint_files


def configure_lint_footprints_parser(parser) -> None:
    parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Footprint files or directories (defaults to the current directory)",
    )
    parser.add_argument(
        "--house-clearance",
        type=float,
        default=0.2,
        help="Minimum intrinsic pad clearance in mm (default: 0.2)",
    )
    parser.add_argument(
        "--waivers", help="YAML file containing justified issue fingerprints"
    )


def run_parsed_args(args) -> int:
    if args.house_clearance < 0:
        print(
            "earthground lint footprints: error: clearance must be non-negative",
            file=sys.stderr,
        )
        return 2
    try:
        issues, count = lint_footprint_files(
            args.paths,
            house_clearance=args.house_clearance,
            waiver_file=args.waivers,
        )
    except Exception as exc:
        print(f"earthground lint footprints: error: {exc}", file=sys.stderr)
        return 2
    for issue in issues:
        stream = sys.stderr if issue.severity == "error" else sys.stdout
        print(issue, file=stream)
    errors = sum(issue.severity == "error" for issue in issues)
    warnings = sum(issue.severity == "warning" for issue in issues)
    print(f"Linted {count} footprints: {errors} errors, {warnings} warnings")
    return 1 if errors else 0
