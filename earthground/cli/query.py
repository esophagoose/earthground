"""Query resolved placement geometry without exporting a board."""

from __future__ import annotations

import json
import contextlib
import io
import sys

import earthground.components as cmp
from earthground.cli.compile_project import CompileProjectError, compile_design_file
from earthground.geometry import (
    airwire_lengths,
    component_courtyard_bbox,
    flattened_pads,
    union_bboxes,
)


def _bbox_dict(bbox):
    return {
        "x1": bbox.x1,
        "y1": bbox.y1,
        "x2": bbox.x2,
        "y2": bbox.y2,
        "width": bbox.width(),
        "height": bbox.height(),
    }


def query_pads(design, component_names: list[str]) -> dict[str, list[dict]]:
    all_pads = flattened_pads(design)
    missing = sorted(set(component_names) - set(all_pads))
    if missing:
        raise ValueError(
            "Unknown flattened component(s): "
            + ", ".join(missing)
            + ". Available: "
            + ", ".join(sorted(all_pads))
        )
    return {name: [pad.as_dict() for pad in all_pads[name]] for name in component_names}


def query_blocks(design) -> dict[str, dict]:
    placements = design.layout.flatten_with_provenance(warn_on_fallback=False)
    pads = flattened_pads(design)
    result = {}
    for cid, component in design.components.items():
        origin = design.layout.get_placement(cid, warn_on_fallback=False).component
        child_names = [
            name for name in placements if name == cid or name.startswith(f"{cid}_")
        ]
        boxes = []
        for name in child_names:
            item = placements[name]
            if item.component.footprint is None:
                continue
            try:
                boxes.append(component_courtyard_bbox(item.component, item.layout))
            except ValueError:
                continue
        bbox = union_bboxes(boxes)

        port_nets: dict[str, str] = {}
        if isinstance(component, cmp.ModuleComponent):
            module = component.parent
            for port_name in module.port.names:
                pin = module.port[port_name]
                net = module.pin_to_net.get(pin)
                if net is not None:
                    port_nets[port_name] = net.name
        connected = []
        for name in child_names:
            for pad in pads.get(name, ()):
                ports = [port for port, net in port_nets.items() if pad.net == net]
                if not isinstance(component, cmp.ModuleComponent) or ports:
                    item = pad.as_dict()
                    item["component"] = name
                    if ports:
                        item["ports"] = ports
                    connected.append(item)

        block = {
            "origin": {"x": origin.x, "y": origin.y},
            "rotation": origin.angle,
            "layer": design.layout.get_placement(
                cid, warn_on_fallback=False
            ).layer.name,
            "courtyard_bbox": _bbox_dict(bbox) if bbox is not None else None,
            "origin_offset": None,
            "port_connected_pads": connected,
        }
        if bbox is not None:
            center = bbox.center()
            block["origin_offset"] = {
                "x": origin.x - center.x,
                "y": origin.y - center.y,
            }
        result[cid] = block
    return result


def query_design(design, *, pads=None, blocks=False, airwires=False) -> dict:
    result: dict[str, object] = {"design": design.name}
    if pads is not None:
        result["pads"] = query_pads(design, pads)
    if blocks:
        result["blocks"] = query_blocks(design)
    if airwires:
        lengths = airwire_lengths(design)
        result["airwires"] = {
            "total_mm": sum(lengths.values()),
            "nets_mm": lengths,
        }
    return result


def configure_query_parser(parser) -> None:
    parser.add_argument(
        "design_file", help="Python file containing an Earthground design"
    )
    parser.add_argument(
        "--pads",
        help="Comma-separated flattened component names whose pads should be reported",
    )
    parser.add_argument(
        "--blocks", action="store_true", help="Report every top-level placement block"
    )
    parser.add_argument(
        "--airwires", action="store_true", help="Report per-net MST airwire lengths"
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON"
    )


def _print_text(result: dict) -> None:
    for component, pads in result.get("pads", {}).items():
        print(component)
        for pad in pads:
            center = pad["center"]
            size = pad["size"]
            print(
                f"  pad {pad['pad']}: ({center['x']:.6f}, {center['y']:.6f}) mm "
                f"{size['width']:.6f}x{size['height']:.6f} "
                f"net={pad['net'] or '-'} layer={pad['layer']}"
            )
    for name, block in result.get("blocks", {}).items():
        bbox = block["courtyard_bbox"]
        bbox_text = "no courtyard"
        if bbox is not None:
            bbox_text = (
                f"({bbox['x1']:.3f}, {bbox['y1']:.3f})-"
                f"({bbox['x2']:.3f}, {bbox['y2']:.3f})"
            )
        origin = block["origin"]
        print(
            f"{name}: origin=({origin['x']:.3f}, {origin['y']:.3f}) "
            f"rotation={block['rotation']:.3f} layer={block['layer']} bbox={bbox_text}"
        )
    if "airwires" in result:
        print(f"total airwire: {result['airwires']['total_mm']:.3f} mm")
        for net, length in sorted(
            result["airwires"]["nets_mm"].items(),
            key=lambda item: (-item[1], item[0]),
        ):
            print(f"  {net}: {length:.3f} mm")


def run_parsed_args(args) -> int:
    if args.pads is None and not args.blocks and not args.airwires:
        print(
            "earthground query: error: select --pads, --blocks, or --airwires",
            file=sys.stderr,
        )
        return 2
    try:
        if args.json:
            # Design modules are ordinary Python and some legacy designs print
            # during import. Keep --json machine-readable despite those side
            # effects.
            with contextlib.redirect_stdout(io.StringIO()):
                loaded = compile_design_file(args.design_file)
        else:
            loaded = compile_design_file(args.design_file)
        names = None
        if args.pads is not None:
            names = [name.strip() for name in args.pads.split(",") if name.strip()]
            if not names:
                raise ValueError("--pads requires at least one component name")
        result = query_design(
            loaded.design,
            pads=names,
            blocks=args.blocks,
            airwires=args.airwires,
        )
    except (CompileProjectError, ValueError) as exc:
        print(f"earthground query: error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"earthground query failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        _print_text(result)
    return 0
