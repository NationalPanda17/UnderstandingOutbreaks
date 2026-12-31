"""Reference data: countries (ISO 3166), population, boundaries, and the offline gazetteer.

All reference data carries provenance like any other record. Nothing here calls a geocoding service.
"""
from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from collections import defaultdict

from .core import Fetch, SchemaChange, archive_raw, http_get, load_yaml, CONFIG

WHO_REGION_BY_CONTINENT = {"AF": "Africa", "AS": "Asia", "EU": "Europe", "NA": "North America", "SA": "South America",
                           "OC": "Oceania", "AN": "Antarctica"}


from .subnational import simplify_geometry  # noqa: E402


def fetch_reference(registry: dict) -> dict[str, Fetch]:
    out = {}
    for ds in load_yaml(CONFIG / "datasets.yaml")["reference"]:
        content, headers = http_get(ds["url"])
        out[ds["id"]] = archive_raw(ds, registry, ds["url"], content, headers)
    return out


def parse_countryinfo(content: bytes) -> list[dict]:
    rows = []
    for line in content.decode("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        p = line.split("\t")
        if len(p) < 18:
            raise SchemaChange("GeoNames countryInfo: unexpected column count", expected=["19 tab columns"], found=[str(len(p))])
        rows.append({"iso2": p[0], "iso3": p[1], "m49": p[2].zfill(3), "name": p[4], "capital": p[5], "area_km2": float(p[6] or 0),
                     "continent": p[8], "neighbours_iso2": [n for n in p[17].split(",") if n]})
    return rows


def parse_worldbank_population(content: bytes) -> dict[str, dict]:
    doc = json.loads(content)
    if not isinstance(doc, list) or len(doc) < 2 or not isinstance(doc[1], list):
        raise SchemaChange("World Bank: expected [meta, rows]", expected=["[meta, rows]"], found=[type(doc).__name__])
    out = {}
    for r in doc[1]:
        iso3, v = r.get("countryiso3code"), r.get("value")
        if iso3 and v is not None and len(iso3) == 3:
            out[iso3] = {"population": int(v), "year": int(r["date"])}
    return out


def _ring_area_centroid(ring: list) -> tuple[float, float, float]:
    a = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        cr = x0 * y1 - x1 * y0
        a += cr
        cx += (x0 + x1) * cr
        cy += (y0 + y1) * cr
    if abs(a) < 1e-12:
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        return 0.0, sum(xs) / len(xs), sum(ys) / len(ys)
    return a / 2, cx / (3 * a), cy / (3 * a)


def _polys(geom: dict) -> list:
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def _crossings(poly: list, y: float) -> list[float]:
    """Where a horizontal line crosses the outlines of a polygon, holes included, from west to east."""
    xs = []
    for ring in poly:
        for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
            if (y0 > y) != (y1 > y):
                xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    return sorted(xs)


def point_in(geom: dict, x: float, y: float) -> bool:
    return any(sum(c <= x for c in _crossings(p, y)) % 2 == 1 for p in _polys(geom))


def polygon_centroid(geom: dict) -> tuple[float, float]:
    """A point inside the largest polygon part: its centroid, or the middle of the widest stretch when the centroid of a
    curved or ring-shaped country falls outside it (planar approximation; adequate for a country label point)."""
    best = max(_polys(geom), key=lambda p: abs(_ring_area_centroid([tuple(q[:2]) for q in p[0]])[0]))
    best = [[tuple(q[:2]) for q in ring] for ring in best]
    _, x, y = _ring_area_centroid(best[0])
    if not point_in({"type": "Polygon", "coordinates": best}, round(x, 3), round(y, 3)):
        ys = [q[1] for q in best[0]]
        spans = []
        for i in range(1, 40):
            yy = min(ys) + (max(ys) - min(ys)) * i / 40
            cr = _crossings(best, yy)
            spans += [(b - a, (a + b) / 2, yy) for a, b in zip(cr[::2], cr[1::2])]
        if spans:
            _, x, y = max(spans)
    return round(x, 3), round(y, 3)


# Natural Earth's own code -> the code this site's sources use. Only for places that have one.
NE_CODE = {"KOS": "XKX"}


def _shapes(content: bytes, need: tuple[str, ...]):
    import shapefile  # pyshp

    with zipfile.ZipFile(io.BytesIO(content)) as z:
        names = z.namelist()
        shp = next((n for n in names if n.endswith(".shp")), None)
        dbf = next((n for n in names if n.endswith(".dbf")), None)
        if not shp or not dbf:
            raise SchemaChange("Natural Earth: .shp/.dbf missing", expected=[".shp", ".dbf"], found=names)
        rd = shapefile.Reader(shp=io.BytesIO(z.read(shp)), dbf=io.BytesIO(z.read(dbf)), encoding="utf-8")
    fields = [f[0] for f in rd.fields[1:]]
    for n in need:
        if n not in fields:
            raise SchemaChange("Natural Earth: attribute missing", expected=[n], found=fields)
    for sr in rd.iterShapeRecords():
        rec = dict(zip(fields, sr.record))
        yield rec, [[[list(p[:2]) for p in ring] for ring in poly] for poly in _polys(sr.shape.__geo_interface__)]


def _ne_iso3(rec: dict) -> str:
    code = rec["ISO_A3_EH"] if rec["ISO_A3_EH"] not in ("-99", "", None) else rec["ADM0_A3"]
    return NE_CODE.get(code, code)


def _outline(polys: list, precision: int) -> dict | None:
    """Rounded and thinned for the world map (about 1.5 km): the file is downloaded on every first visit, and the source is
    1:50m in any case. A place whose outline would vanish keeps its original shape."""
    def rounded(ring):
        r = [[round(p[0], precision), round(p[1], precision)] for p in ring]
        return [p for i, p in enumerate(r) if i == 0 or p != r[i - 1]]
    coords = [[r for r in map(rounded, poly) if len(r) >= 4] for poly in polys]
    coords = [p for p in coords if p]
    if not coords:
        return None
    g = {"type": "Polygon", "coordinates": coords[0]} if len(coords) == 1 else {"type": "MultiPolygon", "coordinates": coords}
    return simplify_geometry(g, tol=0.015, precision=precision, min_area=0) or g


def _merge(*parts: list) -> list:
    from shapely.geometry import shape
    from shapely.ops import unary_union
    return _polys(json.loads(json.dumps(_mapping(unary_union([shape({"type": "MultiPolygon", "coordinates": p}).buffer(0) for p in parts])))))


def _without(base: list, cut: list) -> list:
    from shapely.geometry import shape
    g = shape({"type": "MultiPolygon", "coordinates": base}).buffer(0).difference(shape({"type": "MultiPolygon", "coordinates": cut}).buffer(0))
    # the two files do not share every point: what is left of the seam is thinner than any place on the map
    keep = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.buffer(-0.01).is_empty]
    whole = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.buffer(-0.01).is_empty and not p.intersects(shape({"type": "MultiPolygon", "coordinates": cut}).buffer(0.02))]
    return [x for p in keep + whole for x in _polys(json.loads(json.dumps(_mapping(p))))]


def _mapping(g) -> dict:
    from shapely.geometry import mapping
    return mapping(g)


def apply_policy(polys: dict[str, list], disputed: bytes, policy: dict, precision: int = 2) -> dict:
    """Redraws ``polys`` (by country code, in place) as config/boundary_policy.yaml says, and returns the areas that get a dashed
    outline. An area the policy names and Natural Earth no longer has is an error: a border must not move silently."""
    area = defaultdict(list)
    for rec, ps in _shapes(disputed, ("NAME", "BRK_NAME")):
        area[rec["BRK_NAME"] or rec["NAME"]] += ps
    units = {k: polys.get(NE_CODE.get(k, k)) for k in [r["unit"] for r in [*policy["belongs_to"], *policy["outlined"]] if r.get("unit")]}

    def find(r: dict) -> list:
        got = units.get(r["unit"]) if r.get("unit") else area.get(r["area"])
        if not got:
            raise SchemaChange("Natural Earth: an area of the boundary policy is missing", expected=[r.get("unit") or r["area"]], found=sorted(area))
        return got
    def near(a: list, b: list) -> bool:
        box = lambda ps: [f(p[i] for poly in ps for p in poly[0]) for f, i in ((min, 0), (min, 1), (max, 0), (max, 1))]  # noqa: E731
        x, y = box(a), box(b)
        return x[0] <= y[2] and y[0] <= x[2] and x[1] <= y[3] and y[1] <= x[3]
    def take_out(ps: list) -> None:
        for c in [c for c in polys if near(polys[c], ps)]:
            left = _without(polys[c], ps)
            if left:
                polys[c] = left
            else:
                del polys[c]
    feats = []
    def outline(kind: str, name: str, note: str, ps: list) -> None:
        g = _outline(ps, precision)
        if g:
            feats.append({"type": "Feature", "properties": {"name": name, "kind": kind, "note": note}, "geometry": g})
    for r in policy["undetermined"]:
        for a in r["areas"]:
            ps = find({"area": a})
            take_out(ps)
            outline("undetermined", r["name"], r["note"], ps)
    for r in policy["belongs_to"]:
        ps = find(r)
        if r["to"] not in polys:
            raise SchemaChange("Natural Earth: a country of the boundary policy is missing", expected=[r["to"]], found=sorted(polys))
        if r.get("unit"):
            polys.pop(r["unit"], None)
        else:
            mine = polys.pop(r["to"])
            take_out(ps)
            polys[r["to"]] = mine
        # joined with a hair of overlap, so that no line is left along the old border
        polys[r["to"]] = _merge(polys[r["to"]], ps, _seam(polys[r["to"]], ps))
    for r in policy["outlined"]:
        outline("outlined", r["name"], r["note"], find(r))
    return {"type": "FeatureCollection", "features": feats}


def _seam(a: list, b: list, width: float = 0.02) -> list:
    """The narrow strip between two shapes that should touch."""
    from shapely.geometry import shape
    x, y = (shape({"type": "MultiPolygon", "coordinates": p}).buffer(0).buffer(width) for p in (a, b))
    g = x.intersection(y)
    return [p for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon" for p in _polys(json.loads(json.dumps(_mapping(q))))]


def parse_natural_earth(content: bytes, precision: int = 2, units: bytes | None = None, disputed: bytes | None = None, policy: dict | None = None) -> dict:
    """Natural Earth admin-0 countries as a compact GeoJSON with one feature per ISO 3166-1 alpha-3 code.

    A code that has several shapes (Australia and its reefs) becomes one feature. ``units`` is Natural Earth's map-units
    file: a unit with a code of its own that the country file draws inside another country (French Guiana inside France)
    gets its own feature and leaves that country. Units without one (Scotland, Flanders) are ignored.
    With ``policy`` the countries are redrawn by `apply_policy`; its dashed areas are returned under ``disputed``."""
    need = ("ADM0_A3", "ISO_A3_EH", "NAME")
    name, polys, order = {}, defaultdict(list), []
    for rec, ps in _shapes(content, need):
        iso3 = _ne_iso3(rec)
        if iso3 not in polys:
            order.append(iso3)
            name[iso3] = rec["NAME"]
        elif rec["ISO_A3_EH"] == rec["ADM0_A3"]:
            name[iso3] = rec["NAME"]
        polys[iso3] += ps
    own = defaultdict(list)
    for rec, ps in _shapes(units, need) if units else ():
        iso3 = _ne_iso3(rec)
        if iso3 not in polys:
            own[iso3] += ps
            name[iso3] = rec["NAME"]
    parts = {tuple(map(tuple, p[0][:-1])) for ps in own.values() for p in ps}
    sets = [frozenset(p) for p in parts]
    for iso3 in order:
        # the same outline, whatever corner the file starts it from
        polys[iso3] = [p for p in polys[iso3] if frozenset(map(tuple, p[0])) not in sets]
    shapes = {**{i: polys[i] for i in order}, **own}
    dashed = apply_policy(shapes, disputed, policy, precision) if policy else None
    feats = []
    for iso3, ps in shapes.items():
        g = _outline(ps, precision)
        if g:
            feats.append({"type": "Feature", "id": iso3, "properties": {"iso3": iso3, "name": name[iso3]}, "geometry": g})
    return {"type": "FeatureCollection", "features": feats, **({"disputed": dashed} if dashed else {})}


def build_places(countryinfo: list[dict], population: dict, boundaries: dict) -> dict[str, dict]:
    iso2to3 = {c["iso2"]: c["iso3"] for c in countryinfo}
    cent = {f["id"]: polygon_centroid(f["geometry"]) for f in boundaries["features"]}
    places = {}
    for c in countryinfo:
        if not c["iso3"]:
            continue
        pop = population.get(c["iso3"], {})
        places[c["iso3"]] = {
            "iso3": c["iso3"], "iso2": c["iso2"], "name": c["name"], "continent": c["continent"],
            "region": WHO_REGION_BY_CONTINENT.get(c["continent"], "Other"),
            "population": pop.get("population"), "population_year": pop.get("year"),
            "area_km2": c["area_km2"] or None,
            "centroid": list(cent[c["iso3"]]) if c["iso3"] in cent else None,
            "neighbours": sorted(iso2to3[n] for n in c["neighbours_iso2"] if n in iso2to3),
            "on_map": c["iso3"] in cent,
        }
    return places


def build_ref(places: dict) -> dict:
    return {"iso2_to_iso3": {p["iso2"]: p["iso3"] for p in places.values()}, "iso3_set": set(places)}


# ----------------------------------------------------------------------------- gazetteer for offline geocoding

def parse_admin1(content: bytes) -> list[dict]:
    out = []
    for line in content.decode("utf-8").splitlines():
        p = line.split("\t")
        if len(p) < 4:
            continue
        iso2, code = p[0].split(".", 1)
        out.append({"iso2": iso2, "code": code, "name": p[1], "ascii": p[2], "geonameid": p[3]})
    return out


def parse_admin2(content: bytes) -> list[dict]:
    out = []
    for line in content.decode("utf-8").splitlines():
        p = line.split("\t")
        if len(p) < 4 or p[0].count(".") < 2:
            continue
        iso2, a1, code = p[0].split(".", 2)
        out.append({"iso2": iso2, "admin1": a1, "code": code, "name": p[1], "ascii": p[2], "geonameid": p[3]})
    if not out:
        raise SchemaChange("GeoNames admin2: no rows", expected=["code, name, ascii name, geonameid"], found=[])
    return out


def parse_cities(content: bytes) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".txt"))
        text = z.read(name).decode("utf-8")
    out = []
    for p in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(p) < 15:
            raise SchemaChange("GeoNames cities: unexpected column count", expected=["19 tab columns"], found=[str(len(p))])
        out.append({"geonameid": p[0], "name": p[1], "ascii": p[2], "lat": float(p[4]), "lon": float(p[5]),
                    "iso2": p[8], "admin1": p[10], "admin2": p[11], "population": int(p[14] or 0)})
    return out


def build_gazetteer(places: dict, admin1: list[dict], cities: list[dict], admin2: list[dict] | None = None) -> dict:
    """Country, admin-1 and city lookup tables.

    Admin-1 coordinates are site-derived: the population-weighted mean position of GeoNames cities (>=15,000
    people) in that admin-1 unit (method ``admin1_centroid_from_cities`` v1). Units with no such city get no
    coordinate and can only be located at country precision.
    """
    iso2to3 = {p["iso2"]: p["iso3"] for p in places.values()}
    acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for c in cities:
        w = max(c["population"], 1)
        k = (c["iso2"], c["admin1"])
        a = acc[k]
        a[0] += c["lon"] * w
        a[1] += c["lat"] * w
        a[2] += w
        a[3] += 1
    g_admin1 = defaultdict(list)
    for a in admin1:
        iso3 = iso2to3.get(a["iso2"])
        k = (a["iso2"], a["code"])
        if not iso3 or k not in acc:
            continue
        lon, lat, w, n = acc[k]
        g_admin1[iso3].append({"name": a["name"], "ascii": a["ascii"], "code": f"{a['iso2']}.{a['code']}",
                               "geonameid": a["geonameid"], "lon": round(lon / w, 3), "lat": round(lat / w, 3), "n_cities": n})
    g_city = defaultdict(list)
    for c in cities:
        iso3 = iso2to3.get(c["iso2"])
        if iso3 and c["population"] >= 100_000:
            g_city[iso3].append({"name": c["name"], "ascii": c["ascii"], "geonameid": c["geonameid"], "admin1": f"{c['iso2']}.{c['admin1']}",
                                 "lon": round(c["lon"], 3), "lat": round(c["lat"], 3), "population": c["population"]})
    # Districts get a position the same way: from their cities. A district without a listed city cannot be placed.
    in_district: dict = defaultdict(list)
    for c in cities:
        if c.get("admin2"):
            in_district[(c["iso2"], c["admin1"], c["admin2"])].append(c)
    g_admin2 = defaultdict(list)
    for a in admin2 or []:
        iso3, cs = iso2to3.get(a["iso2"]), in_district.get((a["iso2"], a["admin1"], a["code"]))
        if not iso3 or not cs:
            continue
        w = [max(c["population"], 1) for c in cs]
        g_admin2[iso3].append({"name": a["name"], "ascii": a["ascii"], "code": f"{a['iso2']}.{a['admin1']}.{a['code']}", "geonameid": a["geonameid"],
                               "lon": round(sum(c["lon"] * k for c, k in zip(cs, w)) / sum(w), 3), "lat": round(sum(c["lat"] * k for c, k in zip(cs, w)) / sum(w), 3), "n_cities": len(cs)})
    return {"admin1": dict(g_admin1), "admin2": dict(g_admin2), "cities": dict(g_city)}


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))
