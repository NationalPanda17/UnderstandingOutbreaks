"""Write every published file: the static /data/v1 API, bulk exports, catalog metadata, and the snapshot manifest.

Everything is written into a staging directory and swapped in at the end, so a failed run never leaves a
half-written site. Every file that carries values also carries (or references) its sources.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import checks, connectors, reports as reports_mod, signals, timeseries as ts
from .core import CADENCE_DAYS, CONFIG, DATA_OUT, ROOT, STATE, iso, load_yaml, read_json, record_issue, write_json

SCHEMA_VERSION = "1.0.0"
WINDOW = {"W": 4, "M": 1, "Y": 1}
GRID_PERIODS = {"W": 104, "M": 60, "Y": 40}
PERIOD_DAYS = {"W": 7, "M": 31, "Y": 366}
BOUNDARY_METHOD = {"name": "un_boundary_conventions", "version": "1", "source": "config/boundary_policy.yaml"}
FRESH_LAST = {"W": 12, "M": 6, "Y": 3}


@dataclass
class Context:
    site: dict
    registry: dict
    diseases_doc: dict
    datasets: dict
    places: dict
    boundaries: dict
    df: pd.DataFrame
    history: pd.DataFrame
    snapshots: list
    snapshot_id: str
    fetches: dict
    ref_fetches: dict
    status: dict
    events: list
    event_history: dict
    unmapped: list
    subnational: dict | None
    now: dt.datetime
    changes: pd.DataFrame
    weekly_regions: dict | None = None
    linked_reports: dict | None = None   # disease -> reports listed by title and link
    linked_reports_at: str | None = None
    coverage: dict | None = None         # vaccination coverage by country (uo.coverage)
    report_days: dict | None = None   # event id -> publication dates of its notices


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def series_meta(ctx: Context) -> pd.DataFrame:
    """One row per series key with origin type, transformation chain and inputs."""
    m = ctx.df.groupby("skey", as_index=False).agg(
        disease=("disease", "first"), dataset_id=("dataset_id", "first"), metric=("metric", "first"),
        case_definition=("case_definition", "first"), case_definition_detail=("case_definition_detail", "first"),
        surveillance_system=("surveillance_system", "first"), period_type=("period_type", "first"),
        origin_type=("origin_type", "first"), n_places=("iso3", "nunique"), last_period=("period", "max"))
    chains, inputs = [], []
    for r in m.itertuples():
        ds = ctx.datasets[r.dataset_id]
        chain = [dict(c) for c in (ds.get("chain_monthly") if r.period_type == "M" and ds.get("chain_monthly") else ds.get("chain", []))]
        inp: list[str] = []
        if r.surveillance_system == "all_reported":
            chain.append({"op": "sum_surveillance_systems", "method_version": "1",
                          "params": {"systems": ["sentinel", "non_sentinel", "not_defined"]}})
            inp = sorted(m[(m["dataset_id"] == r.dataset_id) & (m["metric"] == r.metric)
                           & (m["surveillance_system"] != "all_reported")]["skey"])
        if r.dataset_id in ctx.datasets and ds["connector"] == "flunet":
            chain.insert(1, {"op": "sum_nations", "method_version": "1", "params": {k: list(v) for k, v in connectors.FLUNET_NATIONS.items()}})
        if r.case_definition == "mixed":
            chain.append({"op": "dengue_annual_mixed", "method_version": "1",
                          "params": {"priority": ["notified", "confirmed", "probable", "suspected"], "min_months": 12, "min_weeks": 52}})
            inp = sorted(m[(m["dataset_id"] == r.dataset_id) & (m["case_definition"] != "mixed")]["skey"])
        chains.append(chain)
        inputs.append(inp)
    m["chain"] = chains
    m["chain_id"] = [ts.chain_id(c) for c in chains]
    m["inputs"] = inputs
    m["source_id"] = [ctx.datasets[d]["source_id"] for d in m["dataset_id"]]
    return m


def default_skeys(ctx: Context, meta: pd.DataFrame) -> dict[str, str]:
    out = {}
    for d in ctx.diseases_doc["diseases"]:
        ds = d.get("default_series")
        if not ds:
            continue
        hit = meta[(meta["disease"] == d["id"]) & (meta["dataset_id"] == ds["dataset"]) & (meta["metric"] == ds["metric"])
                   & (meta["case_definition"] == ds["case_definition"]) & (meta["surveillance_system"] == ds["surveillance_system"])]
        if ds["dataset"] == "opendengue_national":
            hit = hit[hit["period_type"] == "Y"]
        if ds.get("period_type"):
            # until the source's file has been read again after a change, the configured period may not exist yet
            hit = hit[hit["period_type"] == ds["period_type"]] if (hit["period_type"] == ds["period_type"]).any() else hit
        if len(hit):
            out[d["id"]] = hit.sort_values("n_places", ascending=False).iloc[0]["skey"]
    return out


def lag_table(ctx: Context) -> dict[str, dict]:
    """Per dataset and period type: reporting-lag estimate, data edge and the first 'likely incomplete' period."""
    out = {}
    snap_dates = {s["id"]: dt.date.fromisoformat(s["created_at"][:10]) for s in ctx.snapshots}
    today = ctx.now.date()
    for (dsid, ptype), g in ctx.df.groupby(["dataset_id", "period_type"]):
        ds = ctx.datasets[dsid]
        default = ds.get("lag_default_periods", {})
        default = default.get(ptype, {"W": 2, "M": 2, "Y": 0}[ptype]) if isinstance(default, dict) else default
        prefix = f"{ds['disease']}.{dsid}."
        h = ctx.history[ctx.history["series_id"].str.startswith(prefix)] if ctx.history is not None else None
        if h is not None:
            h = h[h["series_id"].str.contains(rf"\.{ptype}\.[A-Z]{{3}}$")]
            # samples tested are not cases: they would outweigh the detections they are tested for
            h = h[~h["series_id"].str.startswith(prefix + "specimens_processed.")]
        est = signals.estimate_lag(h, ptype, default, snap_dates)
        cur = ts.current_period(today, ptype)
        edge = min(g["period"].max(), cur)
        est["data_edge"] = edge
        # The newest periods are also incomplete for as long as clearly fewer places than usual have reported them.
        # The lag is the larger of the revision-based estimate and this count of thin recent periods.
        if ptype in ("W", "M"):
            comp = signals.completeness_lag(g.groupby("period")["iso3"].nunique().to_dict(), edge, ptype)
            if comp:
                est["completeness"] = comp
                if comp["lag_periods"] > est["lag_periods"]:
                    est["lag_periods"] = comp["lag_periods"]
                    est["basis"] = "reporter-completeness"
        else:
            thin = signals.thin_years(g.groupby("period")["iso3"].nunique().to_dict(), edge)
            if thin > est["lag_periods"]:
                est["lag_periods"] = thin
                est["basis"] = "reporter-completeness"
        est["incomplete_from"] = ts.period_add(edge, ptype, 1 - est["lag_periods"])
        est["widely_reported"] = widely_reported(g.groupby("period")["iso3"].nunique(), ptype)
        out[f"{dsid}|{ptype}"] = est
    return out


RECENT_DAYS = 366          # a country whose newest report is older than this is not "recent"


def recent_reports(df: pd.DataFrame, meta: pd.DataFrame, cfg: dict, lags: dict, today: dt.date) -> dict | None:
    """The newest weekly or monthly counts of a disease whose headline is yearly (method ``recent_reports`` v1).

    For each place: the series with the newest period; its last month, or its last four weeks when all four are present (else the
    last week alone); and the same span one year before, when every period of it is present. Nothing is filled in.
    """
    m = meta[meta["dataset_id"].isin(cfg["datasets"]) & (meta["metric"] == "cases") & meta["period_type"].isin(["W", "M"]) & (meta["case_definition"] != "mixed")]
    cut = (today - dt.timedelta(days=RECENT_DAYS)).isoformat()
    d = df[df["skey"].isin(m["skey"])]
    if d.empty:
        return None
    ptype = m.set_index("skey")["period_type"].to_dict()
    places = {}
    for iso3, g in d[d["period"] >= cut].groupby("iso3"):
        last = g.groupby("skey")["period"].max()
        ends = {k: ts.period_add(p, ptype[k], 1) for k, p in last.items()}
        skey = max(ends, key=lambda k: (ends[k], (g["skey"] == k).sum(), k))
        s = d[(d["iso3"] == iso3) & (d["skey"] == skey)].set_index("period")["value"]
        end, pt = last[skey], ptype[skey]
        span = [ts.period_add(end, pt, -i) for i in range(4 if pt == "W" else 1)][::-1]
        if not all(p in s.index for p in span):
            span = [end]
        before = [ts.period_add(p, pt, -52 if pt == "W" else -12) for p in span]
        places[iso3] = {"skey": skey, "period_type": pt, "from": span[0], "to": span[-1], "n_periods": len(span), "value": ts.safe(float(s[span].sum())),
                        "year_before": ts.safe(float(s[before].sum())) if all(p in s.index for p in before) else None}
    if not places:
        return None
    out = {"places": places, "source_ids": sorted(set(m["source_id"])), "method": {"name": "recent_reports", "version": "1", "recent_days": RECENT_DAYS}}
    if cfg.get("total"):
        skey = m.sort_values("n_places", ascending=False).iloc[0]["skey"]
        r = m.set_index("skey").loc[skey]
        g = d[d["skey"] == skey].groupby("period").agg(v=("value", "sum"), n=("iso3", "nunique")).sort_index()
        out["total"] = {"skey": skey, "period_type": r["period_type"], "p": g.index.tolist(), "v": [ts.safe(v) for v in g["v"]], "n": [int(x) for x in g["n"]],
                        "incomplete_from": lags[f"{r['dataset_id']}|{r['period_type']}"]["incomplete_from"]}
    return out


def widely_reported(n: pd.Series, ptype: str) -> str | None:
    """The newest period that at least half of the usual number of places have reported.

    One country that goes on reporting must not make a source look alive that the others have left. "Usual" is the upper
    quartile of the last year (weeks, months) or ten years."""
    n = n.sort_index()
    last = n.tail({"W": 52, "M": 12, "Y": 10}[ptype])
    if last.empty:
        return None
    return str(n[n >= 0.5 * float(last.quantile(0.75))].index.max())


def stale_info(ctx: Context, dsid: str, ptype: str | None, last_period: str | None) -> dict:
    src = ctx.registry[(ctx.datasets.get(dsid) or {}).get("source_id")] if dsid in ctx.datasets else None
    # A dataset can be published more or less often than its source as a whole. The source's own cadence also decides
    # how often the file is fetched, so it is not changed for this.
    cadence = (ctx.datasets.get(dsid) or {}).get("expected_cadence") or (src["cadence"] if src else "daily")
    today = ctx.now.date()
    if last_period and ptype:
        end = dt.date.fromisoformat(last_period) + dt.timedelta(days=PERIOD_DAYS[ptype])
        # A period that has not ended yet (the current week) is zero days old, not "minus five".
        age = max(0, (today - end).days)
    else:
        age = None
    limit = 2 * CADENCE_DAYS[cadence] + 14
    return {"cadence": cadence, "freshness_days": age, "stale": bool(age is not None and age > limit), "stale_after_days": limit}


def assert_no_test_data(ctx: Context) -> None:
    """Fixtures and mock data carry the TEST DATA origin type and are rejected in production builds."""
    if os.environ.get("UO_ALLOW_TEST_DATA") == "1":
        return
    bad_origin = bool((ctx.df["origin_type"] == "test-data").any())
    bad_source = [d for d in ctx.df["dataset_id"].unique() if ctx.datasets.get(d, {}).get("source_id") == "test_data"]
    bad_events = [e["event_id"] for e in ctx.events if "test_data" in e["source_ids"]]
    if bad_origin or bad_source or bad_events:
        from .core import PipelineError
        raise PipelineError(f"TEST DATA must never be published: origin={bad_origin} datasets={bad_source} events={bad_events[:3]}")


def write_subnational(ctx: Context, out: Path) -> None:
    """subnational/<disease>/index.json, subnational/<disease>/<ISO3>.json and subnational/boundaries/<ISO3>.geojson."""
    sub = ctx.subnational
    if sub is None:
        prev = DATA_OUT / "subnational"
        if prev.exists():
            shutil.copytree(prev, out / "subnational")
        return
    for disease, prods in sub.items():
        # one disease can have regional figures from several sources, each for its own countries
        index, source_ids, n_unmatched, first = {}, [], 0, None
        for prod in (prods if isinstance(prods, list) else [prods]):
            common = {"disease": disease, "level": "admin1", "origin_type": "site-derived", "source_ids": prod["source_ids"],
                      "method": prod["method"], "fetches": prod["fetches"], "release": prod["release"], "deep_link": prod["deep_link"],
                      "generated_at": prod["generated_at"], **({"note": prod["note"]} if prod.get("note") else {})}
            first = first or common
            source_ids += [x for x in prod["source_ids"] if x not in source_ids]
            n_unmatched += len(prod["unmatched"])
            for iso3, c in prod["countries"].items():
                if iso3 in index:
                    continue  # the first source listed for a country keeps it; figures from two sources are never mixed
                latest = max((c["years"][i] for u in c["units"] if u["id"] for i, v in enumerate(u["values"]) if v is not None), default=None)
                index[iso3] = {"years": [c["years"][0], c["years"][-1]], "latest_year": latest, "n_units": c["n_units"], "n_matched": c["n_matched"],
                               "source_ids": prod["source_ids"]}
                write_json(out / "subnational" / disease / f"{iso3}.json", {**common, "iso3": iso3, **c,
                           "unmatched_names": [u["name_in_source"] for u in c["units"] if not u["id"]],
                           "notes": {"values": "Reported counts, not rates: the sources read by this site publish no population figures at this level.",
                                     "definitions": "The case definition differs between regions and years; it is listed for every value.",
                                     "boundaries": "Natural Earth admin-1 (public domain), simplified by this site. Approximate; no position on any territory is implied."}})
                b = dict(prod["boundaries"][iso3])
                b.update({"source_id": "naturalearth", "origin_type": "source-reported", "attribution": ctx.registry["naturalearth"]["citation"]})
                write_json(out / "subnational" / "boundaries" / f"{iso3}.geojson", b)
        if first:
            write_json(out / "subnational" / disease / "index.json", {**first, "source_ids": source_ids, "countries": index, "n_unmatched_names": n_unmatched})

REPORTING_WINDOW = {"W": 26, "M": 12, "Y": 5}


def write_weekly_regions(ctx: Context, out: Path) -> None:
    """subnational/<disease>/weekly/<ISO3>.json and one index of them. Boundaries are added where no yearly map has them."""
    from . import regional as R
    index: dict = {}
    for disease, by_country in (ctx.weekly_regions or {}).items():
        for iso3, prod in by_country.items():
            prod = dict(prod)
            b = prod.pop("boundary")
            f = out / "subnational" / "boundaries" / f"{iso3}.geojson"
            if not f.exists():
                write_json(f, {**b, "source_id": "naturalearth", "origin_type": "source-reported", "attribution": ctx.registry["naturalearth"]["citation"]})
            write_json(out / "subnational" / disease / "weekly" / f"{iso3}.json", {"disease": disease, "iso3": iso3, "level": "admin1", "origin_type": "site-derived", "method": R.WEEKLY_METHOD, **prod})
            index.setdefault(disease, {})[iso3] = {"to": prod["periods"][-1], "n_regions": len(prod["units"]), "rates": bool(prod["population_source"]), "clusters_tested": prod["clusters"]["tested"], "n_clusters": len(prod["clusters"]["groups"])}
    write_json(out / "subnational" / "weekly.json", {"origin_type": "site-derived", "source_ids": sorted({s for by in (ctx.weekly_regions or {}).values() for p in by.values() for s in p["source_ids"]}) or ["uo_site"],
                                                     "snapshot_id": ctx.snapshot_id, "diseases": index})


# how far back "did not report cases before" looks, and how much is shown, by period type
SPREAD_SPAN = {"W": {"window": 4, "quiet": 8, "keep": 104}, "M": {"window": 1, "quiet": 3, "keep": 36}}


def write_country_spread(ctx: Context, out: Path, df: pd.DataFrame, disease: str, r, lg: dict) -> bool:
    """spread/<disease>.json: how many countries report cases over time, and which began to (``regional_spread`` v1)."""
    from . import regional as R
    span = SPREAD_SPAN.get(r["period_type"])
    d = df[df["skey"] == r["skey"]][["iso3", "period", "value"]]
    if not span or d.empty:
        return False
    table = R.country_table(d, ctx.places, r["period_type"], lg["incomplete_from"], span["keep"])
    got = R.spread(table, {k: v.get("neighbours") or [] for k, v in ctx.places.items()}, span["window"], span["quiet"])
    if not got["history"]:
        return False
    write_json(out / "spread" / f"{disease}.json", {"disease": disease, "skey": r["skey"], "period_type": r["period_type"], "origin_type": "site-derived", "source_ids": [r["source_id"], "geonames"],
                                                    "snapshot_id": ctx.snapshot_id, **got})
    return True


def write_feeds(ctx: Context, out: Path, limit: int = 40) -> None:
    from xml.sax.saxutils import escape
    base = ctx.site["baseUrl"].rstrip("/")
    names = {d["id"]: d["name"] for d in ctx.diseases_doc["diseases"]}
    rows = []
    for e in ctx.events:
        for r in e["reports"]:
            rows.append((r["published"], r["report_id"], r["title"], r["url"], e["event_id"], e["disease"], r["countries"] or e["countries"], r["source_id"]))
    rows.sort(reverse=True)

    def feed(path: Path, title: str, items: list) -> None:
        if not items:
            return
        ents = []
        for pub, rid, rtitle, url, eid, dis, cs, src in items[:limit]:
            sname = ctx.registry[src]["short_name"]
            where = ", ".join(ctx.places.get(c, {}).get("name", c) for c in cs[:6]) + (f" and {len(cs) - 6} more" if len(cs) > 6 else "")
            ents.append(f"<entry><id>urn:uo:notice:{escape(rid)}</id><title>{escape(rtitle)}</title><updated>{pub}T00:00:00Z</updated>"
                        f"<link rel=\"alternate\" href=\"{escape(url)}\"/><link rel=\"related\" href=\"{base}/en/outbreak/{escape(eid)}\"/>"
                        f"<author><name>{escape(sname)}</name></author>"
                        f"<summary>{escape(sname)} notice about {escape(names.get(dis, dis))}{escape(' naming ' + where if where else '')}. The link opens the original notice; this site groups it at {base}/en/outbreak/{escape(eid)}.</summary></entry>")
        rel = path.relative_to(out).as_posix()
        xml = (f"<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<feed xmlns=\"http://www.w3.org/2005/Atom\"><title>{escape(title)}</title>"
               f"<id>{base}{ctx.site['dataPath']}/{rel}</id><link rel=\"self\" href=\"{base}{ctx.site['dataPath']}/{rel}\"/><link href=\"{base}/\"/>"
               f"<updated>{items[0][0]}T00:00:00Z</updated><subtitle>Official notices as published by their sources, listed by {escape(ctx.site['name'])}. Not an alerting service: entries appear when the site next updates.</subtitle>"
               + "".join(ents) + "</feed>\n")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml, encoding="utf-8")

    feed(out / "feeds" / "all.xml", f"{ctx.site['name']}: recent official notices", rows)
    write_json(out / "feeds" / "index.json", {"snapshot_id": ctx.snapshot_id, "origin_type": "site-derived",
               "diseases": sorted({r[5] for r in rows}), "places": sorted({c for r in rows for c in r[6]}), "all": "feeds/all.xml"})
    for dis in sorted({r[5] for r in rows}):
        feed(out / "feeds" / "disease" / f"{dis}.xml", f"{ctx.site['name']}: {names.get(dis, dis)} notices", [r for r in rows if r[5] == dis])
    for iso3 in sorted({c for r in rows for c in r[6]}):
        pname = ctx.places.get(iso3, {}).get("name", iso3)
        feed(out / "feeds" / "place" / f"{iso3}.xml", f"{ctx.site['name']}: notices naming {pname}", [r for r in rows if iso3 in r[6]])


def publish_all(ctx: Context, log) -> dict:
    assert_no_test_data(ctx)
    out = DATA_OUT.parent / (DATA_OUT.name + ".staging")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    df = ctx.df
    meta = series_meta(ctx)
    defaults = default_skeys(ctx, meta)
    lags = lag_table(ctx)
    dis_cfg = {d["id"]: d for d in ctx.diseases_doc["diseases"]}
    meta_by = meta.set_index("skey")
    pop = {k: v["population"] for k, v in ctx.places.items()}

    def inc_from(skey: str) -> str:
        r = meta_by.loc[skey]
        return lags[f"{r['dataset_id']}|{r['period_type']}"]["incomplete_from"]

    # ---- places, boundaries, chains, fetches
    write_json(out / "places.json", {"source_ids": ["geonames", "worldbank", "naturalearth"], "origin_type": "source-reported",
                                     "snapshot_id": ctx.snapshot_id, "fetches": ctx.ref_fetches,
                                     "notes": {"neighbours": "GeoNames countryInfo", "population": "World Bank SP.POP.TOTL, most recent year",
                                               "centroid": "site-derived: a point inside the largest Natural Earth polygon of the country, its centroid where that lies inside"},
                                     "places": ctx.places})
    b = dict(ctx.boundaries)
    disputed = b.pop("disputed", None) or {"type": "FeatureCollection", "features": []}
    write_json(out / "disputed.geojson", {**disputed, "source_id": "naturalearth", "origin_type": "site-derived", "method": BOUNDARY_METHOD, "attribution": ctx.registry["naturalearth"]["citation"],
                                          "note": "Areas drawn with a dashed outline. 'undetermined' areas belong to no country on this site's maps. Follows the conventions of United Nations maps; not a United Nations map."})
    b["source_id"] = "naturalearth"
    b["origin_type"] = "site-derived"
    b["method"] = BOUNDARY_METHOD
    b["note"] = "Natural Earth shapes redrawn to follow the conventions of United Nations maps (config/boundary_policy.yaml). Not a United Nations map."
    b["attribution"] = ctx.registry["naturalearth"]["citation"]
    write_json(out / "boundaries.geojson", b)
    chains = {r.chain_id: r.chain for r in meta.itertuples()}
    write_json(out / "chains.json", {"chains": chains})
    write_json(out / "fetches.json", {"snapshot_id": ctx.snapshot_id, "fetches": ctx.fetches})

    # ---- subnational products. If this run could not build them, the last published files are carried forward.
    write_subnational(ctx, out)
    write_weekly_regions(ctx, out)

    # ---- per-country time series, lineage
    log("writing time series")
    n_files = 0
    for (disease, iso3), g in df.groupby(["disease", "iso3"], sort=False):
        series, lineage = {}, {}
        for skey, s in g.groupby("skey", sort=False):
            s = s.sort_values("period")
            series[skey] = {"p": s["period"].tolist(), "v": [ts.safe(v) for v in s["value"]]}
            fids = list(dict.fromkeys(s["fetch_id"]))
            lin = {"p": s["period"].tolist(), "r": s["raw_record_ref"].tolist(), "f": fids}
            if len(fids) > 1:
                ix = {f: i for i, f in enumerate(fids)}
                lin["fi"] = [ix[f] for f in s["fetch_id"]]
            lineage[skey] = lin
        write_json(out / "ts" / disease / f"{iso3}.json", {"disease": disease, "iso3": iso3, "snapshot_id": ctx.snapshot_id, "series": series})
        write_json(out / "lineage" / disease / f"{iso3}.json", {"disease": disease, "iso3": iso3, "snapshot_id": ctx.snapshot_id, "series": lineage})
        n_files += 2

    # ---- revisions (vintage): only values that differ from a series' first snapshot
    snap_ix = {s["id"]: i for i, s in enumerate(ctx.snapshots)}
    h = ctx.history.copy()
    h["si"] = h["snapshot_id"].map(snap_ix)
    h["disease"] = h["series_id"].str.split(".", n=1).str[0]
    base = h.groupby("series_id")["si"].transform("min")
    cnt = h.groupby(["series_id", "period"])["si"].transform("size")
    ch = h[(h["si"] != base) | (cnt > 1)]
    base_exc = h[base > 0].groupby("series_id")["si"].min()
    rev_index: dict = {}
    for disease, g in ch.groupby("disease"):
        g = g.assign(iso3=g["series_id"].str[-3:], skey=g["series_id"].str[:-4])
        countries = []
        for iso3, gc in g.groupby("iso3"):
            ser: dict = {}
            for (skey, period), gp in gc.sort_values("si").groupby(["skey", "period"]):
                ser.setdefault(skey, {})[period] = [[int(i), ts.safe(v)] for i, v in zip(gp["si"], gp["value"])]
            write_json(out / "revisions" / disease / f"{iso3}.json", {"disease": disease, "iso3": iso3, "changes": ser})
            countries.append(iso3)
        rev_index[disease] = countries
    write_json(out / "revisions" / "index.json", {
        "origin_type": "site-derived", "source_ids": ["uo_site"],
        "note": "Vintage reflects what this site retrieved and published, not necessarily when a source first released a number.",
        "snapshots": [s["id"] for s in ctx.snapshots], "countries_with_changes": rev_index,
        "base_exceptions": {k: int(v) for k, v in base_exc.items()}})

    # ---- overview per disease, flags, reconciliation
    ov_summary: list[dict] = []
    log("computing overview, flags, reconciliation")
    all_flags, movers, disease_out = [], [], []
    flag_rates: dict[str, dict] = {}
    for d in ctx.diseases_doc["diseases"]:
        did = d["id"]
        dmeta = meta[meta["disease"] == did]
        entry = {k: d.get(k) for k in ("id", "name", "icd11", "mesh", "data_type", "seasonal", "cadence", "aliases")}
        entry["has_timeseries"] = bool(len(dmeta))
        entry["badge"] = "timeseries" if len(dmeta) else "events-only"
        entry["rate_metric"] = bool(d.get("rate_metric", False))
        entry["map_metric"] = d.get("map_metric", "rate_per_100k")
        entry["default_skey"] = defaults.get(did)
        entry["series"] = []
        for r in dmeta.itertuples():
            ds = ctx.datasets[r.dataset_id]
            lg = lags[f"{r.dataset_id}|{r.period_type}"]
            st = stale_info(ctx, r.dataset_id, r.period_type, lg.get("widely_reported") or lg["data_edge"])
            entry["series"].append({
                "skey": r.skey, "dataset_id": r.dataset_id, "source_id": r.source_id, "origin_type": r.origin_type,
                "metric": r.metric, "case_definition": r.case_definition, "case_definition_detail": r.case_definition_detail,
                "surveillance_system": r.surveillance_system, "period_type": r.period_type, "chain_id": r.chain_id,
                "inputs": r.inputs, "n_places": int(r.n_places), "deep_link": ds["deep_link"], "link_kind": ds.get("link_kind", "deep"),
                "deep_link_places": ds.get("deep_link_places"), "case_definition_note": ds.get("case_definition_note"), "surveillance_system_note": ds.get("surveillance_system_note"),
                "date_basis": ds.get("date_basis", "source_period"), "date_basis_field": ds.get("date_basis_field"),
                "lag": lg, "stale": st["stale"], "freshness_days": st["freshness_days"],
                "retrieved_at": max((ctx.fetches[f]["retrieved_at"] for f in ctx.status.get(r.dataset_id, {}).get("fetch_ids", [])
                                     if f in ctx.fetches), default=None),
                "dataset_state": ctx.status.get(r.dataset_id, {}).get("state", "ok"),
            })
        rec_cfg = d.get("recent_series")
        recent = recent_reports(df, meta, rec_cfg, lags, ctx.now.date()) if rec_cfg else None
        entry["has_recent"] = bool(recent)
        entry["has_reports"] = bool((ctx.linked_reports or {}).get(did))
        if recent:
            write_json(out / "recent" / f"{did}.json", {"disease": did, "origin_type": "site-derived", "snapshot_id": ctx.snapshot_id, **recent})
            log(f"  recent {did}: {len(recent['places'])} places, newest {max(p['to'] for p in recent['places'].values())}")
        spread_key = (recent or {}).get("total", {}).get("skey") or defaults.get(did)
        entry["has_spread"] = bool(d.get("country_spread") and spread_key) and write_country_spread(
            ctx, out, df, did, meta[meta["skey"] == spread_key].iloc[0], lags[f"{meta_by.loc[spread_key]['dataset_id']}|{meta_by.loc[spread_key]['period_type']}"])
        disease_out.append(entry)
        if did not in defaults:
            continue
        dk = defaults[did]
        mrow = meta_by.loc[dk]
        ptype = mrow["period_type"]
        lg = lags[f"{mrow['dataset_id']}|{ptype}"]
        incf = lg["incomplete_from"]
        anchor = ts.period_add(incf, ptype, -1)
        w = WINDOW[ptype]
        win = [ts.period_add(anchor, ptype, -i) for i in range(w)][::-1]
        dd = df[df["skey"] == dk]
        piv = dd.pivot_table(index="period", columns="iso3", values="value", aggfunc="first")
        pct = entry["map_metric"] == "percent_positive"
        spec = pdet = None
        if pct:
            # Percent positive uses only detections and samples reported by the same system in the same week.
            pr = ts.flu_paired(df)
            if len(pr):
                spec = pr.pivot_table(index="period", columns="iso3", values="spec", aggfunc="first")
                pdet = pr.pivot_table(index="period", columns="iso3", values="det", aggfunc="first")
        latest = {}
        summed_months = ptype == "M" and "chain_monthly" in ctx.datasets[mrow["dataset_id"]]
        for iso3 in piv.columns:
            col = piv[iso3]
            vals = [col.get(p, np.nan) for p in win]
            present = [v for v in vals if not (isinstance(v, float) and np.isnan(v))]
            series_p = col.dropna()
            tr = signals.trend_summary(series_p.index.tolist(), series_p.tolist(), ptype, incf)
            rec = {"window": [win[0], win[-1]], "n_periods": len(present), "window_periods": w, "value": None, "metric_value": None, "trend": tr,
                   "last_period": series_p.index.max() if len(series_p) else None}
            if not pct and ptype in ("W", "M") and unconfirmed_zero(col, win, ptype):
                rec["zero_unconfirmed"] = True
            if len(present) * 2 >= w and present and (pct or len(present) == w):
                tot = float(sum(present))
                rec["value"] = ts.safe(tot)
                if pct:
                    if spec is not None and iso3 in spec.columns:
                        sp = np.array([spec[iso3].get(p, np.nan) for p in win], dtype=float)
                        dt_ = np.array([pdet[iso3].get(p, np.nan) for p in win], dtype=float)
                        okw = ~np.isnan(sp) & ~np.isnan(dt_)
                        sps = float(sp[okw].sum())
                        rec["specimens"] = ts.safe(sps)
                        rec["n_periods_paired"] = int(okw.sum())
                        if sps < 100:
                            rec["few_samples"] = True      # shown hatched: the share can swing by many points
                        if sps >= 50:
                            rec["detections_paired"] = ts.safe(float(dt_[okw].sum()))
                            rec["metric_value"] = round(100.0 * float(dt_[okw].sum()) / sps, 2)
                        else:
                            rec["not_computable"] = "too-few-paired-samples"
                    else:
                        rec["not_computable"] = "no-system-reports-both"
                elif pop.get(iso3):
                    rec["metric_value"] = round(tot / pop[iso3] * 1e5, 4)
            elif len(present) * 2 >= w and present:
                # Some weeks of the window are missing. The sum of the others is given, but no rate: it would either
                # look too low or contain weeks nobody reported.
                rec["value"] = ts.safe(float(sum(present)))
                rec["not_computable"] = "weeks-missing"
            latest[iso3] = rec
            # A month this site adds up holds four or five weekly reports, so a change between two such months can be
            # the calendar alone. It is never listed as a change.
            if not summed_months and tr.get("change_pct") is not None and tr["latest_complete"] >= ts.period_add(anchor, ptype, -2):
                movers.append({"disease": did, "iso3": iso3, "skey": dk, "period": tr["latest_complete"], "value": tr["value"],
                               "prev_period": tr["prev_period"], "prev_value": ts.safe(tr["prev_value"]), "change_pct": tr["change_pct"],
                               "abs_change": ts.safe(tr["value"] - tr["prev_value"]), "period_type": ptype})
        # A headline far behind the newest well-reported period is probably a mistake of this site, not of the source.
        by_n = dd.groupby("period")["iso3"].nunique().to_dict()
        own = signals.completeness_lag(by_n, lg["data_edge"], ptype) if ptype in ("W", "M") else None   # of this series, not of the whole dataset
        well = checks.newest_well_reported(by_n, (own or {}).get("usual_reporters"))
        behind = checks.headline_behind(well, anchor, ptype, ctx.datasets[mrow["dataset_id"]].get("headline_max_behind"))
        if behind:
            record_issue("headline-behind", "Headline figures far behind the data",
                         f"The headline for **{did}** shows {anchor}, but the source has a well-reported period {well}, {behind} periods later. "
                         "Please check the reporting lag of this dataset (`signals.estimate_lag`). The figure shown is correct for its period.",
                         dedupe_key=f"headline-behind-{did}")
        log(f"  headline {did}: {anchor} ({ptype}), lag {lg['lag_periods']} ({lg['basis']}), newest well-reported {well}, source up to {lg['data_edge']}, total {ts.safe(float(dd.loc[dd['period'] == anchor, 'value'].sum()))} from {by_n.get(anchor, 0)} places")
        prev = same_places(dd, anchor, ts.period_add(anchor, ptype, -1), "previous")
        no_rate = sorted(k for k, v in latest.items() if v.get("not_computable") == "weeks-missing")
        log(f"    from the same places, now and one period before: {prev and (prev['value'], prev['other_value'], prev['n'])}; no rate because weeks are missing: {no_rate}")
        edge = lg["data_edge"]
        gp = [ts.period_add(edge, ptype, -i) for i in range(GRID_PERIODS[ptype])][::-1]
        grid, grid_few = {}, {}
        for iso3 in piv.columns:
            col = piv[iso3]
            row = []
            for i, p in enumerate(gp):
                v = col.get(p, np.nan)
                if isinstance(v, float) and np.isnan(v):
                    row.append(None)
                elif pct:
                    s = spec[iso3].get(p, np.nan) if spec is not None and iso3 in spec.columns else np.nan
                    k = pdet[iso3].get(p, np.nan) if pdet is not None and iso3 in pdet.columns else np.nan
                    row.append(round(100.0 * k / s, 2) if not np.isnan(s) and not np.isnan(k) and s >= 20 else None)
                    if row[-1] is not None and s < 100:
                        grid_few.setdefault(iso3, []).append(i)      # shown hatched: the share can swing by many points
                else:
                    row.append(round(v / pop[iso3] * 1e5, 4) if pop.get(iso3) else None)
            if any(x is not None for x in row):
                grid[iso3] = row
        glob = dd.groupby("period").agg(v=("value", "sum"), n=("iso3", "nunique")).sort_index()
        # World totals move when the set of reporting countries changes, not only when disease activity does.
        # n_total says how many countries ever report in this series; the "constant panel" total keeps to the
        # countries that reported in at least 90% of the complete periods shown, so the set does not change.
        n_total = int(piv.shape[1])
        pw = [p for p in gp if p < incf]
        panel_cols = [c for c in piv.columns if pw and sum(1 for p in pw if p in piv.index and not np.isnan(piv.at[p, c])) >= 0.9 * len(pw)]
        panel = {"p": pw, "v": [ts.safe(float(np.nansum([piv.at[p, c] for c in panel_cols if p in piv.index]))) if panel_cols else None for p in pw],
                 "n": [sum(1 for c in panel_cols if p in piv.index and not np.isnan(piv.at[p, c])) for p in pw],
                 "n_panel": len(panel_cols), "min_coverage": 0.9, "method": {"name": "constant_panel_total", "version": "1"}}
        # Reporting health per country for this series: how many of the recent complete periods have a report, and
        # how far behind the newest complete period the country's latest report is. A map of rates is also a map
        # of who reports; this file lets the site say so country by country.
        rw = [ts.period_add(anchor, ptype, -i) for i in range(REPORTING_WINDOW[ptype])][::-1]
        rh = {}
        for iso3 in piv.columns:
            col = piv[iso3].dropna()
            if not len(col):
                continue
            present = sum(1 for p in rw if p in col.index)
            last_p = col.index.max()
            behind = 0
            if last_p < anchor:
                q = anchor
                while q > last_p and behind < 600:
                    q = ts.period_add(q, ptype, -1)
                    behind += 1
            rh[iso3] = {"present": present, "expected": len(rw), "completeness": round(present / len(rw), 3), "last_period": last_p, "periods_behind": behind}
        write_json(out / "reporting" / f"{did}.json", {
            "disease": did, "skey": dk, "period_type": ptype, "window": [rw[0], rw[-1]], "origin_type": "site-derived",
            "source_ids": [mrow["source_id"]], "snapshot_id": ctx.snapshot_id, "typical_lag_periods": lg.get("lag_periods"),
            "method": {"name": "reporting_health", "version": "1", "window_periods": len(rw)}, "places": rh})
        glob_out = {"p": glob.index.tolist(), "v": [ts.safe(v) for v in glob["v"]], "n": [int(n) for n in glob["n"]], "n_total": n_total}
        doubtful = sorted(k for k, v in latest.items() if v.get("zero_unconfirmed"))
        if doubtful:
            glob_out["zeros_unconfirmed"] = doubtful
        # What the headline is built from: world sums of the related series for the same period (measles: suspected,
        # WHO total, laboratory-confirmed; polio: wild and each vaccine-derived type). Each part keeps its own
        # country count, because the parts are not always reported by the same countries.
        breakdown = []
        for b in d.get("headline_breakdown", []):
            hit = dmeta[(dmeta["dataset_id"] == b["dataset"]) & (dmeta["case_definition"] == b["case_definition"])
                        & (dmeta["period_type"] == ptype) & (dmeta["metric"] == mrow["metric"])]
            if not len(hit):
                continue
            hk = hit.sort_values("n_places", ascending=False).iloc[0]
            part = df[(df["skey"] == hk["skey"]) & (df["period"] == anchor)]
            breakdown.append({"skey": hk["skey"], "dataset_id": b["dataset"], "source_id": hk["source_id"], "case_definition": b["case_definition"],
                              "detail": hk["case_definition_detail"], "period": anchor,
                              "value": ts.safe(float(part["value"].sum())) if len(part) else None, "n": int(part["iso3"].nunique())})
        glob_out["breakdown"] = breakdown
        # When one country makes up more than half of the total, the total mostly says something about that country.
        at = dd[(dd["period"] == anchor) & (dd["value"] > 0)].sort_values("value", ascending=False)
        if len(at) > 1 and at["value"].iloc[0] > 0.5 * at["value"].sum():
            glob_out["top"] = {"iso3": at["iso3"].iloc[0], "value": ts.safe(float(at["value"].iloc[0])), "share": round(float(at["value"].iloc[0] / at["value"].sum()), 4)}
        glob_out["same_places"] = [c for c in (same_places(dd, anchor, ts.period_add(anchor, ptype, -1), "previous"),
                                               same_places(dd, anchor, ts.period_add(anchor, ptype, -{"W": 52, "M": 12}[ptype]), "year_before") if ptype != "Y" else None) if c]
        glob_out["panel"] = {"n_panel": panel["n_panel"], "value_at_anchor": panel["v"][panel["p"].index(anchor)] if anchor in panel["p"] else None,
                             "prev_at_anchor": panel["v"][panel["p"].index(anchor) - 1] if anchor in panel["p"] and panel["p"].index(anchor) > 0 else None}
        ov_summary.append({"disease": did, "skey": dk, "origin_type": "site-derived", "source_ids": sorted({mrow["source_id"], "worldbank"} if not pct else {mrow["source_id"]}),
                           "snapshot_id": ctx.snapshot_id, "period_type": ptype, "incomplete_from": incf, "anchor": anchor, "newest_well_reported": well, "global": glob_out})
        write_json(out / "overview" / f"{did}.json", {
            "disease": did, "skey": dk, "origin_type": "site-derived", "source_ids": sorted({mrow["source_id"], "worldbank"} if not pct else {mrow["source_id"]}),
            "snapshot_id": ctx.snapshot_id, "period_type": ptype, "map_metric": entry["map_metric"],
            "method": {"name": "window_rate", "version": "2", "window_periods": w,
                       "population": "World Bank most recent year" if not pct else None},
            "anchor": anchor, "incomplete_from": incf, "data_edge": edge, "latest": latest,
            "grid": {"periods": gp, "values": grid, **({"few": grid_few} if grid_few else {})},
            "global": glob_out, "global_panel": panel,
        })
        # signal flags on the default series
        fl_rows = []
        tested = 0
        flag_basis, flag_params = "count", signals.FLAG_PARAMS
        if pct and spec is not None:
            # Influenza: the number of detections rises whenever more samples are tested, so flags are computed
            # on the share of tested samples that were positive, for periods with enough samples to mean something.
            flag_basis, flag_params = "percent_positive", {**signals.FLAG_PARAMS, **signals.POSITIVITY_FLAG_PARAMS}
        if ptype in signals.FLAG_PARAMS["min_count"]:
            for iso3 in piv.columns:
                s = piv[iso3].dropna()
                extra, reported, samples = {}, None, None
                if flag_basis == "percent_positive":
                    if iso3 not in spec.columns:
                        continue
                    reported = set(s.index)
                    sp, k = spec[iso3].dropna(), pdet[iso3].dropna()
                    idx = sp.index.intersection(k.index)
                    sp, k = sp[idx], k[idx]
                    ok = sp >= flag_params["min_specimens"]
                    samples = {p: (float(k[p]), float(sp[p])) for p in idx[ok]}
                    extra = {p: {"detections": ts.safe(float(k[p])), "specimens": ts.safe(float(sp[p]))} for p in idx[ok]}
                    s = (100.0 * k[ok] / sp[ok]).round(2)
                since = ts.period_add(anchor, ptype, 1 - signals.FLAG_PARAMS["lookback_periods" if ptype == "W" else "lookback_periods_monthly"])
                tested += int(((s.index >= since) & (s.index <= anchor)).sum())
                for f in signals.compute_flags(s.index.tolist(), s.tolist(), ptype, incf, bool(d.get("seasonal_check", d.get("seasonal"))), flag_params if flag_basis != "count" else None,
                                               reported=reported, samples=samples):
                    fl_rows.append({"disease": did, "iso3": iso3, "skey": dk, "series_id": f"{dk}.{iso3}", **f, "basis": flag_basis, **extra.get(f["period"], {}),
                                    "origin_type": "site-derived", "source_ids": [mrow["source_id"]], "params_version": "1"})
        write_json(out / "flags" / f"{did}.json", {"disease": did, "method": {**signals.FLAG_METHOD, "version": flag_params.get("method_version", signals.FLAG_METHOD["version"])}, "params": flag_params, "basis": flag_basis, "seasonal_check": bool(d.get("seasonal_check", d.get("seasonal"))),
                                                    "origin_type": "site-derived", "snapshot_id": ctx.snapshot_id, "flags": fl_rows})
        all_flags += fl_rows
        if tested:   # how often the method marks a period, so that a reader can judge what one flag is worth
            since = ts.period_add(anchor, ptype, 1 - signals.FLAG_PARAMS["lookback_periods" if ptype == "W" else "lookback_periods_monthly"])
            n = sum(f["status"] == "flagged" and since <= f["period"] <= anchor for f in fl_rows)
            flag_rates[did] = {"period_type": ptype, "from": since, "to": anchor, "place_periods": tested, "flagged": n, "per_100": round(100 * n / tested, 2)}

    recent_cut = {p: ts.period_add(ts.current_period(ctx.now.date(), p), p, -12) for p in ("W", "M")}
    recent_flags = [f for f in all_flags if f["status"] == "flagged"
                    and f["period"] >= recent_cut[meta_by.loc[f["skey"]]["period_type"]]]
    recent_flags.sort(key=lambda f: f["period"], reverse=True)
    write_json(out / "flags" / "recent.json", {"method": signals.FLAG_METHOD, "params": signals.FLAG_PARAMS, "origin_type": "site-derived",
                                                "snapshot_id": ctx.snapshot_id, "flags": recent_flags})

    log("  recent flags:", json.dumps({d: sum(f["disease"] == d for f in recent_flags) for d in sorted({f["disease"] for f in recent_flags})}))
    rec = ts.reconcile(df, leave_out={k for k, v in ctx.datasets.items() if v.get("part_of_disease")})
    rec_summary = {}
    for disease, g in rec.groupby("disease"):
        byc = {}
        for iso3, gc in g[g["disagree"]].groupby("iso3"):
            byc[iso3] = [{"period": r.period, "period_type": r.period_type, "metric": r.metric, "case_definition": r.case_definition,
                          "datasets": r.sources.split(","), "values": [float(v) for v in r.values.split(",")],
                          "series_ids": r.series_ids.split(","), "disagree": bool(r.disagree)} for r in gc.sort_values("period").itertuples()]
        write_json(out / "reconcile" / f"{disease}.json", {
            "disease": disease, "origin_type": "site-derived", "method": {"name": "reconcile_pairwise", "version": "2", "rel_tol": 0.05, "abs_tol": 5},
            "source_ids": sorted({ctx.datasets[x]["source_id"] for s in g["sources"] for x in s.split(",")}),
            "snapshot_id": ctx.snapshot_id,
            "note": "Only periods where sources disagree are listed; every source's full series is in ts/{disease}/{iso3}.json.",
            "overlap_counts": {k: int(v) for k, v in g.groupby("iso3").size().items()}, "countries": byc})
        rec_summary[disease] = {"overlaps": int(len(g)), "disagreements": int(g["disagree"].sum()),
                                "datasets": sorted({x for s in g["sources"] for x in s.split(",")})}

    write_json(out / "diseases.json", {"vocabulary_version": ctx.diseases_doc["vocabulary_version"], "snapshot_id": ctx.snapshot_id,
                                       "case_definitions": ["confirmed", "probable", "suspected", "notified", "unknown", "mixed", "not_applicable"],
                                       "reconciliation": rec_summary, "diseases": disease_out})

    # ---- events
    log("writing events")
    idx = []
    ts_diseases = {d["id"] for d in disease_out if d["has_timeseries"]}
    from .events import public_history, public_reports, withhold_unchecked
    histories = {}
    for e in ctx.events:
        e = dict(e)
        e["snapshot_id"] = ctx.snapshot_id
        e["history"] = public_history(e, ctx.event_history.get(e["event_id"], []))
        e["reports"] = public_reports(e)
        histories[e["event_id"]] = e["history"]
        e["linked_series"] = [{"disease": e["disease"], "iso3": c} for c in e["countries"] if e["disease"] in ts_diseases
                              and (out / "ts" / e["disease"] / f"{c}.json").exists()]
        write_json(out / "events" / f"{e['event_id']}.json", e)
        latest = e["reports"][-1]
        idx.append({"event_id": e["event_id"], "disease": e["disease"], "name_in_source": e["name_in_source"], "countries": e["countries"],
                    **({"geographic_scope": e["geographic_scope"]} if e.get("geographic_scope") else {}),
                    "first_report": e["first_report"], "last_report": e["last_report"], "status": e["status"], "status_basis": e["status_basis"],
                    "cases": e["cases"], "deaths": e["deaths"], "n_reports": len(e["reports"]), "source_ids": e["source_ids"],
                    "rank": e["rank"], "latest_title": latest["title"], "latest_url": latest["url"], "quality_flags": e["quality_flags"],
                    "locations": [{k: l.get(k) for k in ("iso3", "precision", "lon", "lat", "name")} for l in e["locations"]],
                    "origin_type": "site-derived", "days_since_last_report": e["days_since_last_report"],
                    "counts_suppressed": e.get("counts_suppressed"), "counts_withheld": e.get("counts_withheld") or {}, "supersedes": e.get("supersedes", []),
                    "countries_over": sorted(set(e.get("countries_over") or {}) | {c for c, v in e.get("country_status", {}).items() if v["status"] == "ended"}),
                    "country_status": {c: {k: v[k] for k in ("status", "date", "published")} for c, v in e.get("country_status", {}).items()}, "what": e.get("what"), "country_counts": {c: {k: {"value": v[k]["value"], "as_of": v[k]["as_of"], "data_as_of": v[k].get("data_as_of"), "checked": True} for k in ("cases", "deaths") if k in v}
                                                              for c, v in (e.get("country_counts") or {}).items()}})
    idx.sort(key=lambda x: (-x["rank"]["score"], x["event_id"]))
    for x in idx:   # the sentences readers see first, for whoever checks a build
        if x["rank"]["active"]:
            log(f"  what {x['event_id']}: {(x['what'] or {}).get('quote') or '(no sentence)'}")
    from .events import RANK_METHOD, GROUP_METHOD, GEOCODE_METHOD, NO_RECENT_UPDATE_DAYS
    # The home page needs only the events still being reported, and the per-disease world totals: two small files
    # instead of the full event index and every disease's overview grid.
    write_json(out / "events" / "active.json", {
        "snapshot_id": ctx.snapshot_id, "origin_type": "site-derived", "source_ids": sorted({s for e in idx if e["rank"]["active"] for s in e["source_ids"]}),
        "methods": {"ranking": RANK_METHOD}, "n_events": len(idx), "events": [e for e in idx if e["rank"]["active"]]})
    write_json(out / "overview" / "summary.json", {"snapshot_id": ctx.snapshot_id, "origin_type": "site-derived", "diseases": ov_summary})
    write_json(out / "events" / "index.json", {
        "snapshot_id": ctx.snapshot_id, "origin_type": "site-derived", "source_ids": sorted({s for e in idx for s in e["source_ids"]}),
        "methods": {"ranking": RANK_METHOD, "grouping": GROUP_METHOD, "geocoding": GEOCODE_METHOD,
                    "no_recent_update_days": NO_RECENT_UPDATE_DAYS}, "unmapped_names": ctx.unmapped, "events": idx})
    # What each event looked like at every snapshot in which it changed (status, stated counts, number of notices),
    # in one small file, so two snapshots can be compared without opening every event.
    write_json(out / "events" / "history.json", {
        "snapshot_id": ctx.snapshot_id, "origin_type": "site-derived", "source_ids": sorted({s for e in idx for s in e["source_ids"]}),
        "note": "One entry per snapshot in which the event changed. A count is given only when a person checked it against the notice; 'not_checked' names those left out.",
        "events": {e["event_id"]: {"disease": e["disease"], "countries": e["countries"], "history": histories[e["event_id"]]} for e in idx}})

    # Event pages that were published once and are not any more (and were not merged into another event). Their
    # addresses answer with a short notice and a link to the corrections log instead of "page not found".
    live = {e["event_id"] for e in idx} | {o for e in idx for o in e["supersedes"]}
    write_json(out / "events" / "withdrawn.json", {
        "snapshot_id": ctx.snapshot_id, "origin_type": "site-derived",
        "events": {eid: {"last_snapshot": h[-1]["snapshot_id"], "last_report": h[-1].get("last_report")}
                   for eid, h in sorted(ctx.event_history.items()) if eid not in live and h}})

    # ---- feeds: recent official notices per disease and per country, as Atom files. Static files, no accounts:
    # a feed reader fetches them like any other file. Entries are the notices' own titles and links.
    write_feeds(ctx, out)

    # ---- reports from other organizations, listed by title and link
    linked_ds = load_yaml(CONFIG / "datasets.yaml")["linked_reports"]
    for did, doc in reports_mod.documents(ctx.linked_reports or {}, linked_ds, ctx.linked_reports_at, ctx.snapshot_id).items():
        write_json(out / "reports" / f"{did}.json", doc)

    # ---- vaccination coverage: background for country pages
    if ctx.coverage:
        write_json(out / "vaccine_coverage.json", {"snapshot_id": ctx.snapshot_id, **ctx.coverage})

    # ---- quality, sources, weekly, changelog
    quality = build_quality(ctx, meta, lags, defaults, flag_rates)
    write_json(out / "quality.json", quality)
    src_out = []
    for sid, s in ctx.registry.items():
        if s["kind"] == "test":
            continue
        dsq = [q for q in quality["datasets"] if q["source_id"] == sid]
        src_out.append({**s, "datasets": [q["dataset_id"] for q in dsq],
                        "last_success": max((q["last_success"] for q in dsq if q["last_success"]), default=None),
                        "stale": any(q["stale"] for q in dsq), "state": "quarantined" if any(q["state"] != "ok" for q in dsq) else "ok"})
    write_json(out / "sources.json", {"registry_version": 1, "snapshot_id": ctx.snapshot_id, "sources": src_out})
    ctx.report_days = {e["event_id"]: [r["published"] for r in e["reports"]] for e in ctx.events}
    weekly = build_weekly(ctx, idx, movers, recent_flags, meta_by, lags)
    write_json(out / "weekly" / f"{weekly['week']}.json", weekly)
    write_json(out / "weekly" / "latest.json", weekly)
    prev_weeks = sorted({p.stem for p in (DATA_OUT / "weekly").glob("*-W*.json")} | {weekly["week"]}) if (DATA_OUT / "weekly").exists() else [weekly["week"]]
    ly, lw, _ = (ctx.now.date() - dt.timedelta(days=7)).isocalendar()
    last_week = {"week": f"{ly}-W{lw:02d}"}
    for wk in prev_weeks:
        srcf = DATA_OUT / "weekly" / f"{wk}.json"
        if wk != weekly["week"] and srcf.exists():
            old = read_json(srcf, {})
            if old.get("week") == last_week["week"]:
                old = build_weekly(ctx, idx, movers, recent_flags, meta_by, lags, day=ctx.now.date() - dt.timedelta(days=7), kept=old)
            for k in ("new_events", "updated_events"):
                old[k] = [withhold_unchecked(e) for e in old.get(k) or []]
            write_json(out / "weekly" / f"{wk}.json", old)
    write_json(out / "weekly" / "index.json", {"weeks": prev_weeks})
    write_json(out / "changelog.json", build_changelog())

    # ---- bulk exports + catalog
    log("writing bulk exports")
    from .export import write_bulk
    bulk = write_bulk(ctx, out, meta, lags, defaults, all_flags, idx)

    # ---- snapshot manifest + top-level manifest
    files = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.parts[len(out.parts)] in ("bulk",):
            files.append({"path": str(p.relative_to(out)), "sha256": _sha(p), "bytes": p.stat().st_size})
    snap_manifest = {
        "snapshot_id": ctx.snapshot_id, "created_at": next(s["created_at"] for s in ctx.snapshots if s["id"] == ctx.snapshot_id),
        "immutable": True, "schema_version": SCHEMA_VERSION,
        "note": "Vintage reflects what this site retrieved and published, not necessarily when a source first released a number.",
        "raw_files": [{k: f[k] for k in ("fetch_id", "dataset_id", "source_id", "url", "retrieved_at", "raw_file_hash", "bytes",
                                         "archive_public", "archive_key", "link_kind")}
                      for f in list(ctx.fetches.values()) + list(ctx.ref_fetches.values())],
        "data_files": files, "licenses": {sid: s["license"] for sid, s in ctx.registry.items() if s["kind"] != "test"}}
    snapdir = out / "snapshots"
    snapdir.mkdir(parents=True, exist_ok=True)
    if (DATA_OUT / "snapshots").exists():  # earlier manifests are immutable: carry them over untouched
        for p in (DATA_OUT / "snapshots").glob("*.json"):
            shutil.copy(p, snapdir / p.name)
    if not (snapdir / f"{ctx.snapshot_id}.json").exists():
        write_json(snapdir / f"{ctx.snapshot_id}.json", snap_manifest, compact=False)
    manifest = {
        "schema_version": SCHEMA_VERSION, "generated_at": iso(ctx.now), "snapshot_id": ctx.snapshot_id, "snapshots": ctx.snapshots,
        "datasets": {q["dataset_id"]: q for q in quality["datasets"]}, "bulk": bulk,
        "counts": {"records": int(len(df)), "series": int(df["series_id"].nunique()), "events": len(idx),
                   "countries": int(df["iso3"].nunique()), "diseases_with_timeseries": len(defaults)},
        "endpoints": {"sources": "sources.json", "diseases": "diseases.json", "places": "places.json", "vaccine_coverage": "vaccine_coverage.json", "timeseries": "ts/{disease}/{iso3}.json",
                      "lineage": "lineage/{disease}/{iso3}.json", "revisions": "revisions/{disease}/{iso3}.json", "events": "events/index.json",
                      "event": "events/{event_id}.json", "flags": "flags/{disease}.json", "overview": "overview/{disease}.json", "recent": "recent/{disease}.json", "reports": "reports/{disease}.json",
                      "reconcile": "reconcile/{disease}.json", "quality": "quality.json", "snapshot": "snapshots/{snapshot_id}.json",
                      "weekly": "weekly/latest.json", "catalog": "catalog/dcat.jsonld", "datapackage": "catalog/datapackage.json"}}
    write_json(out / "manifest.json", manifest, compact=False)

    # ---- atomic swap
    old = DATA_OUT.parent / (DATA_OUT.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if DATA_OUT.exists():
        os.replace(DATA_OUT, old)
    os.replace(out, DATA_OUT)
    if old.exists():
        shutil.rmtree(old)
    return {"snapshot_id": ctx.snapshot_id, "files": n_files, **manifest["counts"], "flags_recent": len(recent_flags),
            "quarantined": [q["dataset_id"] for q in quality["datasets"] if q["state"] != "ok"]}


def build_quality(ctx: Context, meta: pd.DataFrame, lags: dict, defaults: dict | None = None, flag_rates: dict | None = None) -> dict:
    """Public data-quality table, built only from pipeline outputs."""
    linkcheck = read_json(STATE / "linkcheck.json", {})
    rows = []
    hist = ctx.history
    n_snap = len(ctx.snapshots)
    for dsid, ds in ctx.datasets.items():
        st = ctx.status.get(dsid, {})
        g = ctx.df[(ctx.df["dataset_id"] == dsid) & (ctx.df["origin_type"] != "site-derived") | ((ctx.df["dataset_id"] == dsid) & bool(ds.get("derived")))]
        g = g[g["surveillance_system"] != "all_reported"]
        g = g[g["case_definition"] != "mixed"]
        ptypes = sorted(g["period_type"].unique()) if len(g) else []
        ptype = ds.get("period_type") if ds.get("period_type") in ptypes else (ptypes[0] if ptypes else None)
        gp = g[g["period_type"] == ptype] if ptype else g
        lg = lags.get(f"{dsid}|{ptype}", {})
        edge = lg.get("data_edge")
        comp = None
        # Completeness is that of the series this site shows for the disease, when this dataset holds it. Pooling every series
        # of a dataset hides that a place stopped sending the one that matters.
        shown = (defaults or {}).get(ds["disease"])
        if ptype and shown and (gp["skey"] == shown).any():
            gp = gp[gp["skey"] == shown]
        else:
            shown = None
        if ptype and edge:
            incf = lg["incomplete_from"]
            last = [ts.period_add(incf, ptype, -i - 1) for i in range(FRESH_LAST[ptype])]
            places_ever = gp["iso3"].nunique()
            got = gp[gp["period"].isin(last)].groupby("period")["iso3"].nunique().sum()
            comp = round(float(got) / (places_ever * len(last)), 3) if places_ever else None
        prefix = f"{ds['disease']}.{dsid}."
        rr = None
        if hist is not None and n_snap > 1:
            hh = hist[hist["series_id"].str.startswith(prefix)]
            tot = hh.groupby(["series_id", "period"]).ngroups
            revd = int((hh.groupby(["series_id", "period"])["value"].size() > 1).sum())
            rr = round(revd / tot, 4) if tot else None
        si = stale_info(ctx, dsid, ptype, lg.get("widely_reported") or edge)
        rows.append({
            "dataset_id": dsid, "source_id": ds["source_id"], "disease": ds["disease"], "kind": "timeseries",
            "last_success": st.get("last_success"), "last_checked": st.get("last_checked"), "last_changed": st.get("last_changed"),
            "state": st.get("state", "ok"), "error": st.get("error"), "last_good_snapshot": st.get("last_good_snapshot"),
            "expected_cadence": si["cadence"], "freshness_days": si["freshness_days"], "stale": si["stale"], "stale_after_days": si["stale_after_days"],
            "latest_period": edge, "widely_reported": lg.get("widely_reported"), "period_type": ptype, "completeness": comp,
            "completeness_basis": f"share of ever-reporting places present in the {FRESH_LAST.get(ptype, 0)} most recent complete periods" if ptype else None,
            "completeness_series": shown, "freshness_period": lg.get("widely_reported") or edge,
            "places": int(gp["iso3"].nunique()) if len(gp) else 0, "records": int(len(g)),
            "revision_rate": rr, "revision_rate_basis": f"{n_snap} snapshot(s)" + ("; not yet measurable" if n_snap < 2 else ""),
            "lag": lg or None,
            "latest_shown": ts.period_add(lg["incomplete_from"], ptype, -1) if lg.get("incomplete_from") and ptype else None, "known_gaps": [x for x in [ds.get("surveillance_system_note")] if x],
            "link_check": linkcheck.get(ds["deep_link"].split("{")[0].rstrip("?&"), linkcheck.get(ds["source_id"], {"status": "not-checked"})),
            "license": ctx.registry[ds["source_id"]]["license"], "redistribute_raw": ctx.registry[ds["source_id"]]["redistribute_raw"],
            "origin_type": "site-derived"})
    cfg = load_yaml(CONFIG / "datasets.yaml")
    linked = [r for rs in (ctx.linked_reports or {}).values() for r in rs]
    for ds in [*cfg["events"], cfg["linked_reports"]]:
        st = ctx.status.get(ds["id"], {})
        reps = [r for e in ctx.events for r in e["reports"] if r["dataset_id"] == ds["id"]] if ds in cfg["events"] else linked
        last = max((r["published"] for r in reps), default=None)
        age = (ctx.now.date() - dt.date.fromisoformat(last)).days if last else None
        cad = ctx.registry[ds["source_id"]]["cadence"]
        rows.append({"dataset_id": ds["id"], "source_id": ds["source_id"], "disease": None, "kind": "events" if ds in cfg["events"] else "reports",
                     "last_success": st.get("last_success"), "last_checked": st.get("last_checked"), "last_changed": st.get("last_changed"),
                     "state": st.get("state", "ok"), "error": st.get("error"), "last_good_snapshot": st.get("last_good_snapshot"),
                     "expected_cadence": cad, "freshness_days": age, "stale": bool(age is not None and age > 45), "stale_after_days": 45,
                     "latest_period": last, "period_type": None, "completeness": None, "completeness_basis": None, "places": None,
                     "records": len(reps), "revision_rate": None, "revision_rate_basis": None, "lag": None, "known_gaps": [],
                     "link_check": linkcheck.get(ds["source_id"], {"status": "not-checked"}),
                     "license": ctx.registry[ds["source_id"]]["license"], "redistribute_raw": ctx.registry[ds["source_id"]]["redistribute_raw"],
                     "origin_type": "site-derived"})
    if ctx.coverage:
        ds, st, years = cfg["vaccine_coverage"], ctx.status.get(cfg["vaccine_coverage"]["id"], {}), ctx.coverage["years"]
        src = ctx.registry[ds["source_id"]]
        age = (ctx.now.date() - dt.date(years[-1], 12, 31)).days
        rows.append({"dataset_id": ds["id"], "source_id": ds["source_id"], "disease": None, "kind": "coverage",
                     "last_success": st.get("last_success"), "last_checked": st.get("last_checked"), "last_changed": st.get("last_changed"),
                     "state": st.get("state", "ok"), "error": st.get("error"), "last_good_snapshot": None, "expected_cadence": src["cadence"],
                     "freshness_days": age, "stale": age > 600, "stale_after_days": 600,   # WHO publishes a year in July of the next one
                     "latest_period": f"{years[-1]}-01-01", "period_type": "Y", "completeness": None, "completeness_basis": None, "places": len(ctx.coverage["places"]),
                     "records": sum(v is not None for p in ctx.coverage["places"].values() for s in p.values() for v in s["values"]),
                     "revision_rate": None, "revision_rate_basis": None, "lag": None,
                     "known_gaps": ["WHO's immunization database has newer revisions, under terms that do not allow reuse here without permission."],
                     "link_check": linkcheck.get(ds["source_id"], {"status": "not-checked"}), "license": src["license"], "redistribute_raw": src["redistribute_raw"],
                     "origin_type": "site-derived"})
    return {"generated_at": iso(ctx.now), "snapshot_id": ctx.snapshot_id, "origin_type": "site-derived", "source_ids": ["uo_site"],
            "n_snapshots": n_snap, "flag_rates": flag_rates or {}, "datasets": rows}


def same_places(dd: pd.DataFrame, a: str, b: str, kind: str) -> dict | None:
    """The world total of period ``a`` beside that of ``b``, from the places that reported both (``same_places`` v2).

    World totals also move when more or fewer places report. This adds up only places that reported both periods, and says
    which share of each full total they make up. v1 left the comparison out when that share was below 90%, which was
    exactly when a reader needed it.
    """
    va = dd.loc[dd["period"] == a].set_index("iso3")["value"]
    vb = dd.loc[dd["period"] == b].set_index("iso3")["value"]
    both = va.index.intersection(vb.index)
    if len(both) < 5 or va.sum() <= 0 or vb.sum() <= 0:
        return None
    sa, sb = float(va[both].sum()), float(vb[both].sum())
    return {"kind": kind, "period": a, "other": b, "value": ts.safe(sa), "other_value": ts.safe(sb), "n": int(len(both)),
            "share": round(sa / float(va.sum()), 4), "other_share": round(sb / float(vb.sum()), 4), "method": {"name": "same_places", "version": "2"}}


def unconfirmed_zero(col: pd.Series, win: list[str], ptype: str, look_back: int = 6, min_total: float = 20) -> bool:
    """A zero that may be a missing report (method ``unconfirmed_zero`` v1).

    Sources that publish running totals show no change both when nothing happened and when nothing was sent. The zero is
    marked when the place reported in at least four of the six periods before it, usually with cases, and with at least
    20 cases in all."""
    now = [col.get(p, np.nan) for p in win]
    if any(np.isnan(v) or v != 0 for v in now):
        return False
    before = [v for v in (col.get(ts.period_add(win[0], ptype, -i), np.nan) for i in range(1, look_back + 1)) if not np.isnan(v)]
    return len(before) >= 4 and float(np.median(before)) > 0 and sum(before) >= min_total


def newly_flagged(recent_flags: list[dict], today: dt.date, start: str) -> list[dict]:
    """Flags this site had not shown before ``start``.

    The first day of every flag is kept in state. When the way flags are worked out changes, all present flags count as
    known: they are news from this site, not from a source."""
    path = STATE / "flags_seen.json"
    rule = hashlib.sha1(json.dumps([signals.FLAG_METHOD, signals.FLAG_PARAMS, signals.POSITIVITY_FLAG_PARAMS], sort_keys=True).encode()).hexdigest()[:10]
    seen = read_json(path, {})
    known = seen.get("first_seen", {}) if seen.get("rule") == rule else None
    ids = {f"{f['series_id']}@{f['period']}": f for f in recent_flags}
    first = {i: (known.get(i, today.isoformat()) if known is not None else None) for i in ids}
    # a flag that drops out for a day and returns is not new
    keep = {**{i: d for i, d in (known or {}).items() if i.rsplit("@", 1)[1] >= (today - dt.timedelta(days=800)).isoformat()}, **first}
    write_json(path, {"rule": rule, "first_seen": keep}, compact=False)
    return [f for i, f in ids.items() if first[i] and first[i] >= start]


MOVER_RULE = {"min_change_pct": 25, "min_value": 50, "min_fall": 50, "period_types": ["W", "M"]}


def weekly_movers(movers: list[dict], history: pd.DataFrame | None, start: str, limit: int = 15, end: str | None = None, lags: dict | None = None) -> list[dict]:
    """The largest changes that belong in the briefing of the week from ``start`` to ``end``, largest first.

    A change belongs to the week in which the newer of its two figures first counted as complete, or was revised after
    that. Until December 2026 only figures published or revised in that week were listed. A figure is published while it is
    still incomplete, so most changes were left out of every briefing. Yearly series never belong: a change between two
    years is not news of a week. Both figures are the source's own. A series this site has only just added to a dataset it
    already had is not news from the source either.
    """
    out = [m for m in movers if m["period_type"] != "Y" and m["value"] is not None and m["prev_value"] is not None and abs(m["change_pct"]) >= MOVER_RULE["min_change_pct"]
           and (m["value"] >= MOVER_RULE["min_value"] or m["abs_change"] <= -MOVER_RULE["min_fall"])]
    if history is None or not out:
        return []
    day = history["snapshot_id"].str[:8]
    recent = history[(day >= start.replace("-", "")) & (day <= (end or "9999").replace("-", ""))]
    dataset = history["series_id"].str.split(".").str[:2].str.join(".")
    first = history.groupby("series_id")["snapshot_id"].min()
    began = history.groupby(dataset)["snapshot_id"].min()
    added = {s for s, snap in first.items() if snap > began[".".join(s.split(".")[:2])]}
    news = {(s, p) for s, p, snap in zip(recent["series_id"], recent["period"], recent["snapshot_id"]) if not (s in added and snap == first[s])}
    earlier = history[(day < start.replace("-", "")) & history["value"].notna()]
    group = earlier["series_id"].str.split(".").str[1] + "|" + earlier["series_id"].str.split(".").str[-2]
    edge_then = earlier.groupby(group)["period"].max().to_dict()

    def newly_complete(m: dict) -> bool:
        key = f"{m['skey'].split('.')[1]}|{m['period_type']}"
        lag, edge = (lags or {}).get(key, {}).get("lag_periods"), edge_then.get(key)
        s = f"{m['skey']}.{m['iso3']}"
        return lag is not None and edge is not None and first.get(s, "9")[:8] < start.replace("-", "") and m["period"] >= ts.period_add(edge, m["period_type"], 1 - lag)

    out = [m for m in out if (f"{m['skey']}.{m['iso3']}", m["period"]) in news or newly_complete(m)]
    return sorted(out, key=lambda m: (-abs(m["abs_change"]), m["skey"], m["iso3"]))[:limit]


def build_weekly(ctx: Context, idx: list, movers: list, recent_flags: list, meta_by, lags: dict | None = None, day: dt.date | None = None, kept: dict | None = None) -> dict:
    """What changed in one calendar week, Monday to Sunday: neutral, factual, with lag caveats attached to every mover.

    ``day`` is any day of that week (default: today). A week is written again in the week after it, so that a notice
    published on its last day is not missing from both; ``kept`` is that week's earlier file, whose changes and flags stay,
    because the newest figures of today can no longer show them. An event with a notice from after that week keeps the state it
    had then."""
    today = ctx.now.date()
    y, w, wd = (day or today).isocalendar()
    monday = (day or today) - dt.timedelta(days=wd - 1)
    sunday = monday + dt.timedelta(days=6)
    start, end = monday.isoformat(), min(sunday, today).isoformat()
    a, b = start.replace("-", ""), end.replace("-", "")
    new_events = [e for e in idx if start <= e["first_report"] <= end]
    first_in = {r["event_id"]: r for r in new_events}
    updated = [e for e in idx if e["first_report"] < start and any(start <= d <= end for d in (ctx.report_days or {}).get(e["event_id"], [e["last_report"]])) and e["event_id"] not in first_in]
    if kept is not None:
        was = {e["event_id"]: e for k in ("new_events", "updated_events") for e in kept.get(k) or []}
        new_events, updated = ([as_known_by(e, end, was.get(e["event_id"]), (ctx.report_days or {}).get(e["event_id"], []), ctx.event_history.get(e["event_id"], []))
                                for e in rows] for rows in (new_events, updated))
    status_changes = []
    for eid, h in ctx.event_history.items():
        for before, now in zip(h, h[1:]):
            if now["status"] != before["status"] and a <= now["snapshot_id"][:8] <= b:
                status_changes.append({"event_id": eid, "from": before["status"], "to": now["status"], "snapshot_id": now["snapshot_id"]})
    if kept is not None:
        mv, total, newly = kept.get("movers", []), kept.get("movers_total"), kept.get("new_flags", [])
    else:
        every = weekly_movers(movers, ctx.history, start, limit=10_000, end=end, lags=lags)
        mv, total, newly = every[:15], len(every), newly_flagged(recent_flags, today, start)
    cl = build_changelog()
    corr = [c for c in cl["entries"] if start <= c["date"] <= end]
    return {"week": f"{y}-W{w:02d}", "from": start, "to": end, "week_ends": sunday.isoformat(), "generated_at": iso(ctx.now), "snapshot_id": ctx.snapshot_id,
            "origin_type": "site-derived", "source_ids": sorted({s for e in new_events + updated for s in e["source_ids"]} | {"uo_site"}),
            "new_events": new_events, "updated_events": updated, "status_changes": status_changes,
            "movers": mv, "movers_total": total, "movers_rule": MOVER_RULE,
            "movers_caveat": "Changes compare the two most recent periods that are not marked likely incomplete. They can still be revised. Yearly figures are not listed, and both figures are the source's own.",
            "new_flags": newly, "corrections": corr}


def as_known_by(e: dict, end: str, before: dict | None, days: list[str], history: list[dict]) -> dict:
    """An event as a finished week's briefing may show it. With a notice newer than the week, the state written during that
    week is used; for an event first seen later, only what that week's notices settle by themselves is kept."""
    if e["last_report"] <= end:
        return e
    if before is not None:
        return before
    by = [d for d in days if d <= end]
    then = [h for h in history if h["snapshot_id"][:8] <= end.replace("-", "")]
    return {**e, "last_report": max(by, default=e["first_report"]), "n_reports": len(by) or 1, "status": then[-1]["status"] if then else "reported", "cases": None, "deaths": None,
            "counts_withheld": {}, "country_counts": {}, "country_status": {}, "countries_over": [], "what": None}


def build_changelog() -> dict:
    """Changelog and corrections, parsed from CORRECTIONS.md, CHANGELOG.md and docs/METHODS_CHANGELOG.md.

    Format: '## YYYY-MM-DD — title' headings followed by free text; '<!-- type: correction|methodology|pipeline|mapping|release -->'.
    """
    entries = []
    for fn, default_type in (("CORRECTIONS.md", "correction"), ("CHANGELOG.md", "release"), ("docs/METHODS_CHANGELOG.md", "methodology")):
        p = ROOT / fn
        if not p.exists():
            continue
        cur = None
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^##\s+(\d{4}-\d{2}-\d{2})\s*[—–-]\s*(.+)$", line)
            if m:
                cur = {"date": m.group(1), "title": m.group(2).strip(), "type": default_type, "body": "", "file": fn}
                entries.append(cur)
            elif cur is not None:
                t = re.match(r"^<!--\s*type:\s*([a-z-]+)\s*-->", line.strip())
                if t:
                    cur["type"] = t.group(1)
                elif not line.startswith("# "):
                    cur["body"] += line + "\n"
        for e in entries:
            e["body"] = e["body"].strip()
    entries.sort(key=lambda e: e["date"], reverse=True)
    return {"origin_type": "site-derived", "source_ids": ["uo_site"], "entries": entries}
