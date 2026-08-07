---
name: earthground-place
description: "Run and interpret the repeatable `earthground place iterate` PCB placement loop: strict KiCad export, JSON DRC, justified fingerprint waivers, courtyard-margin checks, top/bottom renders, outline utilization, and MST airwire diffs. Use while iterating a board floorplan, comparing placement revisions, filtering reviewed intrinsic footprint DRC noise, or checking that a placement is DRC- and courtyard-clean."
---

# Iterate an Earthground placement

Require `kicad-cli` on `PATH` and explicit placements for every physical part
throughout the hierarchy. Pass a Python design file:

```bash
earthground place iterate path/to/design.py
```

In a source checkout, prefer `uv run earthground place iterate ...`.

## Run the placement loop

Set the required body margin and worst-net table size when needed:

```bash
earthground place iterate path/to/design.py \
  --courtyard-gap 0.25 \
  --worst-n 15 \
  --baseline drc_waivers.yaml
```

One run performs strict export, KiCad JSON DRC, waiver filtering, courtyard-gap
analysis, top/bottom rendering, outline-utilization calculation, and total,
worst-net, and net-class MST airwire measurement. It compares these results to
the preceding run stored under `.earthground/placement/`.

Inspect the printed new/fixed DRC fingerprints, current courtyard-margin
failures, gap regressions, airwire percentage change, utilization, and both
render paths. Use the metrics and images together; a shorter airwire total does
not prove routability.

## Maintain a DRC baseline

Run once without a baseline to obtain stable fingerprints. Review the
underlying land pattern or board rule before adding a waiver:

```yaml
waivers:
  - footprint: U3
    fingerprint: 7b0d31d677f47a9a
    justification: Pad gaps match the reviewed vendor land pattern.
```

Every waiver requires the exact fingerprint and a non-empty justification.
Use `footprint` when the exception belongs to one instance. Never waive by
description substring, omit the engineering basis, or copy a baseline from an
unreviewed board. Waived violations are intentionally absent from the report;
unwaived violations always print.

## Handle failures

- Exit 0 means no unwaived DRC or courtyard-margin failures remain.
- Exit 1 means validation, export, KiCad execution, rendering, DRC, or placement
  cleanliness failed.
- Exit 2 means the design source could not be loaded.
- Fix fallback placement rather than relaxing strict export.
- Fix missing/invalid courtyards in the footprint library before relying on gap
  results.
- Preserve `.earthground/placement` when comparing consecutive edits; remove
  only a specific design's previous-state file when intentionally resetting
  the comparison baseline.
