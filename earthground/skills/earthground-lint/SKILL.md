---
name: earthground-lint
description: Lint KiCad `.kicad_mod` footprints with `earthground lint footprints` for required name/description metadata, courtyards, pad containment, intrinsic pad-to-pad clearance, zero-size pads, and 3D-model references, with reviewable justified fingerprint waivers. Use when adding or converting footprints, auditing `.pretty` libraries, investigating blind courtyard DRC, or enforcing footprint hygiene in CI and design validation.
---

# Lint Earthground footprints

Pass one or more `.kicad_mod` files or directories. Directories are searched
recursively, so a `.pretty` library can be checked as one unit:

```bash
earthground lint footprints path/to/library.pretty
```

With no paths, the command scans the current directory. In a source checkout,
prefer `uv run earthground lint footprints ...`.

## Apply project policy

Set the intrinsic pad-clearance minimum in millimeters when the project differs
from the 0.2 mm default:

```bash
earthground lint footprints footprints/ --house-clearance 0.15
```

Treat these as errors:

- missing name or description;
- no `F.CrtYd`/`B.CrtYd` geometry;
- pads outside the courtyard;
- distinct-number pad clearance below the house minimum.

Treat zero-size pads, courtyard bounds smaller than pad bounds, and missing 3D
model references as warnings. Review warnings even though they do not make the
command fail.

For in-memory design footprints, enable the blocking subset with:

```python
design.validate(check_footprint_lint=True)
```

## Waive reviewed intrinsic geometry

Use the exact fingerprint printed by lint and record the engineering basis:

```yaml
waivers:
  - fingerprint: pad-clearance:VQFN-HR-26:1:2
    justification: Pad gaps match the reviewed vendor land pattern.
```

Then run:

```bash
earthground lint footprints footprints/ --waivers footprint_waivers.yaml
```

Every waiver requires a non-empty fingerprint and justification. Because the
fingerprint includes the footprint identity and pad pair, do not replace it
with a broad message match. Prefer repairing incorrect converted geometry over
waiving it.

## Handle failures

- Exit 0 means no unwaived errors remain; warnings may still print.
- Exit 1 means one or more footprint errors remain.
- Exit 2 means arguments, paths, footprint syntax, or waiver YAML are invalid.
- If a file starts with legacy `(module ...)`, open and resave it in a current
  KiCad Footprint Editor; changing only the root token is not a conversion.
