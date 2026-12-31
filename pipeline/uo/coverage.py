"""Vaccination coverage: WHO/UNICEF national estimates of two vaccine doses, copied from data.who.int (method ``vaccine_coverage`` v1).

Background beside the case counts. Coverage never enters a rate, a flag, a ranking or an outbreak.
"""
from __future__ import annotations

import csv
import io

from .core import Fetch, SchemaChange, archive_raw, http_get

METHOD = {"name": "vaccine_coverage", "version": "1", "zero": "not shown: WHO's immunization database has no figure where this file gives 0"}
COLUMNS = {"IND_ID", "DIM_TIME", "DIM_TIME_TYPE", "DIM_GEO_CODE_M49", "DIM_GEO_CODE_TYPE", "DIM_PUBLISH_STATE_CODE", "IND_NAME", "RATE_PER_100_N"}
# The rest are sums over regions, income groups and the world. WHO files the occupied Palestinian territory under a type of its own.
PLACE_TYPES = {"COUNTRY", "NATIONAL LIBERATION MOVEMENT"}


def fetch(ds: dict, registry: dict, get=http_get) -> list[Fetch]:
    out = []
    for ind in ds["indicators"]:
        url = ds["url"].format(id=ind["id"])
        content, headers = get(url)
        parse(content, ind, ds["expected_min_places"])   # nothing is stored from a file that changed shape
        out.append(archive_raw(ds, registry, url, content, headers, part=ind["key"]))
    return out


def parse(content: bytes, ind: dict, min_places: int = 0) -> dict[str, dict[int, float]]:
    """Percentages by M49 code and year, as WHO gives them (zeros included)."""
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    if not rows or not COLUMNS <= set(rows[0]):
        raise SchemaChange("vaccination coverage: columns missing", expected=sorted(COLUMNS), found=sorted(rows[0]) if rows else [])
    out: dict[str, dict[int, float]] = {}
    for r in rows:
        if r["DIM_GEO_CODE_TYPE"] not in PLACE_TYPES:
            continue
        if not r["IND_ID"].startswith(ind["id"]) or r["IND_NAME"] != ind["source_name"] or r["DIM_TIME_TYPE"] != "YEAR" or r["DIM_PUBLISH_STATE_CODE"] != "PUBLISHED":
            raise SchemaChange(f"vaccination coverage: unexpected row in {ind['id']}", expected=[ind["source_name"]], found=[r["IND_NAME"]])
        code, year, value = r["DIM_GEO_CODE_M49"].zfill(3), int(r["DIM_TIME"]), float(r["RATE_PER_100_N"])
        if not 0 <= value <= 100 or year in out.get(code, {}):
            raise SchemaChange(f"vaccination coverage: {ind['id']} {code} {year}: {value} is not one percentage")
        out.setdefault(code, {})[year] = value
    if len(out) < min_places:
        raise SchemaChange(f"vaccination coverage: {len(out)} places in {ind['id']}, expected at least {min_places}")
    return out


def document(parsed: dict[str, dict[str, dict[int, float]]], ds: dict, m49_to_iso3: dict[str, str], fetches: dict[str, Fetch], checked_at: str | None) -> dict:
    """One file for every country. A 0 becomes null and its year is listed under ``zero_years``."""
    years = sorted({y for by in parsed.values() for s in by.values() for y in s})
    places: dict[str, dict] = {}
    unknown = set()
    for key, by in parsed.items():
        for code, s in by.items():
            iso3 = m49_to_iso3.get(code)
            if not iso3:
                unknown.add(code)
                continue
            places.setdefault(iso3, {})[key] = {"values": [s.get(y) or None for y in years], "zero_years": [y for y in years if s.get(y) == 0]}
    return {"origin_type": "source-reported", "source_ids": [ds["source_id"]], "method": METHOD, "unit": "percent", "checked_at": checked_at, "years": years,
            "indicators": [{"key": i["key"], "id": i["id"], "source_name": i["source_name"], "url": i["page"], "file_url": fetches[i["key"]].url,
                            "fetch_id": fetches[i["key"]].fetch_id, "file_modified": fetches[i["key"]].http_last_modified} for i in ds["indicators"]],
            "unmatched_m49": sorted(unknown), "places": dict(sorted(places.items()))}
