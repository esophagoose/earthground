# `kicad place` duplicates all module copper on every run

- **Affected version:** 0.10.12 (`b2dd666`); present for as long as `place` has written the `tracks`/`vias`/`zones` sections.
- **Component:** `earthground/tools/place_with_kicad.py`, in combination with `earthground/layout.py` and `earthground/exporters/kicad.py`.
- **Severity:** High — silently and permanently corrupts the checked-in layout YAML of any hierarchical design. Growth is unbounded across runs.

## Summary

`earthground kicad place` is hierarchy-aware for footprint placements but not for copper. Each run absorbs one more copy of every module's tracks, vias, and zones into the **top-level** design's layout YAML. Because the exporter then re-adds the modules' own copper on top of the copies already baked in, the board gains a further complete set of module copper on every subsequent run.

The design's placements are handled correctly, which makes the omission easy to miss: `prune_module_child_entries` (`place_with_kicad.py:545`, `:618`) strips module-owned refdes from `placements` before write-back. There is no equivalent prune for the three copper sections.

## Mechanism

1. **Export** — `exporters/kicad.py:173-184` writes `layout.flatten_tracks()`, `flatten_zones()`, and `flatten_vias()` to the board. Flatten returns the top design's *own* copper **plus** each module's copper transformed into board coordinates (`layout.py:543-605`).
2. **Snapshot** — `place_with_kicad.py:568` reads the whole board back from KiCad via IPC. That snapshot necessarily contains everything on the board, module-contributed copper included; nothing in the snapshot records which module a track came from.
3. **Write-back** — `place_with_kicad.py:630-631` assigns that entire flattened set to the top-level YAML's `tracks` / `vias` / `zones` keys:

   ```python
   for section in sorted(copper_changed):
       yaml_data[section] = current_copper[section]
   ```

   `yaml_data` is the document at `self.yaml_path`, which defaults to the *top-level* design file's sibling YAML (`place_with_kicad.py:58`).
4. **Next run** — `layout.py:454-459` loads those entries into `design.layout.tracks` / `.vias` / `.zones` as the top design's *own* copper. Step 1 then adds every module's copper again.

Net effect per run:

```
own_copper(n+1) = own_copper(n) + flattened_module_copper
```

The per-run increment is constant for a given hierarchy, so a given module track accumulates one additional copy per `place` invocation. Multiplicities end up uneven across a real board because they depend on how many runs each individual trace has lived through.

## Reproduction

Any design with at least one `ModuleComponent` whose module layout carries copper. Run `earthground kicad place <top_design>.py`, connect, let one poll cycle write, quit. Repeat. The `tracks` list in the top-level YAML grows by the flattened module copper count each time.

Observed on a production board (`payload_controller`, 19 module instances; `FWD1`/`FWD2` = 344 own tracks each plus nested submodules, `HSS1`/`HSS2` = 36 each), simulating the round trip in memory:

```python
d = PlaceWithKicad.load_design_from_script(pathlib.Path("payload_controller.py"))
for run in range(1, 5):
    # what the exporter writes == what KiCad reports back == what place writes to the YAML
    d.layout.tracks = d.layout.flatten_tracks()
    d.layout.vias   = d.layout.flatten_vias()
    d.layout.zones  = d.layout.flatten_zones()
```

```
start own tracks: 7293  vias: 33  zones: 18
after place run 1: tracks=8171  vias=37  zones=22
after place run 2: tracks=9049  vias=41  zones=26
after place run 3: tracks=9927  vias=45  zones=30
after place run 4: tracks=10805 vias=49  zones=34
```

Exactly `+878` tracks, `+4` vias, `+4` zones per run — the flattened contribution of the module instances.

State of that board when the bug was found:

| File | Entries | Unique | Max multiplicity |
| --- | --- | --- | --- |
| `payload_controller.yaml` tracks | 7293 | 605 | 52 |
| `payload_controller.yaml` vias | 33 | 21 | 4 |
| `payload_controller.yaml` zones | 18 | 6 | 4 |
| `Payload Controller.kicad_pcb` segments | 7286 | 911 | 52 |
| `modules/forward_converter_channel.yaml` tracks | 344 | 186 | 5 |

The module YAML is affected too when `place` is run directly on a module that itself has submodules, which makes the top-level increment grow over time as well.

## Expected behaviour

After a `place` run that changes no copper, the top-level YAML's `tracks` / `vias` / `zones` should be byte-identical to what they were before the run, and re-exporting should produce a board with the same copper count. Today both grow without bound.

## Suggested fix

Mirror what is already done for placements: before write-back, subtract the module-contributed copper from the board snapshot so the top-level YAML records only copper that the top-level design actually owns.

Concretely, in `place_with_kicad.py`, compute the module contribution from the loaded design once (it is a pure function of the module layouts and their placements):

```python
def module_copper_sections(self) -> dict[str, list[dict]]:
    """Copper contributed by module instances, in board coordinates."""
    saved = (self.design.layout.tracks, self.design.layout.vias, self.design.layout.zones)
    self.design.layout.tracks = []
    self.design.layout.vias = []
    self.design.layout.zones = []
    try:
        return self.copper_to_yaml_sections(self.design.layout)  # flatten_* now yields modules only
    finally:
        (self.design.layout.tracks, self.design.layout.vias, self.design.layout.zones) = saved
```

then filter each snapshot section against it before assigning at `:630-631`, subtracting by multiset so that a module track drawn twice on the board is not over-pruned. Matching should round coordinates to a tolerance (1e-4 mm is ample) because the flatten transform introduces float noise relative to the values KiCad reports.

Two behaviours worth deciding explicitly rather than falling out of the implementation:

- **Copper edited inside a module's area at the top level.** Once pruned by geometry, a top-level track that exactly coincides with a module track is indistinguishable from the module's own and will be dropped. This is the same class of ambiguity that `prune_module_child_entries` resolves for placements, and the same resolution (module wins) is probably right, but it should be a documented rule.
- **Routing a module's internals from the top-level board.** Users will do this. Today the copper lands in the top-level YAML and silently duplicates; after the fix it lands in the top-level YAML and stays there, diverging from the module YAML. Consider warning when top-level-owned copper falls inside a module's placement bounding box.

A regression test should assert idempotence directly: export a hierarchical design, feed the exported board's copper back in as the top-level YAML, and assert the second export's track/via/zone counts equal the first's.

## Interaction with the net-name bug

Pruning module copper out of the top-level YAML - the fix above, and the obvious manual workaround - is only safe once `flatten_*()` qualifies net names by module instance. See `flatten_copper_does_not_qualify_module_net_names.md`. Today the module's contribution is emitted on the module's *local* net names, so the copies the exporter re-adds are floating copper on invented nets rather than the correctly-scoped traces the YAML holds. Prune without fixing that and the board keeps its geometry but loses the netting. The two bugs need fixing together.

## Workaround

Give the top-level layout sole ownership of the board's copper: after loading the layout YAML, clear `tracks` / `vias` / `zones` off every nested module layout, so `flatten_*()` returns only what the top-level design owns. `place` is then idempotent and no phantom nets are created. The cost is that a module YAML no longer contributes routing to the board - which is not a real loss today, because that contribution arrives unnetted anyway.

Implemented downstream as `electrical/library/layout_copper.py::absorb_module_copper()` in the `dispatch/monorepo` repo, with `electrical/toolchain/dedupe_layout_copper.py` to repair YAMLs and boards already corrupted. Recovering `payload_controller` collapsed 7293 tracks to 608 and took KiCad DRC from 196 violations to 112 with connectivity unchanged - the 84 that disappeared were 24 `holes_co_located` (duplicate vias stacked on each other), 48 `clearance` (duplicate traces overlapping), and 12 `via_dangling`.

Note when repairing a board in place that duplicated zones differ only in priority. KiCad fills the highest-priority zone first and clips the rest around it, so the highest-priority copy is the one that decided the existing fill; keeping any other copy re-cuts the pours. Keeping first-seen instead left 30 pads unconnected across three nets.
