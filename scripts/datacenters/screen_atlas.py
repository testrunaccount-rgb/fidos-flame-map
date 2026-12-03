"""Screen every data-center site in the IM3 Open Source Data Center Atlas for nearby farmland.

Input : IM3 Open Source Data Center Atlas GeoPackage (PNNL; derived from OpenStreetMap, ODbL).
Output: data/dc_screen.json — one record per physical site with ESA WorldCover land-cover metrics.

Sites: atlas features (points, buildings, campuses) whose footprints lie within ~100 m of each
other are merged into one site, chaining through neighbours; a multi-part campus is one feature, so all
of it, and everything near any of its parts, is one site. A point has no mapped outline, so it gets a nominal 60 m-radius
footprint. fp_kind says what a site's footprint is made of: "mapped" (outlines only), "mixed"
(outlines plus nominal circles for points) or "point" (nominal circles only). Where a site's footprint
lies in groups of parts more than ~100 m apart, "parts" lists the centre of every part, so the map can also
measure an address's distance to the nearest one, not only to a centre between them.

usage: python scripts/datacenters/screen_atlas.py path/to/im3_open_source_data_center_atlas_v2026.02.09.gpkg
"""
import json, sys, collections, time
from concurrent.futures import ThreadPoolExecutor, as_completed
import geopandas as gpd, numpy as np, pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely.ops import unary_union
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from landcover import measure

GPKG = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "data/dc_screen.json"
JOIN_M = 50  # features within 2 x JOIN_M (~100 m) of each other merge into one site

parts = []
for lyr in ("point", "building", "campus"):
    g = gpd.read_file(GPKG, layer=lyr); g["layer"] = lyr; parts.append(g)
atlas = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)
atlas = atlas.drop_duplicates(subset=["layer", "id"]).reset_index(drop=True)  # county-straddling dupes
bad = atlas.geometry.isna() | atlas.geometry.is_empty
if bad.any():  # a feature with no geometry can be neither placed nor measured
    print(f"skipping {int(bad.sum())} atlas feature(s) with no geometry: {sorted(atlas.id[bad].astype(str))}",
          file=sys.stderr)
    atlas = atlas[~bad].reset_index(drop=True)

alb = atlas.to_crs(5070)
fp = alb.geometry.where(alb.geom_type != "Point", alb.geometry.buffer(60))
# Link every pair of features whose footprints lie within 2 x JOIN_M of each other; each connected group
# is one site. Grouping whole features matters for multi-part campuses: assigning features to merged
# buffer areas instead split Project Alluvion, whose two parts lie 127 m apart, into two sites.
i, j = fp.sindex.query(fp, predicate="dwithin", distance=2 * JOIN_M)
atlas["site"] = connected_components(coo_matrix((np.ones(len(i)), (i, j)), shape=(len(fp), len(fp))),
                                     directed=False)[1]

def pick(vals):
    vals = [v for v in vals if isinstance(v, str) and v.strip()]
    return collections.Counter(vals).most_common(1)[0][0] if vals else ""

sites = []
for sid, grp in atlas.groupby("site"):
    foot_alb = unary_union(list(fp.loc[grp.index]))
    foot_ll = gpd.GeoSeries([foot_alb], crs=5070).to_crs(4326).iloc[0]
    camp = grp[grp.layer == "campus"]
    name = pick(camp.name) or pick(grp.name)
    c = foot_ll.centroid
    # parts in groups more than 2 x JOIN_M apart, grouped as sites are (only a campus mapped in pieces far apart)
    pa = gpd.GeoSeries(list(getattr(foot_alb, "geoms", [foot_alb])))
    a, b = pa.sindex.query(pa, predicate="dwithin", distance=2 * JOIN_M)
    far = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(len(pa), len(pa))),
                               directed=False)[0] > 1
    sites.append({
        "sid": int(sid), "name": name, "operator": pick(grp.operator),
        "st": pick(grp.state_abb), "county": pick(grp.county),
        "lat": round(c.y, 5), "lon": round(c.x, 5),
        **({"parts": [[round(q.centroid.y, 5), round(q.centroid.x, 5)] for q in foot_ll.geoms]} if far else {}),
        "n_features": int(len(grp)), "n_buildings": int((grp.layer == "building").sum()),
        # what the footprint is made of: outlines only, outlines plus point circles, or point circles only
        "fp_kind": (lambda pt: "point" if pt.all() else "mixed" if pt.any() else "mapped")(
            alb.geom_type.loc[grp.index] == "Point"),
        "osm_ids": sorted(set(grp.id.astype(str)))[:40],
        "names": sorted({n for n in grp.name if isinstance(n, str) and n.strip()})[:12],
        "_foot": foot_ll,
    })
print(len(atlas), "atlas features ->", len(sites), "sites", file=sys.stderr)

t0 = time.time(); done = 0
def work(s):
    for attempt in range(3):
        try:
            return s, measure(s["_foot"])
        except Exception as e:  # transient HTTP errors
            err = e; time.sleep(3 * (attempt + 1))
    return s, {"error": str(err)[:200]}

with ThreadPoolExecutor(max_workers=6) as ex:
    for fut in as_completed([ex.submit(work, s) for s in sites]):
        s, m = fut.result(); s["lc"] = m; done += 1
        if done % 50 == 0:
            print(f"{done}/{len(sites)}  {time.time()-t0:.0f}s", file=sys.stderr)

for s in sites:
    s.pop("_foot")
sites.sort(key=lambda s: s["sid"])
json.dump({"source": GPKG.rsplit("/", 1)[-1], "join_m": JOIN_M, "sites": sites}, open(OUT, "w", encoding="utf-8"), indent=0)
print("wrote", OUT, len(sites), "sites", f"{time.time()-t0:.0f}s", file=sys.stderr)
