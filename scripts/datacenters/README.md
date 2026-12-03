# Data centers × farmland layer

These scripts build the map's second layer: U.S. data centers built beside farmland, plus sourced reports of harm to the animals next door.

| File | What it is |
| --- | --- |
| `screen_atlas.py` | Measures the land cover around every site in the PNNL IM3 Open Source Data Center Atlas and writes `data/dc_screen.json`. Atlas features whose footprints lie within about 100 m of each other are merged into one site, chaining through neighbours. A campus mapped in several parts is one feature, so it stays one site; where its parts lie in groups more than 100 m apart, `parts` lists the centre of each part, and the map measures an address's distance to the nearer of the site's centre and its nearest part. Each atlas point gets a nominal 60 m circle as its footprint (so a point merges with an outline up to about 160 m away), and `fp_kind` records what a site's footprint is made of: `"mapped"` (building or campus outlines only), `"mixed"` (outlines plus point circles) or `"point"` (point circles only). |
| `landcover.py` | Reads ESA WorldCover 2021 (10 m) from its public S3 GeoTIFFs. It returns the land-cover shares within ¼ mile and 1 mile of a footprint, and the distance to the nearest cropland field of 2 ha or more. |
| `build_layer.py` | Checks `data/dc_reports.json`, classifies each site and merges the reports. Writes `datacenters_data.js`, which the map loads, and `datacenters_farmland.csv`, the public download. It stops with a list of problems if a report is malformed, and stops if a site's land cover could not be measured. |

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

Land cover is measured outward from the facility footprint, using ESA WorldCover 2021. Every share is a share of the mapped area, and open water counts as area.

- **Borders cropland**: cropland is at least 20% of the area within ¼ mile. A site also counts if a cropland field of 2 ha or more lies within 100 m and cropland is at least 10% within ¼ mile.
- **Borders rural grassland**: the site doesn't border cropland, grassland is at least 40% within ¼ mile, and no more than 15% of the area within 1 mile is built-up. The map labels this "possible pasture".

Cropland is tested first, so a site that meets both rules is counted once, as bordering cropland.

The ¼-mile and 1-mile rings on the map are a guide. They are drawn around the site's centre as if the footprint were a circle of the same area, while the measurement follows the footprint's real outline.

## Adding a report (`data/dc_reports.json`)

A report is published by a named outlet or in a public record. Private individuals are described by their role, never named. Each report also records the operator's response. Where an outlet relays what neighbors said, or doesn't name the farm or the exact site, the summary says so.

- `atlas_match: true` attaches a report to the nearest atlas site within 0.35 mi of its centre or one of its parts. Each atlas site takes one report, and a report can't overwrite the site's measured fields.
- `loc_prec: "area"` with `loc_r` (metres) marks a report whose exact site isn't known. The marker is drawn dashed and land cover is not measured.
- `harms[]` entries have these fields:
  - `t`: one of `repro`, `death`, `distress`, `production`, `health`, `water`, `other`.
  - `sp`: species.
  - `d`: date or period.
  - `s`: summary.
  - `q`: a short quote from the source.
  - `u`, `o`, `pd`: URL (http or https only), outlet and publication date.
- `noise[]`, `actions[]` and `resp[]` entries have `d`, `s`, `u`, `o` and `pd`.
- `conf` rates how well the account is sourced, not whether the facility caused the harm.
- `qchk: "excerpt"` means the quotes have so far been checked only against search-result excerpts.
