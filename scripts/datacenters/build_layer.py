"""Build the map's data-center x farmland layer.

Inputs
  data/dc_screen.json   output of screen_atlas.py (every atlas site + land-cover metrics)
  data/dc_reports.json  hand-curated, source-cited reports of animal harm near data centers
Outputs
  datacenters_data.js       window.FFDC = {...}  (loaded by index.html)
  datacenters_farmland.csv  flat export of every site shown on the map

Adjacency rule (ESA WorldCover 2021, measured outward from the facility footprint edge; every
share is a share of the mapped area, open water included):
  crop  : cropland >= 20% of the area within 1/4 mile, OR a cropland field (>= 2 ha)
          within 100 m and cropland >= 10% within 1/4 mile
  grass : not "crop", and grassland >= 40% within 1/4 mile in a rural setting
          (built-up <= 15% within 1 mile)  -> possible pasture / range, labelled as such
Cropland is tested first, so a site that meets both rules is counted once, as "crop".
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

HARM_TYPES = {"repro", "death", "distress", "production", "health", "water", "other"}
KNOWN = {"id", "atlas_match", "lat", "lon", "loc_prec", "loc_r", "acres_est", "name", "operator", "parent",
         "st", "county", "city", "kind", "status", "loc", "loc_src", "animals", "names", "src", "harms",
         "noise", "actions", "resp", "note", "conf", "qchk", "reviewed"}
# Fields a report may not overwrite on the atlas site it attaches to: they are measured, not curated.
MEASURED = ("lat", "lon", "atlas_match", "lc", "acres", "adj", "atlas", "nb", "fp", "tier", "op")

def http_url(u):
    return isinstance(u, str) and re.fullmatch(r"https?://\S+", u) is not None

def validate(reports):
    """Stop the build on a malformed report. The page renders these records as they are, so one
    wrong type (a string where a list belongs) or a non-http link must never reach it."""
    errs, seen = [], set()

    def cited(where, x):
        if not isinstance(x, dict) or not isinstance(x.get("s"), str) or not x["s"].strip():
            errs.append(f"{where}: needs a text summary 's'")
            return
        if x.get("u") is not None and not http_url(x["u"]):
            errs.append(f"{where}: 'u' must be an http(s) URL, got {x['u']!r}")
        for k in ("o", "pd", "d", "q", "sp"):
            if x.get(k) is not None and not isinstance(x[k], str):
                errs.append(f"{where}: '{k}' must be text")

    if not isinstance(reports, dict) or not isinstance(reports.get("sites"), list):
        sys.exit("data/dc_reports.json is malformed:\n  it must be an object with a 'sites' list")
    for i, r in enumerate(reports["sites"]):
        rid = r.get("id") if isinstance(r, dict) else None
        w = rid if isinstance(rid, str) and rid.strip() else f"sites[{i}]"
        if w != rid:
            errs.append(f"{w}: needs a text 'id'")
            continue
        if rid in seen:
            errs.append(f"{w}: duplicate id")
        seen.add(rid)
        if set(r) - KNOWN:
            errs.append(f"{w}: unknown keys {sorted(set(r) - KNOWN)}")
        if not r.get("harms"):
            errs.append(f"{w}: needs at least one 'harms' entry")
        if not isinstance(r.get("atlas_match", False), bool):
            errs.append(f"{w}: atlas_match must be true or false")
        a = r.get("acres_est", 15)
        if not (isinstance(a, (int, float)) and not isinstance(a, bool) and 0 < a < 100_000):
            errs.append(f"{w}: acres_est must be a positive number")
        for k in ("name", "st"):
            if not isinstance(r.get(k), str) or not r[k].strip():
                errs.append(f"{w}: needs a text '{k}'")
        for k in ("operator", "parent", "county", "city", "kind", "status", "loc", "loc_src", "note",
                  "reviewed", "qchk"):
            if r.get(k) is not None and not isinstance(r[k], str):
                errs.append(f"{w}: '{k}' must be text")
        lat, lon = r.get("lat"), r.get("lon")
        if not (isinstance(lat, (int, float)) and isinstance(lon, (int, float))
                and 17 < lat < 72 and -180 < lon < -64):
            errs.append(f"{w}: lat/lon missing or outside the United States")
        for k in ("animals", "names", "src", "harms", "noise", "actions", "resp"):
            if k in r and not isinstance(r[k], list):
                errs.append(f"{w}: '{k}' must be a list")
        for k in ("animals", "names"):
            if isinstance(r.get(k), list) and not all(isinstance(x, str) for x in r[k]):
                errs.append(f"{w}: '{k}' must be a list of text")
        for u in r["src"] if isinstance(r.get("src"), list) else []:
            if not http_url(u):
                errs.append(f"{w}: every 'src' entry must be an http(s) URL, got {u!r}")
        for k in ("harms", "noise", "actions", "resp"):
            for j, x in enumerate(r[k] if isinstance(r.get(k), list) else []):
                cited(f"{w} {k}[{j}]", x)
                if k == "harms" and isinstance(x, dict) and x.get("t") not in HARM_TYPES:
                    errs.append(f"{w} harms[{j}]: 't' must be one of {sorted(HARM_TYPES)}")
        if r.get("loc_prec") not in (None, "area"):
            errs.append(f"{w}: loc_prec must be 'area' or absent")
        elif r.get("loc_prec") == "area":
            v = r.get("loc_r")
            if not (isinstance(v, (int, float)) and not isinstance(v, bool) and 1 <= v <= 50_000):
                errs.append(f"{w}: loc_prec 'area' needs loc_r in metres (1 to 50000)")
            if r.get("atlas_match"):
                errs.append(f"{w}: atlas_match and loc_prec 'area' cannot both be set")
        if r.get("conf") not in (None, "high", "medium", "low"):
            errs.append(f"{w}: conf must be high, medium or low")
    for k in ("evidence", "unverified"):
        if not isinstance(reports.get(k, []), list):
            errs.append(f"{k}: must be a list")
            continue
        for j, x in enumerate(reports.get(k, [])):
            cited(f"{k}[{j}]", x)
    for k in ("reviewed", "quotes_note", "evidence_note"):
        if reports.get(k) is not None and not isinstance(reports[k], str):
            errs.append(f"{k}: must be text")
    if errs:
        sys.exit("data/dc_reports.json is malformed:\n  " + "\n  ".join(errs))

def miles(a, b, c, d):
    r = math.pi / 180
    x = math.sin((c - a) * r / 2) ** 2 + math.cos(a * r) * math.cos(c * r) * math.sin((d - b) * r / 2) ** 2
    return 3958.8 * 2 * math.atan2(math.sqrt(x), math.sqrt(1 - x))

def site_mi(rep, s):  # as the map measures: to the site's centre or its nearest part, whichever is nearer
    return min([miles(rep["lat"], rep["lon"], s["lat"], s["lon"])] +
               [miles(rep["lat"], rep["lon"], q[0], q[1]) for q in s.get("parts", [])])

screen = json.load(open(SCREEN, encoding="utf-8"))
sites = []
for s in screen["sites"]:
    lc = s["lc"]
    if "error" in lc or lc.get("q") is None or lc.get("mi") is None:
        sys.exit(f"{s['name'] or s['osm_ids'][0]}: land cover not measured "
                 f"({lc.get('error', 'no data')}); re-run screen_atlas.py")
    ids = sorted(int(i) for i in s["osm_ids"])
    name = s["name"] or (f"{s['operator']} data center" if s["operator"] else "Unnamed data center")
    sites.append({
        "id": f"osm-{ids[0]}", "name": name, "operator": s["operator"], "st": s["st"],
        "county": s["county"], "lat": s["lat"], "lon": s["lon"], "nb": s["n_buildings"],
        # centre of each part of a site whose parts lie far apart: the map measures to the nearest of
        # these and the centre
        **({"parts": s["parts"]} if s.get("parts") else {}),
        "names": s["names"], "lc": {k: lc.get(k) for k in ("q", "mi", "crop_m", "grass_m")},
        "acres": lc.get("fp_acres"), "adj": adjacency(lc), "atlas": True,
        # "mapped" outlines only / "mixed" outlines plus a nominal 60 m circle per atlas point /
        # "point" circles only; a screen file without fp_kind is out of date and stops the build
        "fp": s["fp_kind"],
    })

# ---- merge curated reports ----
# A report either attaches to an atlas site (atlas_match), stands alone at a known site (land cover
# measured around an estimated footprint), or has loc_prec "area": the sources don't identify the exact
# site, so the marker shows the area only (radius loc_r metres) and land cover is NOT measured.
try:
    reports = json.load(open(REPORTS, encoding="utf-8"))
except FileNotFoundError:
    reports = {"sites": []}
validate(reports)
atlas_sites = list(sites)  # a report can attach only to one of these, and each takes one report
claimed = {}               # id(atlas record) -> id of the report attached to it
if any(r.get("loc_prec") != "area" and not r.get("atlas_match") for r in reports["sites"]):
    from landcover import measure
    from shapely.geometry import Point
    from shapely.ops import transform
    from pyproj import Transformer
for rep in reports["sites"]:
    if rep.get("atlas_match"):  # report is about an atlas site: attach to it
        near = [s for s in atlas_sites if site_mi(rep, s) < 0.35]
        if not near:
            sys.exit(f"{rep['id']}: atlas_match set but no atlas site within 0.35 mi")
        tgt = min(near, key=lambda s: site_mi(rep, s))
        if id(tgt) in claimed:
            sys.exit(f"{rep['id']}: the nearest atlas site already carries {claimed[id(tgt)]}; "
                     "merge the two reports into one record")
        claimed[id(tgt)] = rep["id"]
        tgt.update({k: v for k, v in rep.items() if k not in MEASURED})
        continue
    rec = dict(rep); rec.pop("atlas_match", None)
    rec.update({"atlas": False, "names": rep.get("names", []), "nb": rep.get("nb"), "fp": None})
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
                "acres": lc.get("fp_acres"), "adj": adjacency(lc), "fp": "est"})
    sites.append(rec)

dup = sorted(i for i, n in collections.Counter(s["id"] for s in sites).items() if n > 1)
if dup:
    sys.exit(f"duplicate site ids after merging reports: {dup}")

for s in sites:
    s["tier"] = "harm" if s.get("harms") else (s["adj"] or "none")
    s["op"] = norm_op(s.get("operator"))

order = {"harm": 0, "crop": 1, "grass": 2, "none": 3}
sites.sort(key=lambda s: (order[s["tier"]], s["st"], s["name"], s["id"]))  # ids are unique: a fixed order
cnt = collections.Counter(s["tier"] for s in sites)
out = {"generated": datetime.date.today().isoformat(), "rule": RULE,
       "atlas": "IM3 Open Source Data Center Atlas v2026.02.09 (PNNL; OpenStreetMap-derived, ODbL)",
       "landcover": "ESA WorldCover 2021 v200, 10 m (CC BY 4.0)",
       "n_screened": sum(1 for s in sites if s["atlas"]), "counts": cnt,
       "reports_reviewed": reports.get("reviewed"), "quotes_note": reports.get("quotes_note"),
       "evidence": reports.get("evidence", []), "evidence_note": reports.get("evidence_note"),
       "unverified": reports.get("unverified", []), "sites": sites}
with open("datacenters_data.js", "w", encoding="utf-8") as f:
    f.write("window.FFDC = " + json.dumps(out, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + ";\n")

ADJ_CSV = {"crop": "cropland", "grass": "rural grassland", "": "none"}
FP_CSV = {"mapped": "mapped building or campus outline",
          "mixed": "mapped outline plus a nominal 60 m circle around each atlas point",
          "point": "nominal 60 m circle around each atlas point", "est": "estimated"}
cols = ["id", "tier", "farmland_adjacency", "name", "operator", "state", "county", "lat", "lon",
        "footprint_acres", "footprint_basis", "cropland_pct_quarter_mile", "grassland_pct_quarter_mile", "builtup_pct_quarter_mile",
        "cropland_pct_one_mile", "grassland_pct_one_mile", "builtup_pct_one_mile",
        "nearest_cropland_field_m", "facility_type", "status", "animals_reported", "harm_types",
        "harm_summaries", "sources", "sourcing_confidence", "osm_atlas_site", "location_precision"]
with open("datacenters_farmland.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(cols)
    for s in sites:
        lc = s["lc"] or {}  # None when the location is approximate (land cover not measured)
        q, mi = lc.get("q") or {}, lc.get("mi") or {}
        def v(d, k):
            return d.get(k, 0) if s["lc"] else ""
        hs = s.get("harms") or []
        srcs = {x["u"] for a in ("harms", "noise", "actions", "resp") for x in s.get(a) or [] if x.get("u")}
        w.writerow([s["id"], s["tier"], ADJ_CSV[s["adj"]] if s["lc"] else "", s["name"], s.get("operator", ""),
                    s["st"], s.get("county", ""), s["lat"], s["lon"],
                    "" if s.get("acres") is None else s["acres"], FP_CSV.get(s.get("fp"), ""),
                    v(q, "crop"), v(q, "grass"), v(q, "built"),
                    v(mi, "crop"), v(mi, "grass"), v(mi, "built"), lc["crop_m"] if lc.get("crop_m") is not None else "",
                    s.get("kind", ""), s.get("status", ""), "; ".join(s.get("animals") or []),
                    "; ".join(sorted({h["t"] for h in hs})), " | ".join(h["s"] for h in hs),
                    " ".join(sorted(srcs | set(s.get("src") or []))), s.get("conf", ""),
                    "yes" if s["atlas"] else "no",
                    f"approximate (within ~{s['loc_r'] / 1000:g} km)" if s.get("loc_prec") == "area" else "site"])
print("sites", len(sites), dict(cnt), file=sys.stderr)
