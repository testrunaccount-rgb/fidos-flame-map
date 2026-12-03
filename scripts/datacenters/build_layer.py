"""Build the map's data-center x farmland layer.

Inputs
  data/dc_screen.json   output of screen_atlas.py (every atlas site + land-cover metrics)
  data/dc_reports.json  hand-curated, source-cited reports of animal harm near data centers
Outputs
  datacenters_data.js       window.FFDC = {...}  (loaded by index.html)
  datacenters_farmland.csv  flat export of every site shown on the map

Adjacency rule (ESA WorldCover 2021, measured from the facility footprint edge):
  crop  : cropland >= 20% of the area within 1/4 mile, OR a cropland field (>= 2 ha)
          within 100 m and cropland >= 10% within 1/4 mile
  grass : otherwise, grassland >= 40% within 1/4 mile in a rural setting
          (built-up <= 15% within 1 mile)  -> possible pasture / range, labelled as such
"""
import csv, json, math, re, sys, datetime, collections
sys.path.insert(0, __file__.rsplit("/", 1)[0])

SCREEN, REPORTS = "data/dc_screen.json", "data/dc_reports.json"
RULE = {"crop_q_pct": 20, "crop_field_m": 100, "crop_q_pct_with_field": 10,
        "grass_q_pct": 40, "grass_max_built_mi_pct": 15, "min_field_ha": 2}

OPS = [  # normalise operator spellings for the filter
    (r"amazon|\baws\b", "Amazon Web Services"), (r"\bmeta\b|facebook", "Meta"),
    (r"microsoft", "Microsoft"), (r"google", "Google"), (r"\bapple\b", "Apple"),
    (r"quality technology|\bqts\b", "QTS"), (r"digital realty", "Digital Realty"),
    (r"equinix", "Equinix"), (r"cyrusone", "CyrusOne"), (r"oracle", "Oracle"),
    (r"applied digital", "Applied Digital"), (r"sabey", "Sabey Data Centers"),
    (r"aligned", "Aligned Data Centers"), (r"vantage", "Vantage Data Centers"),
    (r"\bcompass\b", "Compass Datacenters"), (r"stack infra", "STACK Infrastructure"),
]

def norm_op(op):
    for pat, name in OPS:
        if re.search(pat, op or "", re.I):
            return name
    return (op or "").strip()

def adjacency(lc):
    q, mi = lc.get("q") or {}, lc.get("mi") or {}
    crop, grass = q.get("crop", 0), q.get("grass", 0)
    field = lc.get("crop_m")
    if crop >= RULE["crop_q_pct"] or (field is not None and field <= RULE["crop_field_m"]
                                       and crop >= RULE["crop_q_pct_with_field"]):
        return "crop"
    if grass >= RULE["grass_q_pct"] and mi.get("built", 0) <= RULE["grass_max_built_mi_pct"]:
        return "grass"
    return ""

def miles(a, b, c, d):
    r = math.pi / 180
    x = math.sin((c - a) * r / 2) ** 2 + math.cos(a * r) * math.cos(c * r) * math.sin((d - b) * r / 2) ** 2
    return 3958.8 * 2 * math.atan2(math.sqrt(x), math.sqrt(1 - x))

screen = json.load(open(SCREEN))
sites = []
for s in screen["sites"]:
    lc = s["lc"]
    ids = sorted(int(i) for i in s["osm_ids"])
    name = s["name"] or (f"{s['operator']} data center" if s["operator"] else "Unnamed data center")
    sites.append({
        "id": f"osm-{ids[0]}", "name": name, "operator": s["operator"], "st": s["st"],
        "county": s["county"], "lat": s["lat"], "lon": s["lon"], "nb": s["n_buildings"],
        "names": s["names"], "lc": {k: lc.get(k) for k in ("q", "mi", "crop_m", "grass_m")},
        "acres": lc.get("fp_acres"), "adj": adjacency(lc), "atlas": True,
    })

# ---- merge curated reports ----
# A report either attaches to an atlas site (atlas_match), stands alone at a known site (land cover
# measured around an estimated footprint), or has loc_prec "area": the sources don't identify the exact
# site, so the marker shows the area only (radius loc_r metres) and land cover is NOT measured.
try:
    reports = json.load(open(REPORTS))
except FileNotFoundError:
    reports = {"sites": []}
if any(r.get("loc_prec") != "area" and not r.get("atlas_match") for r in reports["sites"]):
    from landcover import measure
    from shapely.geometry import Point
    from shapely.ops import transform
    from pyproj import Transformer
for rep in reports["sites"]:
    near = [s for s in sites if miles(rep["lat"], rep["lon"], s["lat"], s["lon"]) < 0.35]
    if rep.get("atlas_match"):  # report is about an atlas site: attach to it
        if not near:
            sys.exit(f"{rep['id']}: atlas_match set but no atlas site within 0.35 mi")
        tgt = min(near, key=lambda s: miles(rep["lat"], rep["lon"], s["lat"], s["lon"]))
        tgt.update({k: v for k, v in rep.items() if k not in ("lat", "lon", "atlas_match")})
        tgt["id"] = rep["id"]
        continue
    rec = dict(rep); rec.pop("atlas_match", None)
    rec.update({"atlas": False, "names": rep.get("names", []), "nb": rep.get("nb")})
    if rep.get("loc_prec") == "area":
        rec.update({"lc": None, "acres": None, "adj": ""})
        sites.append(rec)
        continue
    # standalone record at a known site: measure land cover around a nominal circular footprint
    rad = math.sqrt(rep.get("acres_est", 15) * 4046.856 / math.pi)
    utm = Transformer.from_crs(4326, 3857, always_xy=True)
    k = 1 / math.cos(math.radians(rep["lat"]))  # web-mercator scale factor
    fp = transform(Transformer.from_crs(3857, 4326, always_xy=True).transform,
                   transform(utm.transform, Point(rep["lon"], rep["lat"])).buffer(rad * k))
    lc = measure(fp)
    rec.update({"lc": {k2: lc.get(k2) for k2 in ("q", "mi", "crop_m", "grass_m")},
                "acres": rep.get("acres_est"), "adj": adjacency(lc)})
    sites.append(rec)

for s in sites:
    s["tier"] = "harm" if s.get("harms") else (s["adj"] or "none")
    s["op"] = norm_op(s.get("operator"))

order = {"harm": 0, "crop": 1, "grass": 2, "none": 3}
sites.sort(key=lambda s: (order[s["tier"]], s["st"], s["name"]))
cnt = collections.Counter(s["tier"] for s in sites)
out = {"generated": datetime.date.today().isoformat(), "rule": RULE,
       "atlas": "IM3 Open Source Data Center Atlas v2026.02.09 (PNNL; OpenStreetMap-derived, ODbL)",
       "landcover": "ESA WorldCover 2021 v200, 10 m (CC BY 4.0)",
       "n_screened": sum(1 for s in sites if s["atlas"]), "counts": cnt,
       "reports_reviewed": reports.get("reviewed"), "quotes_note": reports.get("quotes_note"),
       "evidence": reports.get("evidence", []), "evidence_note": reports.get("evidence_note"),
       "unverified": reports.get("unverified", []), "sites": sites}
with open("datacenters_data.js", "w") as f:
    f.write("window.FFDC = " + json.dumps(out, separators=(",", ":"), ensure_ascii=False) + ";\n")

cols = ["id", "tier", "name", "operator", "state", "county", "lat", "lon", "footprint_acres",
        "cropland_pct_quarter_mile", "grassland_pct_quarter_mile", "builtup_pct_quarter_mile",
        "cropland_pct_one_mile", "grassland_pct_one_mile", "builtup_pct_one_mile",
        "nearest_cropland_field_m", "facility_type", "status", "animals_reported", "harm_types",
        "harm_summaries", "sources", "sourcing_confidence", "osm_atlas_site", "location_precision"]
with open("datacenters_farmland.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(cols)
    for s in sites:
        lc = s["lc"] or {}  # None when the location is approximate (land cover not measured)
        q, mi = lc.get("q") or {}, lc.get("mi") or {}
        def v(d, k):
            return d.get(k, 0) if s["lc"] else ""
        hs = s.get("harms") or []
        srcs = {x["u"] for a in ("harms", "noise", "actions", "resp") for x in s.get(a) or [] if x.get("u")}
        w.writerow([s["id"], s["tier"], s["name"], s.get("operator", ""), s["st"], s.get("county", ""),
                    s["lat"], s["lon"], s.get("acres") or "", v(q, "crop"), v(q, "grass"), v(q, "built"),
                    v(mi, "crop"), v(mi, "grass"), v(mi, "built"), lc["crop_m"] if lc.get("crop_m") is not None else "",
                    s.get("kind", ""), s.get("status", ""), "; ".join(s.get("animals", [])),
                    "; ".join(sorted({h["t"] for h in hs})), " | ".join(h["s"] for h in hs),
                    " ".join(sorted(srcs | set(s.get("src", [])))), s.get("conf", ""),
                    "yes" if s["atlas"] else "no",
                    f"approximate (within ~{s['loc_r'] / 1000:g} km)" if s.get("loc_prec") == "area" else "site"])
print("sites", len(sites), dict(cnt), file=sys.stderr)
