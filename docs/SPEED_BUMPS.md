# Speed bumps and raised crossings

BeamNG.Earth raises the graded carriageway where OpenStreetMap marks a vertical
traffic-calming device, so tyres feel a real bump on the TerrainBlock (not a
sign-only prop).

This fork turns the feature **on by default** (`BNE_CALMING=on` unless you set
it off). Upstream keeps every mapped-drive switch off until you opt in.

## Source

Weekly drive shards (`drivetags.py`) plus Overture infrastructure where those
carry OSM tags. Supported values of
[`traffic_calming`](https://wiki.openstreetmap.org/wiki/Key:traffic_calming):

| Value | Role |
|-------|------|
| `bump` | Short speed bump |
| `hump` | Longer rounded speed hump |
| `table` | Speed table / raised crossing |
| `cushion` | Speed cushion |
| `dip` / `mini_bumps` / `yes` | Also shaped (see `calming.py`) |

`chicane`, `choker`, `island`, `rumble_strip`, `painted_table` do not raise the
profile here (kerbs / paint / refuge islands are elsewhere).

Turn off with `BNE_CALMING=off`.

## Implementation

- Profiles: [`server/calming.py`](../server/calming.py) (half-cosine ramps, densified
  so the ~1 m lattice samples them), applied from
  [`server/grading.py`](../server/grading.py) after hairpins / junction snaps.
- Switch / shards / paint: [`server/drivefeat.py`](../server/drivefeat.py) — triangles in GB/US/….
- Device surfaces (`calming_surface_chunks`): **cushion** muted rubber, ~1.75 m in the travel lane
  (`bne_calming_rubber`, OSM `direction=` picks the side), **table** brick/sett (`italy_cobblestone`),
  **bump / hump** black–yellow bands (`bne_calming_black` / `bne_calming_yellow`).
- Kerbed islands / chokers / chicanes: `drivefeat.tile_kerbs` when `BNE_CALMING` is on.

Restart earthd after changing the switch so revisit keys rebuild graded cells.
Look for raised zebra crossings (often `traffic_calming=table`) and residential humps.
