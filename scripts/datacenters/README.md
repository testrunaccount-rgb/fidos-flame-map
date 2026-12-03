# Data centers × farmland layer

These scripts build the map's second layer: U.S. data centers built beside farmland, plus sourced reports of harm to the animals next door.

| File | What it is |
| --- | --- |
| `screen_atlas.py` | Measures the land cover around every site in the PNNL IM3 Open Source Data Center Atlas and writes `data/dc_screen.json`. |
| `landcover.py` | Reads ESA WorldCover 2021 (10 m) from its public S3 GeoTIFFs. It returns the land-cover shares within ¼ mile and 1 mile of a footprint, and the distance to the nearest cropland field of 2 ha or more. |
| `build_layer.py` | Classifies each site and merges the curated reports in `data/dc_reports.json`. Writes `datacenters_data.js`, which the map loads, and `datacenters_farmland.csv`, the public download. |

## Rebuild

Requires Python 3.11+ with `geopandas rasterio shapely pyproj scipy numpy`, and network access to `esa-worldcover.s3.eu-central-1.amazonaws.com`.

1. **Re-screen the sites.** Only needed when the atlas changes; takes about a minute. The GeoPackage is PNNL's IM3 Open Source Data Center Atlas, v2026.02.09 here. A copy is mirrored at github.com/PorkChipmunk184/data_center_atlas_geodata.

   ```bash
   python scripts/datacenters/screen_atlas.py path/to/im3_open_source_data_center_atlas_v2026.02.09.gpkg
   ```

2. **Merge reports and write the map data.** Run this after every edit to `data/dc_reports.json`.

   ```bash
   python scripts/datacenters/build_layer.py
   ```

## Adjacency rule

Land cover is measured outward from the facility footprint, using ESA WorldCover 2021.

- **Borders cropland**: cropland is at least 20% of the land within ¼ mile. A site also counts if a cropland field of 2 ha or more lies within 100 m and cropland is at least 10% within ¼ mile.
- **Borders rural grassland**: grassland is at least 40% within ¼ mile, and no more than 15% of the land within 1 mile is built-up. The map labels this "possible pasture".

## Adding a report (`data/dc_reports.json`)

A report is published by a named outlet or in a public record. Private individuals are described by their role, never named. Each report also records the operator's response.

- `atlas_match: true` attaches a report to the nearest atlas site within 0.35 mi.
- `loc_prec: "area"` with `loc_r` (metres) marks a report whose exact site isn't known. The marker is drawn dashed and land cover is not measured.
- `harms[]` entries have these fields:
  - `t`: one of `repro`, `death`, `distress`, `production`, `health`, `water`, `other`.
  - `sp`: species.
  - `d`: date or period.
  - `s`: summary.
  - `q`: verbatim quote.
  - `u`, `o`, `pd`: URL, outlet and publication date.
- `noise[]`, `actions[]` and `resp[]` entries have `d`, `s`, `u`, `o` and `pd`.
- `conf` rates how well the account is sourced, not whether the facility caused the harm.
- `qchk: "excerpt"` means the quotes have so far been checked only against search-result excerpts.
