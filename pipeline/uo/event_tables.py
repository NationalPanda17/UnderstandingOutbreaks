"""Three tables about outbreaks that can be joined on ``event_id`` and summed without counting anything twice.

``events``            one row per outbreak, with the newest total a person checked
``event_locations``   one row per place named for an outbreak, without any total
``event_counts``      one row per notice, place and measure: the time series, including readings nobody has checked (no value)
"""
from __future__ import annotations

import pandas as pd

from .events import GEOCODE_METHOD, public_reports

EVENTS = [
    ("event_id", "string", "Stable event id. Joins the three event tables."), ("disease", "string", "Normalized disease id; 'other' when unmapped."),
    ("name_in_source", "string", "Disease wording used in the notice title."), ("countries", "string", "ISO3 codes, semicolon-separated."),
    ("first_report", "date", "Date of the first grouped notice."), ("last_report", "date", "Date of the latest grouped notice."),
    ("status", "string", "reported, ongoing, declared_over (source-stated) or no_recent_update (recency indicator, not a judgment)."),
    ("status_basis", "string", "source-stated, source-published or recency-indicator."),
    ("country_status", "string", "State per country where a person recorded one, for example 'COD:ongoing;UGA:ended'."),
    ("cases", "int64", "Newest case total that a person checked against its notice. Empty when none was checked."),
    ("cases_definition", "string", "confirmed, probable, suspected, notified or unknown, as the notice words it."),
    ("cases_scope", "string", "ISO3 codes the total covers, when it covers only part of the event. Empty means the whole event."),
    ("cases_data_as_of", "date", "The day the figure refers to, when the notice states one."), ("cases_as_of", "date", "Publication date of the notice."),
    ("cases_report_id", "string", "Notice the figure comes from."), ("cases_quote", "string", "The notice's sentence."),
    ("cases_review_status", "string", "confirmed, corrected or added by a person; unreviewed when only a sentence is known; empty when nothing was read."),
    ("deaths", "int64", "Newest death total that a person checked against its notice."), ("deaths_scope", "string", "As cases_scope."),
    ("deaths_data_as_of", "date", "As cases_data_as_of."), ("deaths_as_of", "date", "Publication date of the notice."), ("deaths_report_id", "string", "Notice the figure comes from."),
    ("deaths_quote", "string", "The notice's sentence."), ("deaths_review_status", "string", "As cases_review_status."),
    ("suppression_reason", "string", "Why a total is not used as a headline: not-checked or definition-unknown."),
    ("n_reports", "int64", "Number of notices grouped into the event."), ("rank_score", "double", "Ordering score (method active_rank). Not a severity rating."),
    ("source_id", "string", "Source ids, semicolon-separated."), ("source_url", "string", "Link to the latest original notice."),
    ("origin_type", "string", "site-derived (grouped from source-reported notices)."), ("snapshot_id", "string", "Snapshot id."),
    ("license", "string", "Source licenses."), ("quality_flags", "string", "Quality notes."),
]
LOCATIONS = [
    ("event_id", "string", "Event the place belongs to."), ("location_iso3", "string", "Country of the place (ISO3)."),
    ("location_name", "string", "Name of the place."), ("location_precision", "string", "country, admin1, admin2 or point."),
    ("admin1_code", "string", "GeoNames first-level code, for first-level places."), ("admin2_code", "string", "GeoNames second-level code, for second-level places."),
    ("gazetteer_ref", "string", "Gazetteer entry the position comes from."), ("lat", "double", "Latitude."), ("lon", "double", "Longitude."),
    ("report_id", "string", "First notice that names the place."), ("location_quote", "string", "The sentence that names it, for places finer than a country."),
    ("location_method", "string", "Geocoding method and version."), ("snapshot_id", "string", "Snapshot id."),
]
COUNTS = [
    ("event_id", "string", "Event the notice belongs to."), ("report_id", "string", "Notice."), ("source_id", "string", "Source of the notice."),
    ("published", "date", "Publication date of the notice."), ("data_as_of", "date", "The day the figure refers to, when the notice states one."),
    ("location_iso3", "string", "Country the figure is for. Empty when it is a total for the event or for the places in 'scope'."), ("scope", "string", "ISO3 codes a total covers, when a person recorded them."),
    ("measure", "string", "cases or deaths."), ("case_definition", "string", "For cases: the definition as worded. Never join figures of different definitions into one line."),
    ("value", "int64", "The figure, only when a person checked it."), ("quote", "string", "The notice's sentence."),
    ("review_status", "string", "confirmed, corrected, added or unreviewed (then value is empty)."), ("source_url", "string", "Link to the notice."), ("snapshot_id", "string", "Snapshot id."),
]
TABLES = {"events": EVENTS, "event_locations": LOCATIONS, "event_counts": COUNTS}
DATES = {"first_report", "last_report", "cases_data_as_of", "cases_as_of", "deaths_data_as_of", "deaths_as_of", "published", "data_as_of"}
WHOLE = {"cases", "deaths", "n_reports", "value"}


def _frame(rows: list[dict], spec: list[tuple]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=[n for n, _, _ in spec])
    for c in df.columns:
        if c in DATES:
            df[c] = pd.to_datetime(df[c]).dt.date
        elif c in WHOLE:
            df[c] = df[c].astype("Int64")
    return df


def _located(e: dict) -> list[dict]:
    """The places of an event, without a country's middle point when a finer place in that country is known."""
    finer = {l["iso3"] for l in e["locations"] if l["precision"] != "country"}
    return [l for l in e["locations"] if l.get("iso3") and not (l["precision"] == "country" and l["iso3"] in finer)]


def build(events: list[dict], registry: dict, snapshot_id: str) -> dict[str, pd.DataFrame]:
    ev_rows, loc_rows, count_rows = [], [], []
    method = f"{GEOCODE_METHOD['name']} v{GEOCODE_METHOD['version']}"
    for e in events:
        withheld = e.get("counts_withheld") or {}
        row = {"event_id": e["event_id"], "disease": e["disease"], "name_in_source": e["name_in_source"], "countries": ";".join(e["countries"]),
               "first_report": e["first_report"], "last_report": e["last_report"], "status": e["status"], "status_basis": e["status_basis"],
               "country_status": ";".join(f"{c}:{v['status']}" for c, v in (e.get("country_status") or {}).items()) or None,
               "suppression_reason": e.get("counts_suppressed") or ("not-checked" if withheld else None), "n_reports": len(e["reports"]), "rank_score": e["rank"]["score"],
               "source_id": ";".join(e["source_ids"]), "source_url": e["reports"][-1]["url"], "origin_type": "site-derived", "snapshot_id": snapshot_id,
               "license": "; ".join(registry[s]["license"] for s in e["source_ids"]), "quality_flags": ";".join(e["quality_flags"])}
        for k in ("cases", "deaths"):
            c = e.get(k)
            if c:
                row |= {k: c["value"], f"{k}_scope": ";".join(c.get("scope") or []) or None, f"{k}_data_as_of": c.get("data_as_of"), f"{k}_as_of": c["as_of"],
                        f"{k}_report_id": c["report_id"], f"{k}_quote": c["quote"], f"{k}_review_status": c["review"]["action"]}
            elif k in withheld:
                row |= {f"{k}_as_of": withheld[k].get("as_of"), f"{k}_report_id": withheld[k].get("report_id"), f"{k}_quote": withheld[k]["quote"], f"{k}_review_status": "unreviewed"}
        row["cases_definition"] = (e.get("cases") or {}).get("case_definition")
        ev_rows.append(row)
        for l in _located(e):
            loc_rows.append({"event_id": e["event_id"], "location_iso3": l["iso3"], "location_name": l["name"], "location_precision": l["precision"], "admin1_code": l.get("admin1_code"),
                             "admin2_code": l.get("admin2_code"), "gazetteer_ref": l.get("gazetteer_ref"), "lat": l["lat"], "lon": l["lon"], "report_id": l.get("report_id"),
                             "location_quote": l.get("quote"), "location_method": method, "snapshot_id": snapshot_id})
        for r in public_reports(e):
            base = {"event_id": e["event_id"], "report_id": r["report_id"], "source_id": r["source_id"], "published": r["published"], "source_url": r["url"], "snapshot_id": snapshot_id}
            whole = r["countries"][0] if len(r["countries"]) == 1 else None   # a notice about one country: its total is that country's
            for iso3, got in [(whole, r["counts"]), *(r.get("country_counts") or {}).items()]:
                for k, c in got.items():
                    count_rows.append({**base, "location_iso3": iso3, "scope": ";".join(c.get("scope") or []) or None, "measure": k, "case_definition": c.get("case_definition"),
                                       "data_as_of": c.get("data_as_of"), "value": c["value"], "quote": c.get("sentence") or c["quote"], "review_status": c["review"]["action"]})
            for u in r.get("unchecked") or []:
                count_rows.append({**base, "location_iso3": u.get("country") or whole, "measure": u["field"], "quote": u["quote"], "review_status": "unreviewed"})
    return {"events": _frame(ev_rows, EVENTS).sort_values(["disease", "countries", "first_report"]),
            "event_locations": _frame(loc_rows, LOCATIONS).sort_values(["event_id", "location_iso3", "location_name"]),
            "event_counts": _frame(count_rows, COUNTS).sort_values(["event_id", "published", "measure"])}


def geojson(events: list[dict], locations: pd.DataFrame, provenance: dict) -> dict:
    """Places only, no totals: a total repeated on every place would be added up many times. Events without a place keep
    a feature with no geometry, so that they are not lost."""
    feats = [{"type": "Feature", "geometry": None if pd.isna(r["lon"]) else {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
              "properties": {k: (None if pd.isna(v) else v) for k, v in r.items() if k not in ("lon", "lat")}} for r in locations.to_dict("records")]
    have = set(locations["event_id"])
    feats += [{"type": "Feature", "geometry": None, "properties": {"event_id": e["event_id"], "location_iso3": None, "location_name": None, "location_precision": None}}
              for e in events if e["event_id"] not in have]
    return {"type": "FeatureCollection", "provenance": provenance, "features": feats}
