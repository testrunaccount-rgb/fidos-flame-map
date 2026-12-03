"""Land-cover measurements around a facility footprint, from ESA WorldCover 2021 v200 (10 m).

WorldCover is read straight from its public cloud-optimized GeoTIFFs on AWS S3
(windowed HTTP range reads, no full-tile download). All 3x3-degree tiles share one
global 1/12000-degree grid, so mosaicking is pure index arithmetic.

Classes: 10 tree cover, 20 shrubland, 30 grassland, 40 cropland, 50 built-up,
60 bare/sparse, 70 snow/ice, 80 permanent water, 90 herbaceous wetland,
95 mangroves, 100 moss/lichen, 0 = no data.
"""
import math, os, warnings
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from scipy.ndimage import distance_transform_edt, label
from shapely.geometry import mapping
from shapely.ops import transform as shp_transform
from pyproj import CRS, Transformer

warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("VSI_CACHE", "TRUE")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "4")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "2")

WC_URL = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"
PX = 12000  # pixels per degree
RES = 1.0 / PX
CLASSES = {10: "tree", 20: "shrub", 30: "grass", 40: "crop", 50: "built", 60: "bare",
           70: "snow", 80: "water", 90: "wetland", 95: "mangrove", 100: "moss"}
QUARTER_MILE_M = 402.336
ONE_MILE_M = 1609.344
MIN_FIELD_M2 = 20_000  # a cropland patch must be >= 2 ha to count as a field (drops stray pixels)


def _tile_name(lat0, lon0):
    return f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}"


def read_mosaic(W, S, E, N):
    """Return (array uint8, affine transform) covering the lon/lat box on the WorldCover grid."""
    c0 = math.floor((W + 180) * PX); c1 = math.ceil((E + 180) * PX)
    r0 = math.floor((90 - N) * PX); r1 = math.ceil((90 - S) * PX)
    out = np.zeros((r1 - r0, c1 - c0), dtype=np.uint8)
    for lat0 in range(math.floor(S / 3) * 3, math.ceil(N / 3) * 3, 3):
        for lon0 in range(math.floor(W / 3) * 3, math.ceil(E / 3) * 3, 3):
            tc0 = (lon0 + 180) * PX; tr0 = (90 - (lat0 + 3)) * PX
            a0, a1 = max(c0, tc0), min(c1, tc0 + 3 * PX)
            b0, b1 = max(r0, tr0), min(r1, tr0 + 3 * PX)
            if a0 >= a1 or b0 >= b1:
                continue
            try:
                with rasterio.open(WC_URL.format(tile=_tile_name(lat0, lon0))) as src:
                    win = rasterio.windows.Window(a0 - tc0, b0 - tr0, a1 - a0, b1 - b0)
                    out[b0 - r0:b1 - r0, a0 - c0:a1 - c0] = src.read(1, window=win)
            except rasterio.errors.RasterioIOError as e:
                if "404" not in str(e):
                    raise  # a failed read is not missing data; screen_atlas retries, then records an error
                # ocean-only tiles do not exist (HTTP 404); leave as no-data
    return out, Affine(RES, 0, -180 + c0 * RES, 0, -RES, 90 - r0 * RES)


def local_crs(lon, lat):
    zone = int((lon + 180) // 6) + 1
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def measure(footprint_ll):
    """footprint_ll: shapely (Multi)Polygon in EPSG:4326. Returns dict of land-cover metrics."""
    c = footprint_ll.centroid
    utm = local_crs(c.x, c.y)
    fwd = Transformer.from_crs(4326, utm, always_xy=True).transform
    inv = Transformer.from_crs(utm, 4326, always_xy=True).transform
    fp = shp_transform(fwd, footprint_ll)
    r_q = shp_transform(inv, fp.buffer(QUARTER_MILE_M).difference(fp))
    r_1 = shp_transform(inv, fp.buffer(ONE_MILE_M).difference(fp))
    W, S, E, N = shp_transform(inv, fp.buffer(ONE_MILE_M + 60)).bounds
    arr, tf = read_mosaic(W, S, E, N)
    shape = arr.shape

    def shares(ring):
        m = ~geometry_mask([mapping(ring)], shape, tf, invert=False)
        v = arr[m]; v = v[v > 0]
        n = int(v.size)
        if not n:
            return None
        cnt = np.bincount(v, minlength=101)
        return {name: round(float(100.0 * cnt[k] / n), 1) for k, name in CLASSES.items() if cnt[k]}

    fp_mask = ~geometry_mask([mapping(footprint_ll)], shape, tf, invert=False)
    if not fp_mask.any():  # tiny footprint smaller than a pixel: use its centroid pixel
        col, row = ~tf * (c.x, c.y)
        fp_mask[min(max(int(row), 0), shape[0] - 1), min(max(int(col), 0), shape[1] - 1)] = True
    dy = RES * 110_574.0
    dx = RES * 111_320.0 * math.cos(math.radians(c.y))
    dist = distance_transform_edt(~fp_mask, sampling=(dy, dx))

    px_m2 = dx * dy

    def nearest(code, min_m2=0):
        m = (arr == code) & ~fp_mask
        if min_m2 and m.any():
            lab, n = label(m, structure=np.ones((3, 3), bool))
            sizes = np.bincount(lab.ravel())
            keep = sizes * px_m2 >= min_m2
            keep[0] = False
            m = keep[lab]
        return round(float(dist[m].min())) if m.any() else None

    return {
        "q": shares(r_q),          # within 1/4 mile of the footprint edge (% of mapped area)
        "mi": shares(r_1),         # within 1 mile
        "crop_m": nearest(40, MIN_FIELD_M2),   # metres from footprint edge to nearest cropland field >= 2 ha (None = none within ~1 mi)
        "grass_m": nearest(30, MIN_FIELD_M2),  # same for open grassland (pasture, hay, range, or large lawns)
        "fp_acres": round(fp.area / 4046.856, 1),
    }
