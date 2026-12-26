"""Weekly counts by first-level region, and what they show on a map.

Three steps, each a pure function of its inputs:

  * weekly tables per country (``regional_weekly`` v1), read from sources that publish regions by week;
  * how many regions report cases, which ones are new, and which of their neighbours reported before
    (``regional_spread`` v1): counting only, no statement about how a disease moved;
  * neighbouring regions whose rates are high together (``regional_clusters`` v1): a permutation test on rates.

What this module will not do: fill in a missing week, treat a missing report as zero, rate risk, or forecast. A cluster
describes reported figures. Regions that test and report more also show higher rates.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import re

import numpy as np
import pandas as pd

from .core import SchemaChange

WEEKS_KEPT = 104
WINDOW = 4                 # weeks added up for a map value
QUIET_WEEKS = 8            # a region is "newly reporting" after at least this many reported weeks without a case
CLUSTER = {"permutations": 9999, "fdr": 0.05, "min_regions": 10, "min_share_reporting": 0.8, "min_cases": 30, "seed": 20261226}
WEEKLY_METHOD = {"name": "regional_weekly", "version": "1", "window_weeks": WINDOW}
SPREAD_METHOD = {"name": "regional_spread", "version": "1"}
CLUSTER_METHOD = {"name": "regional_clusters", "version": "1", **CLUSTER}
COLS = ["iso3", "name", "period", "value"]


def add_weeks(p: str, n: int) -> str:
    return (dt.date.fromisoformat(p) + dt.timedelta(days=7 * n)).isoformat()


# ----------------------------------------------------------------------------- sources

def mmwr_monday(year: int, week: int) -> str:
    """The Monday inside a US epidemiological week (Sunday to Saturday; week 1 is the first with four days in the year)."""
    jan4 = dt.date(year, 1, 4)
    sunday = jan4 - dt.timedelta(days=(jan4.weekday() + 1) % 7)
    return (sunday + dt.timedelta(days=7 * (week - 1) + 1)).isoformat()


def nndss_weekly(content: bytes, labels: list[str], join: dict[str, tuple[str, str]]) -> pd.DataFrame:
    """Cases added in each weekly table of the US NNDSS, by reporting area.

    The tables are published as they stood each week. The count for a single week misses cases reported late, so the
    difference between two cumulative counts is used: what was added since the table before. It belongs to the week of
    the report, not of the illness. A cumulative count that fell (a correction) gives no figure for that week.
    ``join`` adds areas that report apart (New York City and the rest of New York State), only when both have a figure.
    """
    rows = json.loads(content)
    need = {"year", "week", "label", "location1"}
    if not isinstance(rows, list) or not rows or not need <= set().union(*(r.keys() for r in rows[:200])):
        raise SchemaChange("NNDSS weekly data: expected rows with year, week, label, location1", expected=sorted(need),
                           found=sorted(rows[0].keys()) if isinstance(rows, list) and rows else [])
    cum: dict[tuple, float | None] = {}
    for r in rows:
        if r.get("label") not in labels or not r.get("location1"):
            continue
        name = str(r["location1"]).strip()
        name = name.title().replace(" Of ", " of ").replace("U.s.", "U.S.") if name.isupper() else name
        v = float(r["m3"]) if r.get("m3") not in (None, "") else 0.0 if str(r.get("m3_flag", "")).strip() == "-" else None
        cum[(name, r["label"], int(r["year"]), int(r["week"]))] = v
    names = sorted({k[0] for k in cum})
    weeks = sorted({k[2:] for k in cum})
    val: dict[tuple, float | None] = {}
    for n in names:
        for y, w in weeks:
            total = 0.0
            for lab in labels:
                now, before = cum.get((n, lab, y, w)), 0.0 if w == 1 else cum.get((n, lab, y, w - 1))
                if now is None or before is None or now < before:
                    total = None
                    break
                total += now - before
            val[(n, y, w)] = total
    for target, parts in join.items():
        for y, w in weeks:
            got = [val.pop((p, y, w), None) for p in parts]
            val[(target, y, w)] = None if any(g is None for g in got) else sum(got)
    return pd.DataFrame([("USA", n, mmwr_monday(y, w), v) for (n, y, w), v in val.items() if v is not None], columns=COLS)


def rki_weekly(content: bytes) -> pd.DataFrame:
    """Laboratory-confirmed influenza cases by German federal state and reporting week.

    The file has no rows for zero: a state without a row in a week that has the national row had no case notified."""
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter="\t"))
    need = {"Meldewoche", "Region", "Region_Id", "Altersgruppe", "Fallzahl"}
    if not rows or not need <= set(rows[0]):
        raise SchemaChange("RKI influenza cases: columns missing", expected=sorted(need), found=sorted(rows[0]) if rows else [])
    got, weeks, names = {}, set(), set()
    for r in rows:
        if r["Altersgruppe"] != "00+" or r["Region_Id"] in ("NA", ""):
            continue
        m = re.fullmatch(r"(\d{4})-W(\d{2})", r["Meldewoche"].strip())
        if not m:
            raise SchemaChange(f"RKI influenza cases: unreadable week {r['Meldewoche']!r}")
        p = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1).isoformat()
        if r["Region_Id"] == "00":
            weeks.add(p)
        else:
            names.add(r["Region"].strip())
            got[(r["Region"].strip(), p)] = float(r["Fallzahl"])
    return pd.DataFrame([("DEU", n, p, got.get((n, p), 0.0)) for n in sorted(names) for p in sorted(weeks)], columns=COLS)


def ukhsa_weekly(content: bytes) -> tuple[pd.DataFrame, str | None]:
    """Measles cases by English region and week of symptom onset, and the first week the source marks as still incomplete."""
    regions = json.loads(content).get("regions") or {}
    out, late = [], []
    for name, rows in sorted(regions.items()):
        for r in rows:
            if r.get("age") != "all" or r.get("sex") != "all" or r.get("stratum", "default") != "default" or r.get("metric_value") is None:
                continue
            d = dt.date.fromisoformat(str(r["date"])[:10])
            p = (d - dt.timedelta(days=d.weekday())).isoformat()
            out.append(("GBR", name, p, float(r["metric_value"])))
            if r.get("in_reporting_delay_period"):
                late.append(p)
    return pd.DataFrame(out, columns=COLS), min(late, default=None)


# ----------------------------------------------------------------------------- tables

def weekly_table(df: pd.DataFrame, match, incomplete_from: str | None, population: dict[str, int] | None) -> dict | None:
    """{periods, units, incomplete_from} for one country. ``match`` turns a source name into (region id, region name) or None.

    Two source names for one region are left out for the weeks in which both report, as on the yearly maps."""
    if df.empty:
        return None
    end = df["period"].max()
    periods = [add_weeks(end, -i) for i in range(WEEKS_KEPT)][::-1]
    periods = [p for p in periods if p >= df["period"].min()]
    ix = {p: i for i, p in enumerate(periods)}
    units: dict[str, dict] = {}
    unmatched, clash = [], set()
    for name, g in df.groupby("name", sort=True):
        hit = match(name)
        if not hit:
            unmatched.append(str(name))
            continue
        u = units.setdefault(hit[0], {"id": hit[0], "name": hit[1], "values": [None] * len(periods)})
        for p, v in zip(g["period"], g["value"]):
            i = ix.get(p)
            if i is None:
                continue
            if u["values"][i] is not None:
                clash.add((hit[0], i))
            u["values"][i] = float(v)
    for rid, i in clash:
        units[rid]["values"][i] = None
    if not units:
        return None
    out = {"periods": periods, "units": sorted(units.values(), key=lambda u: u["name"]), "incomplete_from": incomplete_from or add_weeks(end, 1), "unmatched_names": unmatched}
    if population:
        for u in out["units"]:
            u["population"] = population.get(u["name"])
    return out


def window_sum(values: list, end: int, n: int = WINDOW) -> float | None:
    """The sum of the ``n`` values up to index ``end``, or None when one of them is missing."""
    part = values[end - n + 1:end + 1] if end - n + 1 >= 0 else []
    return float(sum(part)) if len(part) == n and all(v is not None for v in part) else None


def last_complete(table: dict) -> int:
    """Index of the newest week that is not marked as incomplete."""
    return max((i for i, p in enumerate(table["periods"]) if p < table["incomplete_from"]), default=-1)


# ----------------------------------------------------------------------------- geography

def neighbours(features: list[dict]) -> dict[str, list[str]]:
    """Regions that share at least two boundary points, from unsimplified outlines. A single shared corner does not count."""
    seen: dict[tuple, set] = {}
    for f in features:
        g = f["geom"]
        for poly in ([g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]):
            for ring in poly:
                for pt in ring:
                    seen.setdefault((round(pt[0], 5), round(pt[1], 5)), set()).add(f["code"])
    n: dict[tuple, int] = {}
    for ids in seen.values():
        for a in ids:
            for b in ids:
                if a < b:
                    n[(a, b)] = n.get((a, b), 0) + 1
    out: dict[str, set] = {f["code"]: set() for f in features}
    for (a, b), k in n.items():
        if k >= 2:
            out[a].add(b)
            out[b].add(a)
    return {k: sorted(v) for k, v in out.items()}


def spread(table: dict, near: dict[str, list[str]], window: int = WINDOW, quiet: int = QUIET_WEEKS) -> dict:
    """How many regions reported cases over time, and which began to in the newest complete weeks."""
    units, end = table["units"], last_complete(table)
    hist = []
    for i in range(window - 1, end + 1):
        sums = [window_sum(u["values"], i, window) for u in units]
        known = [s for s in sums if s is not None]
        if known:
            hist.append({"to": table["periods"][i], "with_cases": sum(s > 0 for s in known), "with_data": len(known)})
    name = {u["id"]: u["name"] for u in units}
    before = {u["id"] for u in units if (window_sum(u["values"], end - window, window) or 0) > 0}
    fresh = []
    for u in units:
        now, earlier = window_sum(u["values"], end, window), window_sum(u["values"], end - window, quiet)
        if now and earlier == 0:
            fresh.append({"id": u["id"], "name": u["name"], "cases": now, "neighbours_before": sorted(name[k] for k in near.get(u["id"], []) if k in before)})
    return {"method": {**SPREAD_METHOD, "window": window, "quiet": quiet}, "history": hist, "newly_reporting": sorted(fresh, key=lambda x: x["name"])}


def smoothed_rates(cases: np.ndarray, pop: np.ndarray) -> np.ndarray:
    """Rates pulled towards the overall rate in proportion to how little a small population can say (Marshall 1991)."""
    m = cases.sum() / pop.sum()
    raw = cases / pop
    s2 = float((pop * (raw - m) ** 2).sum() / pop.sum())
    a = max(0.0, s2 - m / pop.mean())
    w = a / (a + m / pop) if a > 0 else np.zeros_like(raw)
    return m + w * (raw - m)


def clusters(table: dict, near: dict[str, list[str]]) -> dict:
    """Groups of neighbouring regions whose rates are high together (local Getis-Ord Gi*, conditional permutation).

    For each region the mean smoothed rate of the region and its neighbours is compared with 9,999 random arrangements of the
    other regions' rates. The one-sided p-values are held to a 5% false discovery rate across all regions. A region must also
    itself have a rate above the country's. Regions without neighbours are not tested. ``around`` lists the neighbours the
    comparison used. In simulations on the US map 1 to 3% of maps without a cluster gave one; a planted five-state cluster was
    found in 79% of maps with 500 cases and in 17% with 60. With Germany's 16 states most planted clusters were missed.
    """
    end = last_complete(table)
    out: dict = {"method": CLUSTER_METHOD, "tested": False, "groups": []}
    if end < WINDOW - 1:
        return {**out, "reason": "too-few-weeks"}
    out["from"], out["to"] = table["periods"][end - WINDOW + 1], table["periods"][end]
    if not any(u.get("population") for u in table["units"]):
        return {**out, "reason": "no-population"}
    all_with_pop = [u for u in table["units"] if u.get("population")]
    rows = [(u, window_sum(u["values"], end)) for u in all_with_pop]
    rows = [(u, c) for u, c in rows if c is not None]
    if len(rows) < CLUSTER["min_regions"]:
        return {**out, "reason": "too-few-regions"}
    if len(rows) < CLUSTER["min_share_reporting"] * len(all_with_pop):
        return {**out, "reason": "incomplete-reporting"}
    cases = np.array([c for _, c in rows])
    if cases.sum() < CLUSTER["min_cases"]:
        return {**out, "reason": "too-few-cases", "cases": float(cases.sum())}
    pop = np.array([float(u["population"]) for u, _ in rows])
    ids = [u["id"] for u, _ in rows]
    pos = {k: i for i, k in enumerate(ids)}
    rate, overall = smoothed_rates(cases, pop), cases.sum() / pop.sum()
    if float(rate.std()) < 1e-15:
        return {**out, "tested": True, "n_tested": 0, "cases": float(cases.sum()), "rate": round(float(overall) * 1e5, 4)}
    rng = np.random.default_rng(CLUSTER["seed"])
    p_of = {}
    links = {i: [pos[k] for k in near.get(ids[i], []) if k in pos] for i in range(len(ids))}
    n_perm = CLUSTER["permutations"]
    for i, js in links.items():
        if not js:
            continue
        others = np.delete(rate, i)
        pick = np.argsort(rng.random((n_perm, len(others))), axis=1)[:, :len(js)]
        p_of[i] = (1 + int((others[pick].sum(axis=1) >= rate[js].sum() - 1e-15).sum())) / (n_perm + 1)
    order = sorted(p_of, key=p_of.get)
    cut = max((r for r, i in enumerate(order, 1) if p_of[i] <= CLUSTER["fdr"] * r / len(order)), default=0)
    hot = {i for i in order[:cut] if cases[i] / pop[i] > overall}
    groups, left = [], set(hot)
    while left:
        todo, group = [left.pop()], set()
        while todo:
            i = todo.pop()
            group.add(i)
            for j in links[i]:
                if j in left:
                    left.discard(j)
                    todo.append(j)
        g = sorted(group)
        groups.append({"regions": [{"id": ids[i], "name": rows[i][0]["name"], "cases": float(cases[i]), "rate": round(float(cases[i] / pop[i]) * 1e5, 4), "p": round(p_of[i], 4)} for i in g],
                       "around": sorted({rows[j][0]["name"] for i in g for j in links[i]} - {rows[i][0]["name"] for i in g}),
                       "cases": float(cases[g].sum()), "rate": round(float(cases[g].sum() / pop[g].sum()) * 1e5, 4)})
    return {**out, "tested": True, "n_tested": len(p_of), "cases": float(cases.sum()), "rate": round(float(overall) * 1e5, 4), "groups": sorted(groups, key=lambda g: -g["cases"])}


def country_table(df: pd.DataFrame, places: dict, ptype: str, incomplete_from: str, keep: int) -> dict:
    """The same table with countries as units. ``df`` holds one series: iso3, period, value."""
    from .timeseries import period_add
    end = df["period"].max()
    periods = [p for p in (period_add(end, ptype, -i) for i in range(keep - 1, -1, -1))]
    ix = {p: i for i, p in enumerate(periods)}
    units = []
    for iso3, g in df[df["iso3"].isin(places)].groupby("iso3"):
        vals: list = [None] * len(periods)
        for p, v in zip(g["period"], g["value"]):
            if p in ix:
                vals[ix[p]] = float(v)
        units.append({"id": iso3, "name": iso3, "values": vals})
    return {"periods": periods, "units": units, "incomplete_from": incomplete_from}


def analyse(table: dict, near: dict[str, list[str]]) -> dict:
    return {**table, "spread": spread(table, near), "clusters": clusters(table, near)}
