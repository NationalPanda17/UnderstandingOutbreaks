"""Per-source time-series connectors.

Each connector has a pure ``parse_*`` function (raw bytes -> tidy rows) so it can be tested against recorded
responses, and shares ``fetch_dataset`` for network access. A connector fails hard (SchemaChange) when the
columns it relies on are missing: schema changes are never papered over.

Tidy row columns:
  disease, iso3, period (ISO date of period start), period_type (W/M/Y), metric, value,
  case_definition, case_definition_detail, surveillance_system, dataset_id, fetch_id, raw_record_ref, origin_type
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
import zipfile
from typing import Callable

import pandas as pd

from .core import Fetch, PipelineError, SchemaChange, archive_raw, http_get

TIDY_COLUMNS = ["disease", "iso3", "period", "period_type", "metric", "value", "case_definition",
                "case_definition_detail", "surveillance_system", "dataset_id", "fetch_id", "raw_record_ref", "origin_type"]


def require_columns(found: list[str], expected: list[str], what: str) -> None:
    missing = [c for c in expected if c not in found]
    if missing:
        raise SchemaChange(f"{what}: expected columns missing: {missing}", expected=expected, found=list(found))


def week_start(d: dt.date) -> dt.date:
    """Monday of the ISO week containing d."""
    return d - dt.timedelta(days=d.weekday())


def _rows(ds: dict, fetch_id: str, rows: list[tuple]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["iso3", "period", "period_type", "metric", "value", "case_definition",
                                     "case_definition_detail", "surveillance_system", "raw_record_ref"])
    df["disease"] = ds["disease"]
    df["dataset_id"] = ds["id"]
    df["fetch_id"] = fetch_id
    df["origin_type"] = "site-derived" if ds.get("derived") else "source-reported"
    return df[TIDY_COLUMNS]


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace(" ", "").replace(" ", "")
    if s in ("", "NA", "NaN", "nan", "None", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


# ----------------------------------------------------------------------------- WHO FluNet

# FluNet has no row for the United Kingdom: its four nations report under WHO's own codes.
FLUNET_NATIONS = {"GBR": ("X09", "X10", "X11", "X12")}   # England, Wales, Northern Ireland, Scotland
FLUNET_SYSTEMS = {"SENTINEL": "sentinel", "NONSENTINEL": "non_sentinel", "NOTDEFINED": "not_defined"}


def parse_flunet(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    doc = json.loads(content)
    if "value" not in doc:
        raise SchemaChange("FluNet: OData 'value' array missing", expected=["value"], found=list(doc))
    rows = []
    cols = ["COUNTRY_CODE", "ISO_WEEKSTARTDATE", "ORIGIN_SOURCE", "SPEC_PROCESSED_NB", "INF_ALL"]
    if doc["value"]:
        require_columns(list(doc["value"][0]), cols, "FluNet")
    for r in doc["value"]:
        iso3 = r["COUNTRY_CODE"]
        sysraw = r["ORIGIN_SOURCE"] or "NOTDEFINED"
        system = FLUNET_SYSTEMS.get(sysraw, "not_defined")
        period = str(r["ISO_WEEKSTARTDATE"])[:10]
        refstr = f"COUNTRY_CODE={iso3};ISO_WEEKSTARTDATE={period};ORIGIN_SOURCE={sysraw}"
        spec, det, neg = _num(r.get("SPEC_PROCESSED_NB")), _num(r.get("INF_ALL")), _num(r.get("INF_NEGATIVE"))
        # FluNet leaves INF_ALL blank, never 0, when a laboratory tested samples and found no influenza: the file
        # holds no zero at all, and wherever INF_NEGATIVE is filled in on such a row it equals the number of samples
        # processed. So a blank count of detections beside a positive number of samples is read as zero. It stays
        # missing when no samples were processed, or when the negative count says some samples were not negative.
        # It stays missing, too, when the row gives detections by type although the total is blank.
        by_type = any((_num(r.get(c)) or 0) > 0 for c in ("INF_A", "INF_B"))
        if det is None and spec is not None and spec > 0 and (neg is None or neg >= spec) and not by_type:
            det = 0.0
        if det is not None:
            rows.append((iso3, period, "W", "detections", det, "confirmed", "laboratory-confirmed influenza detections", system, refstr))
        if spec is not None:
            rows.append((iso3, period, "W", "specimens_processed", spec, "not_applicable", "specimens processed", system, refstr))
    # The API occasionally returns byte-identical duplicate rows. Identical rows are collapsed; rows that
    # disagree are left in place so that validation fails and a person looks at them.
    return _rows(ds, fetch_id, list(dict.fromkeys(rows)))


def sum_nations(df: pd.DataFrame, nations: dict[str, tuple[str, ...]]) -> pd.DataFrame:
    """Countries whose parts report separately (method ``sum_nations`` v1).

    For each surveillance system and week the parts are added up only when every part reported that figure; otherwise
    the week stays missing. The result is site-derived and its record reference lists every part. Nothing is added when
    the source has rows for the country itself, so nothing is counted twice.

    The total over all systems (``all_reported``) is not built from those sums, because the parts do not use the same
    systems every week. It is everything the parts reported, for weeks in which every part reported something.
    """
    out = []
    for iso3, parts in nations.items():
        if (df["iso3"] == iso3).any():
            continue
        src = df[df["iso3"].isin(parts)]
        keys = [c for c in TIDY_COLUMNS if c not in ("iso3", "value", "raw_record_ref", "fetch_id", "origin_type")]
        g = src.groupby(keys, as_index=False, dropna=False).agg(
            value=("value", "sum"), n=("iso3", "nunique"), rows=("iso3", "size"), fetch_id=("fetch_id", "first"),
            raw_record_ref=("raw_record_ref", lambda s: " + ".join(sorted(s))))
        g = g[(g["n"] == len(parts)) & (g["rows"] == len(parts))].assign(iso3=iso3, origin_type="site-derived")
        out.append(g[TIDY_COLUMNS])
        keys = [k for k in keys if k != "surveillance_system"]
        g = src.groupby(keys, as_index=False, dropna=False).agg(
            value=("value", "sum"), n=("iso3", "nunique"), fetch_id=("fetch_id", "first"),
            raw_record_ref=("raw_record_ref", lambda s: " + ".join(sorted(s))))
        g = g[g["n"] == len(parts)].assign(iso3=iso3, origin_type="site-derived", surveillance_system="all_reported")
        out.append(g[TIDY_COLUMNS])
    return pd.concat([df, *out], ignore_index=True) if out else df


# ----------------------------------------------------------------------------- WHO COVID-19

def parse_who_covid(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    text = content.decode("utf-8-sig")
    rd = csv.DictReader(io.StringIO(text))
    require_columns(rd.fieldnames or [], ["Date_reported", "Country_code", "New_cases", "New_deaths"], "WHO COVID-19")
    rows = []
    for r in rd:
        iso2 = (r["Country_code"] or "").strip()
        iso3 = ref["iso2_to_iso3"].get(iso2)
        if not iso3:
            continue  # "OT" (other) and blank codes are not countries
        end = dt.date.fromisoformat(r["Date_reported"][:10])
        period = (end - dt.timedelta(days=6)).isoformat()
        refstr = f"Country_code={iso2};Date_reported={end.isoformat()}"
        for metric, col in (("cases", "New_cases"), ("deaths", "New_deaths")):
            v = _num(r[col])
            if v is not None:
                rows.append((iso3, period, "W", metric, v, "confirmed", "confirmed COVID-19 as reported to WHO",
                             "national_notification", refstr))
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- daily -> ISO week helper

def daily_to_weekly(daily: pd.DataFrame, last_date: dt.date) -> pd.DataFrame:
    """Sum daily values into ISO weeks (Monday start). The final week is dropped unless it is complete.

    Method ``sum_daily_to_iso_week`` v1. ``daily`` has columns iso3, date (datetime.date), metric, value, cdef.
    """
    if daily.empty:
        return daily.assign(period=[])
    d = daily.copy()
    d["period"] = d["date"].map(lambda x: week_start(x).isoformat())
    last_complete = week_start(last_date) if last_date.weekday() == 6 else week_start(last_date) - dt.timedelta(days=7)
    d = d[d["period"] <= last_complete.isoformat()]
    return d.groupby(["iso3", "period", "metric", "cdef"], as_index=False)["value"].sum()


def daily_to_monthly(daily: pd.DataFrame) -> pd.DataFrame:
    """Sum daily values into calendar months (method ``sum_daily_to_month`` v1). The newest month is kept: it is
    marked incomplete like any other recent period while few countries have reported."""
    d = daily.assign(period=daily["date"].map(lambda x: x.replace(day=1).isoformat()))
    return d.groupby(["iso3", "period", "metric", "cdef"], as_index=False)["value"].sum()


# ----------------------------------------------------------------------------- WHO mpox

def parse_who_mpox(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    doc = json.loads(content)
    vals = doc.get("value")
    if vals is None:
        raise SchemaChange("WHO mpox: OData 'value' array missing", expected=["value"], found=list(doc))
    if vals:
        require_columns(list(vals[0]), ["ISO3", "DATE", "NEW_CONF_CASES", "NEW_PROB_CASES", "NEW_CONF_DEATHS"], "WHO mpox")
    recs = []
    for r in vals:
        if not r.get("DATE"):
            continue  # the source keeps one undated row per country for cases with no known date: not attributable to a week
        d = dt.date.fromisoformat(str(r["DATE"])[:10])
        for metric, col, cdef in (("cases", "NEW_CONF_CASES", "confirmed"), ("cases", "NEW_PROB_CASES", "probable"),
                                  ("deaths", "NEW_CONF_DEATHS", "confirmed")):
            v = _num(r.get(col))
            if v is not None:
                recs.append((r["ISO3"], d, metric, v, cdef))
    daily = pd.DataFrame(recs, columns=["iso3", "date", "metric", "value", "cdef"])
    if daily.empty:
        return _rows(ds, fetch_id, [])
    wk = daily_to_weekly(daily, daily["date"].max())
    rows = [(r.iso3, r.period, "W", r.metric, float(r.value), r.cdef,
             "laboratory-confirmed" if r.cdef == "confirmed" else "probable", "national_notification",
             f"ISO3={r.iso3};DATE in [{r.period}, {r.period}+6d]") for r in wk.itertuples()]
    # About half of the countries report once a month, all dated in the same week. Added up by week, that week looks
    # like a jump in cases; added up by month, both kinds of reporting are comparable. The site leads with months.
    rows += [(r.iso3, r.period, "M", r.metric, float(r.value), r.cdef,
              "laboratory-confirmed" if r.cdef == "confirmed" else "probable", "national_notification",
              f"ISO3={r.iso3};DATE in [{r.period}, end of month]") for r in daily_to_monthly(daily).itertuples()]
    return _rows(ds, fetch_id, rows)


def parse_owid_mpox(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content), usecols=lambda c: c in ("date", "iso_code", "new_cases", "new_deaths"))
    require_columns(list(df.columns), ["date", "iso_code", "new_cases"], "OWID mpox")
    df = df[df["iso_code"].astype(str).str.fullmatch(r"[A-Z]{3}")]
    df["date"] = pd.to_datetime(df["date"]).dt.date
    recs = []
    for metric, col in (("cases", "new_cases"), ("deaths", "new_deaths")):
        if col in df:
            sub = df[["iso_code", "date", col]].dropna()
            recs.append(pd.DataFrame({"iso3": sub["iso_code"], "date": sub["date"], "metric": metric,
                                      "value": sub[col].astype(float), "cdef": "confirmed"}))
    daily = pd.concat(recs, ignore_index=True)
    wk = daily_to_weekly(daily, daily["date"].max())
    rows = [(r.iso3, r.period, "W", r.metric, float(r.value), r.cdef, "confirmed, as processed by Our World in Data",
             "national_notification", f"iso_code={r.iso3};date in [{r.period}, {r.period}+6d]") for r in wk.itertuples()]
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- WHO measles (provisional, monthly)

MEASLES_COLS = {
    "Measles suspect": ("suspected", "suspected measles (fever and rash)"),
    "Measles lab-confirmed": ("confirmed", "laboratory-confirmed"),
    "Measles total": ("notified", "WHO measles total: laboratory-confirmed + epidemiologically linked + clinically compatible"),
}


def parse_who_measles(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    if "WEB" not in wb.sheetnames:
        raise SchemaChange("WHO measles: sheet 'WEB' missing", expected=["WEB"], found=wb.sheetnames)
    it = wb["WEB"].iter_rows(values_only=True)
    header = [" ".join(str(h).split()) if h is not None else "" for h in next(it)]
    require_columns(header, ["ISO3", "Year", "Month", *MEASLES_COLS], "WHO measles")
    ix = {h: i for i, h in enumerate(header)}
    rows = []
    for r in it:
        iso3 = r[ix["ISO3"]]
        if not iso3 or r[ix["Year"]] is None or r[ix["Month"]] is None:
            continue
        y, m = int(r[ix["Year"]]), int(r[ix["Month"]])
        period = f"{y:04d}-{m:02d}-01"
        refstr = f"sheet=WEB;ISO3={iso3};Year={y};Month={m:02d}"
        for col, (cdef, detail) in MEASLES_COLS.items():
            v = _num(r[ix[col]])
            if v is not None:
                rows.append((iso3, period, "M", "cases", v, cdef, detail, "case_based_surveillance", refstr))
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- WHO WIISE annual incidence

def parse_who_wiise(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    doc = json.loads(content)
    vals = doc.get("value")
    if vals is None:
        raise SchemaChange("WHO WIISE: OData 'value' array missing", expected=["value"], found=list(doc))
    if vals:
        require_columns(list(vals[0]), ["CODE", "YEAR", "DISEASE", "CASES"], "WHO WIISE")
    rows = []
    for r in vals:
        v = _num(r["CASES"])
        if v is None or r["DISEASE"] != ds["wiise_disease"]:
            continue
        y = int(r["YEAR"])
        rows.append((r["CODE"], f"{y}-01-01", "Y", "cases", v, "notified", "annual officially reported cases",
                     "national_notification", f"CODE={r['CODE']};YEAR={y};DISEASE={r['DISEASE']}"))
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- WHO GHO

def parse_who_gho(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    doc = json.loads(content)
    vals = doc.get("value")
    if vals is None:
        raise SchemaChange("WHO GHO: OData 'value' array missing", expected=["value"], found=list(doc))
    if vals:
        require_columns(list(vals[0]), ["IndicatorCode", "SpatialDimType", "SpatialDim", "TimeDim", "NumericValue"], "WHO GHO")
    rows = []
    for r in vals:
        v = _num(r["NumericValue"])
        if v is None:
            v = _num(r.get("Value"))  # older rows carry the number only in the display field
        if v is None or r["SpatialDimType"] != "COUNTRY":
            continue
        y = int(r["TimeDim"])
        rows.append((r["SpatialDim"], f"{y}-01-01", "Y", "cases", v, "notified", "annual reported cases",
                     "national_notification", f"IndicatorCode={r['IndicatorCode']};SpatialDim={r['SpatialDim']};TimeDim={y}"))
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- OWID grapher (annual)

def parse_owid_grapher(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    rd = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    col = ds["value_column"]
    require_columns(rd.fieldnames or [], ["code", "year", col], f"OWID grapher ({ds['id']})")
    rows = []
    for r in rd:
        code = (r["code"] or "").strip()
        v = _num(r[col])
        if len(code) != 3 or not code.isalpha() or v is None:
            continue  # aggregates such as OWID_WRL are not countries
        y = int(r["year"])
        rows.append((code, f"{y}-01-01", "Y", "cases", v, "notified", ds.get("detail", "annual reported cases, as processed by Our World in Data"),
                     "national_notification", f"code={code};year={y}"))
    return _rows(ds, fetch_id, rows)


# ----------------------------------------------------------------------------- OpenDengue

def opendengue_definition(raw: str) -> tuple[str, str]:
    """Map OpenDengue's standardised definition to the site vocabulary without merging categories."""
    s = (raw or "").strip().lower()
    if s == "confirmed":
        return "confirmed", raw
    if s == "probable":
        return "probable", raw
    if s == "suspected":
        return "suspected", raw
    if s in ("", "na", "nan"):
        return "unknown", "not stated"
    return "notified", raw  # combinations such as "Suspected and confirmed" or "Total"


def parse_opendengue(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise SchemaChange("OpenDengue: no CSV in archive", expected=["*.csv"], found=z.namelist())
        df = pd.read_csv(z.open(names[0]), dtype=str, keep_default_na=False)
    require_columns(list(df.columns), ["ISO_A0", "calendar_start_date", "calendar_end_date", "dengue_total",
                                       "case_definition_standardised", "S_res", "T_res", "UUID"], "OpenDengue")
    df = df[df["S_res"] == "Admin0"]
    ptype = {"Week": "W", "Month": "M", "Year": "Y"}
    rows = []
    for r in df.itertuples(index=False):
        v = _num(r.dengue_total)
        pt = ptype.get(r.T_res)
        if v is None or pt is None or len(r.ISO_A0) != 3:
            continue
        cdef, detail = opendengue_definition(r.case_definition_standardised)
        start = dt.date.fromisoformat(r.calendar_start_date)
        if pt == "W":
            # Epidemiological weeks in the source may start on Sunday; align to the Monday on or after the start.
            start = start + dt.timedelta(days=1) if start.weekday() == 6 else week_start(start)
        elif pt == "M":
            start = start.replace(day=1)
        else:
            start = start.replace(month=1, day=1)
        rows.append((r.ISO_A0, start.isoformat(), pt, "cases", v, cdef, f"OpenDengue: {detail}", "compiled_public_reports",
                     f"UUID={r.UUID};ISO_A0={r.ISO_A0};calendar_start_date={r.calendar_start_date}"))
    out = _rows(ds, fetch_id, rows)
    # A source may list the same country, period and definition from two compilations: the first is kept, and
    # different values are counted so that a person is told (see ``parse_dataset``).
    same = ["iso3", "period", "period_type", "metric", "case_definition", "case_definition_detail"]
    clash = out.groupby(same)["value"].nunique()
    out.attrs["conflicts"] = int((clash > 1).sum())
    kept = out.drop_duplicates(subset=same)
    kept.attrs["conflicts"] = out.attrs["conflicts"]
    return kept


def parse_who_cholera_awd(ds: dict, content: bytes, fetch_id: str, ref: dict) -> pd.DataFrame:
    """Weekly cholera and AWD cases and deaths from the table behind WHO's dashboard.

    ``date_wk`` is the first day of the week. Nearly all are Mondays; a Sunday is the day before the week it belongs to
    and any other day lies inside its week. Blank figures are left out.
    """
    doc = json.loads(content)
    rows = [f.get("attributes") or {} for f in doc.get("features") or []] if isinstance(doc, dict) else []
    if not rows:
        raise SchemaChange("WHO cholera and AWD: no rows", expected=["features"], found=sorted(doc) if isinstance(doc, dict) else [])
    require_columns(sorted(set().union(*rows)), ["iso_3_code", "date_wk", "cases", "deaths"], "WHO cholera and AWD")
    out = []
    for r in rows:
        if not r.get("iso_3_code") or r.get("date_wk") is None:
            continue
        day = dt.datetime.fromtimestamp(r["date_wk"] / 1000, dt.timezone.utc).date()
        start = day + dt.timedelta(days=1) if day.weekday() == 6 else week_start(day)
        for metric in ("cases", "deaths"):
            v = _num(r[metric]) if metric in r else None
            if v is not None:
                out.append((r["iso_3_code"], start.isoformat(), "W", metric, v, "notified", "suspected and confirmed cholera, or acute watery diarrhoea where a country reports that",
                            "national_notification", f"iso_3_code={r['iso_3_code']};date_wk={day.isoformat()}"))
    df = _rows(ds, fetch_id, out)
    # One date listed twice is a conflict: the first is kept and a person is told. Two different dates inside one week are two
    # reports; the source's running total (cum_case) contains both, so they are added.
    same_date = ["iso3", "raw_record_ref", "metric"]
    conflicts = int((df.groupby(same_date)["value"].nunique() > 1).sum())
    df = df.drop_duplicates(subset=same_date)
    keys = [c for c in df.columns if c not in ("value", "raw_record_ref")]
    df = df.groupby(keys, as_index=False, sort=False).agg(value=("value", "sum"), raw_record_ref=("raw_record_ref", " + ".join))[TIDY_COLUMNS]
    df.attrs["conflicts"] = conflicts
    return df


PARSERS: dict[str, Callable] = {
    "flunet": parse_flunet, "who_covid": parse_who_covid, "who_mpox": parse_who_mpox, "owid_mpox": parse_owid_mpox,
    "who_measles": parse_who_measles, "who_wiise": parse_who_wiise, "who_gho": parse_who_gho,
    "owid_grapher": parse_owid_grapher, "opendengue": parse_opendengue,
    "who_cholera_awd": parse_who_cholera_awd,
}


# ----------------------------------------------------------------------------- fetching

def fetch_arcgis_table(url: str, page_size: int, get: Callable = http_get) -> bytes:
    """A whole ArcGIS table as one JSON document, ordered by place and date so that an unchanged table gives an unchanged file.

    The service numbers its rows anew at each upload, so the row number is left out. The number of rows received must equal the
    number the service says it has: a table replaced while it is being read must not be published in part."""
    def ask(q: str) -> dict:
        doc = json.loads(get(f"{url}?where=1%3D1&f=json&{q}")[0])
        if "error" in doc:
            raise SchemaChange(f"ArcGIS service answered with an error: {str(doc['error'])[:200]}")
        return doc
    total, rows = ask("returnCountOnly=true").get("count"), []
    while True:
        got = ask(f"outFields=*&orderByFields=ObjectId&resultRecordCount={page_size}&resultOffset={len(rows)}").get("features") or []
        rows += [{k: v for k, v in f["attributes"].items() if k != "ObjectId"} for f in got]
        if not got or len(rows) > 200_000 or (total is not None and len(rows) >= total):
            break
    if total is None or len(rows) != total:
        raise SchemaChange(f"ArcGIS table: {len(rows)} rows received, {total} expected")
    rows.sort(key=lambda r: (str(r.get("iso_3_code")), r.get("date_wk") or 0, json.dumps(r, sort_keys=True)))
    return json.dumps({"features": [{"attributes": r} for r in rows]}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def fetch_dataset(ds: dict, registry: dict) -> list[Fetch]:
    """Fetch every page of a dataset and archive each raw response. OData responses are followed by nextLink."""
    if ds.get("page_size"):
        return [archive_raw(ds, registry, ds["url"], fetch_arcgis_table(ds["url"], ds["page_size"]), {}, link_kind=ds.get("link_kind", "deep"))]
    url = ds["url"].format(**{k: v for k, v in ds.items() if isinstance(v, (str, int))})
    fetches: list[Fetch] = []
    page = 0
    while url:
        content, headers = http_get(url)
        fetches.append(archive_raw(ds, registry, url, content, headers, part=f"p{page}" if page else "",
                                   link_kind=ds.get("link_kind", "deep")))
        nxt = None
        if ds["raw_ext"] == "json" and content[:1] == b"{":
            try:
                nxt = json.loads(content).get("@odata.nextLink")
            except json.JSONDecodeError as e:
                raise SchemaChange(f"{ds['id']}: response is not JSON: {e}")
        url, page = nxt, page + 1
        if page > 400:
            raise PipelineError(f"{ds['id']}: too many pages")
    return fetches


def parse_dataset(ds: dict, fetches: list[Fetch], ref: dict) -> pd.DataFrame:
    parser = PARSERS[ds["connector"]]
    parts = [parser(ds, f.content if f.content is not None else open(f.raw_path, "rb").read(), f.fetch_id, ref) for f in fetches]
    conflicts = sum(p.attrs.pop("conflicts", 0) for p in parts)
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=TIDY_COLUMNS)
    nations = FLUNET_NATIONS if ds["connector"] == "flunet" else {}
    df = sum_nations(df, nations)
    late = []
    for iso3, codes in nations.items():
        part = df[df["iso3"].isin(codes) & (df["metric"] == "detections")]
        whole = df[(df["iso3"] == iso3) & (df["metric"] == "detections") & (df["surveillance_system"] == "all_reported")]
        if part.empty:
            continue
        weeks, have = part["period"].nunique(), whole["period"].nunique()
        newest = {c: g["period"].max() for c, g in part.groupby("iso3")}
        print(f"[uo]   {ds['id']}: {iso3} from {len(codes)} parts, {have} of {weeks} weeks complete; newest report of each part {newest}; "
              f"sum of the parts in those weeks {part[part['period'].isin(set(whole['period']))]['value'].sum():g}, total shown {whole['value'].sum():g}", file=sys.stderr, flush=True)
        # one part that stops reporting must not make the country vanish without a word
        end = whole["period"].max() if have else "0000-00-00"
        after = sorted(p for p in part["period"].unique() if p > end)
        if len(after) > 4:
            silent = [c for c in codes if newest.get(c, "") <= end]
            late.append(f"{iso3} has no total for the newest {len(after)} weeks because not all its parts reported ({', '.join(silent) or 'different parts'})")
    known = df["iso3"].isin(ref["iso3_set"])
    # Rows under a code that is not a country are left out, but never without a word: that is how the influenza
    # figures of the United Kingdom were missing for months.
    parts_used = {c for v in nations.values() for c in v} | set(ds.get("left_out_codes", []))
    left_out = df.loc[~known & ~df["iso3"].isin(parts_used) & ~df["iso3"].astype(str).str.startswith("OWID_"), "iso3"].value_counts()
    df = df[known].reset_index(drop=True)
    df.attrs["left_out"] = {str(k): int(v) for k, v in left_out.items()}
    df.attrs["conflicts"] = conflicts
    df.attrs["late_parts"] = late
    return df
