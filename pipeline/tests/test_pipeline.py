"""Pipeline unit tests. All inputs here are TEST DATA (fixtures built in the test), never published."""
import datetime as dt
import io
import json
import shutil
import zipfile

import numpy as np
import pandas as pd
import pytest

from uo import checks, connectors as C, core, events as E, publish, signals as S, timeseries as T
from uo.core import PipelineError, SchemaChange

REF = {"iso2_to_iso3": {"KE": "KEN", "BI": "BDI", "FR": "FRA"}, "iso3_set": {"KEN", "BDI", "FRA", "COD", "BTN", "AFG"}}
DS = lambda **k: {"id": "test_ds", "source_id": "test_data", "disease": "testdisease", **k}  # noqa: E731


# ----------------------------------------------------------------------------- registry

def test_registry_loads_and_every_dataset_references_it():
    reg = core.load_registry()
    assert "who_flunet" in reg and reg["test_data"]["kind"] == "test"
    for ds in core.load_datasets():
        assert ds["source_id"] in reg and ds["deep_link"].startswith("https://")
    cfg = core.load_yaml(core.CONFIG / "datasets.yaml")
    for group in ("reference", "events"):
        for ds in cfg[group]:
            assert ds["source_id"] in reg


@pytest.mark.parametrize("bad", [{"id": "Bad Id"}, {"license": ""}, {"cadence": "hourly"}, {"landing_url": "ftp://x"}])
def test_registry_rejects_malformed_entries(tmp_path, bad):
    ok = {"id": "x", "name": "X", "short_name": "X", "publisher": "P", "landing_url": "https://x.example", "license": "L", "license_url": "https://x.example/l",
          "citation": "c", "cadence": "weekly", "redistribute_raw": False, "kind": "timeseries"}
    p = tmp_path / "s.yaml"
    p.write_text(json.dumps({"sources": [{**ok, **bad}]}))
    with pytest.raises(PipelineError):
        core.load_registry(p)


def test_duplicate_source_ids_are_rejected(tmp_path):
    ok = {"id": "x", "name": "X", "short_name": "X", "publisher": "P", "landing_url": "https://x.example", "license": "L", "license_url": "https://x.example/l",
          "citation": "c", "cadence": "weekly", "redistribute_raw": False, "kind": "timeseries"}
    p = tmp_path / "s.yaml"
    p.write_text(json.dumps({"sources": [ok, ok]}))
    with pytest.raises(PipelineError):
        core.load_registry(p)


# ----------------------------------------------------------------------------- connectors (recorded-shape responses)

def test_flunet_parses_collapses_identical_duplicates_and_keeps_systems_apart():
    row = {"COUNTRY_CODE": "BTN", "ISO_WEEKSTARTDATE": "2025-03-24", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": 117, "INF_A": 4, "INF_B": 23, "INF_ALL": 27}
    doc = {"value": [row, dict(row), {**row, "ORIGIN_SOURCE": "NONSENTINEL", "INF_ALL": 3, "SPEC_PROCESSED_NB": None}]}
    df = C.parse_flunet(DS(), json.dumps(doc).encode(), "f1", REF)
    assert len(df) == 3 and set(df["surveillance_system"]) == {"sentinel", "non_sentinel"}
    assert df[df.metric == "detections"]["case_definition"].eq("confirmed").all()
    assert (df["origin_type"] == "source-reported").all() and df["raw_record_ref"].str.contains("ORIGIN_SOURCE=").all()


def test_flunet_schema_change_is_a_hard_failure_with_a_diff():
    with pytest.raises(SchemaChange) as e:
        C.parse_flunet(DS(), json.dumps({"value": [{"COUNTRY": "BTN"}]}).encode(), "f1", REF)
    assert "- INF_ALL" in e.value.diff() and "+ COUNTRY" in e.value.diff()
    with pytest.raises(SchemaChange):
        C.parse_flunet(DS(), b'{"items": []}', "f1", REF)


def test_who_covid_maps_iso2_shifts_week_and_keeps_negative_corrections():
    csv = "﻿Date_reported,Country_code,Country,WHO_region,New_cases,Cumulative_cases,New_deaths,Cumulative_deaths\n2023-07-16,BI,Burundi,AFRO,-105,54216,,15\n2023-07-16,OT,Other,OTHER,5,5,0,0\n2023-07-16,KE,Kenya,AFRO,10,10,1,1\n"
    df = C.parse_who_covid(DS(), csv.encode(), "f1", REF)
    assert set(df.iso3) == {"BDI", "KEN"} and (df.period == "2023-07-10").all()  # week ending Sunday 16th starts Monday 10th
    assert df[(df.iso3 == "BDI") & (df.metric == "cases")]["value"].iloc[0] == -105
    assert len(df[df.iso3 == "BDI"]) == 1  # blank deaths are missing, not zero


def test_who_mpox_sums_days_into_iso_weeks_and_drops_undated_and_partial_weeks():
    rows = [{"ISO3": "COD", "DATE": f"2026-09-{d:02d}", "NEW_CONF_CASES": 1, "NEW_PROB_CASES": 0, "NEW_CONF_DEATHS": 0} for d in range(14, 24)]
    rows.append({"ISO3": "COD", "DATE": None, "NEW_CONF_CASES": 3989, "NEW_PROB_CASES": 0, "NEW_CONF_DEATHS": 0})
    df = C.parse_who_mpox(DS(derived=True), json.dumps({"value": rows}).encode(), "f1", REF)
    cases = df[(df.metric == "cases") & (df.case_definition == "confirmed") & (df.period_type == "W")]
    assert cases["period"].tolist() == ["2026-09-14"] and cases["value"].tolist() == [7.0]  # week of the 21st is incomplete
    assert (df["origin_type"] == "site-derived").all()


def test_who_measles_reads_the_spreadsheet_and_keeps_definitions_separate():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "WEB"
    ws.append(["Region", "Country", "ISO3", "Year", "Month", "Measles \nsuspect", "Measles \nclinical", "Measles \nepi-linked", "Measles \nlab-confirmed", "Measles \ntotal"])
    ws.append(["AFR", "Kenya", "KEN", "2026", "08", "20", "5", "0", "6", 11])
    buf = io.BytesIO()
    wb.save(buf)
    df = C.parse_who_measles(DS(), buf.getvalue(), "f1", REF)
    assert dict(zip(df.case_definition, df.value)) == {"suspected": 20.0, "confirmed": 6.0, "notified": 11.0}
    assert (df.period == "2026-08-01").all() and (df.period_type == "M").all()
    wb2 = openpyxl.Workbook()
    b2 = io.BytesIO()
    wb2.save(b2)
    with pytest.raises(SchemaChange):
        C.parse_who_measles(DS(), b2.getvalue(), "f1", REF)


def test_wiise_gho_and_owid_parsers():
    w = {"value": [{"CODE": "KEN", "YEAR": 2025, "DISEASE": "POLIO", "CASES": 0}, {"CODE": "KEN", "YEAR": 2024, "DISEASE": "POLIO", "CASES": None}]}
    assert len(C.parse_who_wiise(DS(wiise_disease="POLIO"), json.dumps(w).encode(), "f", REF)) == 1
    g = {"value": [{"IndicatorCode": "CHOLERA_0000000001", "SpatialDimType": "COUNTRY", "SpatialDim": "KEN", "TimeDim": 1984, "NumericValue": None, "Value": "521"}]}
    assert C.parse_who_gho(DS(), json.dumps(g).encode(), "f", REF)["value"].iloc[0] == 521
    o = "entity,code,year,x\nKenya,KEN,2020,7\nWorld,OWID_WRL,2020,99\nAfrica,,2020,5\n"
    df = C.parse_owid_grapher(DS(value_column="x"), o.encode(), "f", REF)
    assert df["iso3"].tolist() == ["KEN"]
    with pytest.raises(SchemaChange):
        C.parse_owid_grapher(DS(value_column="missing"), o.encode(), "f", REF)


def test_opendengue_never_merges_definitions():
    csv = ('"adm_0_name","ISO_A0","calendar_start_date","calendar_end_date","Year","dengue_total","case_definition_standardised","S_res","T_res","UUID"\n'
           '"AFG","AFG","2021-09-12","2021-09-18",2021,18,"Suspected","Admin0","Week","u1"\n'
           '"AFG","AFG","2021-01-01","2021-12-31",2021,300,"Suspected and confirmed","Admin0","Year","u2"\n'
           '"AFG","AFG","2021-01-01","2021-12-31",2021,40,"Confirmed","Admin1","Year","u3"\n')
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x.csv", csv)
    df = C.parse_opendengue(DS(), z.getvalue(), "f", REF)
    assert set(df.case_definition) == {"suspected", "notified"} and len(df) == 2  # Admin1 row excluded
    assert df[df.period_type == "W"]["period"].iloc[0] == "2021-09-13"  # Sunday-start week aligned to Monday
    assert C.opendengue_definition("") == ("unknown", "not stated")


# ----------------------------------------------------------------------------- validation gates

def _frame(values, start="2026-01-05", iso3="KEN"):
    periods = [(dt.date.fromisoformat(start) + dt.timedelta(days=7 * i)).isoformat() for i in range(len(values))]
    return pd.DataFrame({"disease": "d", "iso3": iso3, "period": periods, "period_type": "W", "metric": "cases", "value": [float(v) for v in values],
                         "case_definition": "confirmed", "case_definition_detail": "x", "surveillance_system": "s", "dataset_id": "ds", "fetch_id": "f", "raw_record_ref": "r", "origin_type": "source-reported"})


def test_validation_gates():
    today = dt.date(2026, 6, 1)
    ok = _frame([5, 6, 7])
    assert T.validate_dataset({"expected_min_rows": 1}, ok, None, today) == []
    assert any("negative" in p for p in T.validate_dataset({}, _frame([5, -1]), None, today))
    assert T.validate_dataset({"allow_negative": True}, _frame([5, -1]), None, today) == []
    assert any("future" in p for p in T.validate_dataset({}, _frame([1], start="2027-01-04"), None, today))
    assert any("below expected minimum" in p for p in T.validate_dataset({"expected_min_rows": 10}, ok, None, today))
    assert any("unknown case_definition" in p for p in T.validate_dataset({}, ok.assign(case_definition="likely"), None, today))
    assert any("duplicate" in p for p in T.validate_dataset({}, pd.concat([ok, ok]), None, today))
    prev = pd.concat([_frame([100] * 30, iso3=f"A{i:02d}") for i in range(10)])
    assert any("20% drop" in p for p in T.validate_dataset({}, prev.iloc[:100], prev, today))
    zeros = prev.assign(value=0.0)
    assert any("dropped to zero" in p for p in T.validate_dataset({}, zeros, prev, today))


# ----------------------------------------------------------------------------- revisions

def _cur(d):
    return pd.DataFrame([{"series_id": s, "period": p, "value": v} for (s, p), v in d.items()])


def test_revisions_store_only_changes_and_reconstruct_any_snapshot():
    a = {("s1", "2026-01-05"): 10.0, ("s1", "2026-01-12"): 20.0}
    h, ch = T.record_revisions(None, _cur(a), "S1")
    assert len(h) == 2 and (ch["kind"] == "new").all()
    b = {("s1", "2026-01-05"): 10.0, ("s1", "2026-01-12"): 25.0, ("s1", "2026-01-19"): 5.0}
    h, ch = T.record_revisions(h, _cur(b), "S2")
    assert sorted(ch["kind"]) == ["new", "revised"] and len(h) == 4  # the unchanged value is not stored again
    c = {("s1", "2026-01-12"): 25.0, ("s1", "2026-01-19"): 5.0}  # first week removed by the source
    h, ch = T.record_revisions(h, _cur(c), "S3")
    assert ch["kind"].tolist() == ["removed"]
    as1 = T.as_of(h, "S1").set_index("period")["value"].to_dict()
    assert as1 == {"2026-01-05": 10.0, "2026-01-12": 20.0}
    assert T.as_of(h, "S2").set_index("period")["value"].to_dict() == {"2026-01-05": 10.0, "2026-01-12": 25.0, "2026-01-19": 5.0}
    assert "2026-01-05" not in T.as_of(h, None)["period"].tolist()  # a removal is not resurrected
    d = T.snapshot_diff(h, "S1", "S3").set_index("period")
    assert d.loc["2026-01-12", "change"] == 5 and d.loc["2026-01-19", "kind"] == "new" and d.loc["2026-01-05", "kind"] == "removed"
    h2, ch2 = T.record_revisions(h, _cur(c), "S4")
    assert len(ch2) == 0 and len(h2) == len(h)


def test_quarantined_datasets_are_not_recorded_as_removed():
    h, _ = T.record_revisions(None, _cur({("d.bad.x.KEN", "2026-01-05"): 1.0, ("d.good.x.KEN", "2026-01-05"): 2.0}), "S1")
    h, ch = T.record_revisions(h, _cur({("d.good.x.KEN", "2026-01-05"): 2.0}), "S2", ("d.bad.",))
    assert len(ch) == 0


# ----------------------------------------------------------------------------- reporting lag

# ----------------------------------------------------------------------------- signal flags

def _weeks(n, start="2025-03-03"):
    return [(dt.date.fromisoformat(start) + dt.timedelta(days=7 * i)).isoformat() for i in range(n)]


def test_flag_fires_on_a_clear_rise_and_carries_its_working():
    p = _weeks(30)
    v = [50, 52, 48, 51, 49, 50, 53, 47, 50, 52, 49, 51, 50, 48, 52, 50, 51, 49, 50, 52, 48, 51, 50, 49, 180, 60, 50, 51, 49, 50]
    out = S.compute_flags(p, v, "W", "2099-01-01", False)
    flagged = [f for f in out if f["status"] == "flagged"]
    assert [f["period"] for f in flagged] == [p[24]]
    f = flagged[0]
    assert f["method"] == "rolling_baseline_c2" and f["method_version"] == "1" and f["threshold"] < 180 and f["baseline_points"] == 7
    assert f["baseline_periods"] == [p[15], p[21]]


def test_flags_never_fire_in_incomplete_periods_or_on_low_counts():
    p = _weeks(30)
    v = [50] * 24 + [180] + [50] * 5
    assert not [f for f in S.compute_flags(p, v, "W", p[24], False) if f["status"] == "flagged"]
    low = [1, 0, 2, 1, 0, 1, 2, 0, 1, 1, 0, 2, 1, 0, 1, 1, 2, 0, 1, 1, 0, 1, 2, 1, 9, 1, 0, 1, 1, 0]
    assert S.compute_flags(p, low, "W", "2099-01-01", False) == []


def test_known_false_positive_patterns_are_suppressed():
    # batch reporting: weeks of nothing, then a backlog reported at once
    p = _weeks(30)
    batch = [40, 42, 39, 41, 40, 38, 42, 41, 40, 39, 41, 40, 42, 38, 40, 41, 39, 40, 42, 41, 40, 39, 41, 0, 160, 40, 41, 39, 40, 42]
    st = {f["period"]: f["status"] for f in S.compute_flags(p, batch, "W", "2099-01-01", False)}
    assert st[p[24]] == "suppressed-possible-batch-reporting"
    gap = list(batch)
    gap[23] = float("nan")
    st = {f["period"]: f["status"] for f in S.compute_flags(p, gap, "W", "2099-01-01", False)}
    assert st[p[24]] == "suppressed-possible-batch-reporting"
    # holiday effect: a rebound in the first ISO week of the year
    hp = _weeks(30, start="2025-07-07")
    idx = next(i for i, x in enumerate(hp) if dt.date.fromisoformat(x).isocalendar()[1] == 1)
    hv = [50.0] * 30
    hv[idx] = 190
    st = {f["period"]: f["status"] for f in S.compute_flags(hp, hv, "W", "2099-01-01", False)}
    assert st[hp[idx]] == "suppressed-holiday-period"


def test_seasonal_diseases_need_to_exceed_the_usual_seasonal_range():
    p = _weeks(52 * 4)
    season = lambda i: 20 + 400 * max(0.0, np.cos(2 * np.pi * ((i % 52) - 40) / 52)) ** 4  # noqa: E731
    v = [season(i) for i in range(len(p))]
    out = S.compute_flags(p, v, "W", "2099-01-01", True)
    assert out and all(f["status"] != "flagged" for f in out)  # the yearly rise is within the usual range
    assert any(f["status"] == "suppressed-within-seasonal-range" for f in out)
    assert any(f["status"] == "flagged" for f in S.compute_flags(p, v, "W", "2099-01-01", False))  # the same series, treated as non-seasonal
    short = S.compute_flags(p[:60], v[:60], "W", "2099-01-01", True)
    assert all(f["status"] in ("suppressed-seasonal-baseline-unavailable", "suppressed-holiday-period", "suppressed-possible-batch-reporting") for f in short)


def test_trend_summary_ignores_incomplete_periods():
    p = _weeks(6)
    t = S.trend_summary(p, [100, 110, 120, 130, 40, 10], "W", p[4])
    assert t["latest_complete"] == p[3] and t["change_pct"] == pytest.approx(8.3, abs=0.1)
    assert S.trend_summary(p, [1, 2, 3, 4, 5, 6], "W", p[0]) == {"latest_complete": None}


# ----------------------------------------------------------------------------- derived series and reconciliation

def test_flu_all_systems_is_site_derived_and_lists_inputs():
    doc = {"value": [{"COUNTRY_CODE": "KEN", "ISO_WEEKSTARTDATE": "2026-01-05", "ORIGIN_SOURCE": s, "SPEC_PROCESSED_NB": 10, "INF_ALL": n} for s, n in (("SENTINEL", 4), ("NONSENTINEL", 6))]}
    df = C.parse_flunet({"id": "who_flunet_weekly", "source_id": "who_flunet", "disease": "influenza"}, json.dumps(doc).encode(), "f", REF)
    d = T.derive_flu_all_systems(df)
    det = d[d.metric == "detections"].iloc[0]
    assert det["value"] == 10 and det["origin_type"] == "site-derived" and det["surveillance_system"] == "all_reported"
    assert "SENTINEL" in det["raw_record_ref"] and "NONSENTINEL" in det["raw_record_ref"]
    ids = T.add_series_ids(pd.concat([df, d]))
    assert ids["series_id"].nunique() == 6 and ids["series_id"].str.endswith(".KEN").all()


def test_series_keys_differ_for_different_definitions():
    a = T.series_key("d", "ds", "cases", "notified", "Total", "s", "Y")
    b = T.series_key("d", "ds", "cases", "notified", "Suspected and confirmed", "s", "Y")
    assert a != b


def test_reconcile_flags_disagreement_and_never_merges():
    def rows(ds, vals):
        f = _frame(vals).assign(dataset_id=ds, disease="mpox")
        return f
    df = T.add_series_ids(pd.concat([rows("a", [100, 200, 50]), rows("b", [100, 260, 52])]))
    r = T.reconcile(df).sort_values("period")
    assert r["disagree"].tolist() == [False, True, False]
    assert r.iloc[1]["values"] in ("200,260", "260,200") and r.iloc[1]["sources"] == "a,b"
    other_def = T.add_series_ids(pd.concat([rows("a", [100]), rows("b", [100]).assign(case_definition="suspected")]))
    assert T.reconcile(other_def).empty  # different definitions are never compared


# ----------------------------------------------------------------------------- events: normalization, geocoding, grouping, status

@pytest.fixture(scope="module")
def norm():
    return E.DiseaseNormalizer(core.load_diseases())


@pytest.mark.parametrize("title,expected", [
    ("Ebola disease caused by Bundibugyo virus - Democratic Republic of the Congo", "ebola"), ("Sudan virus disease - Uganda", "ebola"),
    ("Marburg virus disease - Rwanda", "marburg"), ("Nipah virus infection - India", "nipah"),
    ("Middle East respiratory syndrome coronavirus (MERS-CoV) - Saudi Arabia", "mers"), ("Lassa fever - Nigeria", "lassa"),
    ("Avian Influenza A(H5N1) - Cambodia", "avian_influenza"), ("Human infection with avian influenza A(H7N9) virus - China", "avian_influenza"),
    ("Influenza A(H1N1) variant virus - Brazil", "avian_influenza"), ("Chikungunya - La Réunion and Mayotte", "chikungunya"),
    ("Influenza A H1N1 variant virus - Brazil", "avian_influenza"),
    ("Influenza A(H1N1) - Somewhere", "influenza"), ("Zika virus disease - India", "zika"), ("Yellow fever - African Region (AFRO)", "yellow_fever"),
    ("Meningococcal disease - Kingdom of Saudi Arabia", "meningitis"), ("Diphtheria - Nigeria", "diphtheria"),
    ("Circulating vaccine-derived poliovirus type 2 (cVDPV2) - Indonesia", "polio"), ("Mpox - Democratic Republic of the Congo", "mpox"),
    ("Cholera - Angola", "cholera"), ("Dengue - Global situation", "dengue"), ("Measles - Morocco", "measles"), ("Seasonal influenza - Global", "influenza"),
    ("Level 2 - Yellow Fever in Colombia", "yellow_fever"),
])
def test_disease_normalization_table(norm, title, expected):
    assert norm.normalize(E.title_parts(title)[0])[0] == expected


@pytest.mark.parametrize("title", ["Undiagnosed disease - Democratic Republic of the Congo", "Hurricane - Jamaica", "Cluster of community deaths - Somewhere", "Acute fever and rash syndrome - X"])
def test_unmapped_diseases_are_never_guessed(norm, title):
    assert norm.normalize(E.title_parts(title)[0]) == (None, None)


PLACES = {k: {"iso3": k, "iso2": k[:2], "name": n, "centroid": c} for k, n, c in [
    ("GIN", "Guinea", [-10.9, 10.4]), ("GNB", "Guinea-Bissau", [-15.0, 12.0]), ("NER", "Niger", [9.4, 17.4]), ("NGA", "Nigeria", [8.0, 9.6]),
    ("COD", "DR Congo", [23.6, -2.9]), ("COG", "Congo Republic", [15.2, -0.8]), ("KEN", "Kenya", [37.8, 0.6]), ("TUV", "Tuvalu", None)]}
ALIASES = {"aliases": {"COD": ["Democratic Republic of the Congo"], "COG": ["Republic of the Congo", "Congo"]}}
GAZ = {"admin1": {"COD": [{"name": "Équateur", "ascii": "Equateur", "code": "CD.02", "geonameid": "1", "lon": 18.3, "lat": 0.05, "n_cities": 3}]},
       "cities": {"KEN": [{"name": "Nairobi", "ascii": "Nairobi", "geonameid": "2", "lon": 36.8, "lat": -1.3, "population": 4000000}]}}


def test_country_matching_prefers_the_longest_name():
    g = E.Geocoder(PLACES, ALIASES, GAZ)
    assert g.countries("Guinea-Bissau and Niger") == ["GNB", "NER"]
    assert g.countries("Nigeria") == ["NGA"]
    assert g.countries("Democratic Republic of the Congo, Kenya and Nigeria") == ["COD", "KEN", "NGA"]
    assert g.countries("Republic of the Congo") == ["COG"]
    assert g.countries("Global situation") == []


def test_geocoding_precision_is_explicit_and_conservative():
    g = E.Geocoder(PLACES, ALIASES, GAZ)
    only_country = g.locate(["COD"], "Cases were reported in Equateur last week.")  # no administrative keyword: stays at country level
    assert [l["precision"] for l in only_country] == ["country"] and only_country[0]["lon"] == 23.6
    with_admin = g.locate(["COD"], "Cases were reported in Equateur Province.")
    assert [l["precision"] for l in with_admin] == ["country", "admin1"] and with_admin[1]["gazetteer_ref"] == "geonames:1"
    assert "population-weighted" in with_admin[1]["note"]
    city = g.locate(["KEN"], "An imported case was confirmed in the city of Nairobi.")
    assert [l["precision"] for l in city] == ["country", "point"] and "not a case location" in city[1]["note"]
    assert [l["precision"] for l in g.locate(["KEN"], "An imported case was confirmed in Nairobi.")] == ["country"]
    no_centroid = g.locate(["TUV"], "")
    assert no_centroid[0]["precision"] == "country" and no_centroid[0]["lon"] is None
    for l in with_admin + city:
        assert l["method"] == "gazetteer_match" and l["method_version"] == "4" and l["source_ids"]


def test_a_city_is_placed_when_the_cases_are_in_that_city_and_its_region():
    places = {"CHN": {"iso3": "CHN", "name": "China", "centroid": [103.9, 36.6]}}
    gaz = {"admin1": {"CHN": [{"name": "Xinjiang", "ascii": "Xinjiang", "code": "CN.13", "geonameid": "1529047", "lon": 84.0, "lat": 42.0},
                              {"name": "Gansu", "ascii": "Gansu", "code": "CN.15", "geonameid": "1810676", "lon": 104.0, "lat": 36.0}]},
           "cities": {"CHN": [{"name": "Ürümqi", "ascii": "UEruemqi", "geonameid": "1529102", "admin1": "CN.13", "lon": 87.6, "lat": 43.801, "population": 4054000}]}}
    g = E.Geocoder(places, {}, gaz)
    points = lambda text: [l["name"] for l in g.locate(["CHN"], text, 2026) if l["precision"] == "point"]  # noqa: E731
    assert points("On 18 December 2026, China notified WHO of three laboratory-confirmed MERS-CoV cases, including one death, in Urumqi, Xinjiang.") == ["Ürümqi"]
    for text in ("Three cases were reported in Urumqi, Gansu.",                          # not the region the city lies in
                 "Three cases were reported in Urumqi.",                                 # no region: another city could be meant
                 "The cases were treated in hospital in Urumqi, Xinjiang.",              # where they were treated
                 "No cases were reported in Urumqi, Xinjiang.",
                 "In 2015, three cases were reported in Urumqi, Xinjiang.",
                 "Samples were tested in Urumqi, Xinjiang."):
        assert points(text) == [], text


def test_a_reviewed_notice_overrides_the_disease_in_its_title_only_while_its_quote_stands():
    doc = {"diseases": [{"id": "influenza", "aliases": ["influenza"]}, {"id": "avian_influenza", "aliases": ["avian influenza"]}],
           "reviewed_notices": [{"report_id": "who_don:X", "disease": "avian_influenza", "quote": "a swine-origin influenza A(H1N1) virus"}]}
    def read(text):
        problems = []
        rows, _ = E.normalize_reports([{"report_id": "who_don:X", "title": "Influenza A(H1N1) - Kenya", "text": text, "published": "2026-01-02"}],
                                      E.DiseaseNormalizer(doc), E.Geocoder(PLACES, ALIASES, GAZ), problems=problems)
        return rows[0]["disease"], len(problems)
    assert read("Kenya notified WHO of one case of infection with a swine-origin influenza A(H1N1) virus.") == ("avian_influenza", 0)
    assert read("Kenya notified WHO of one case.") == ("influenza", 1)
    known = {d["id"] for d in core.load_diseases()["diseases"]}
    assert all(n["disease"] in known and n["quote"] for n in core.load_diseases()["reviewed_notices"])


def test_counts_are_taken_only_from_the_text_with_the_exact_quote():
    c = E.extract_counts("As of 3 November, a total of 10 668 confirmed cases, including 5 198 deaths, have been reported.")
    assert c["cases"]["value"] == 10668 and c["cases"]["case_definition"] == "confirmed" and "10 668 confirmed cases" in c["cases"]["quote"]
    assert c["deaths"]["value"] == 5198 and len(c["cases"]["quote"].split()) <= 14
    assert E.extract_counts("Several cases were reported; one death occurred.") == {}
    assert E.extract_counts("46 suspected and confirmed cases")["cases"]["case_definition"] == "notified"
    assert E.extract_counts("1,234 cases")["cases"] == {**E.extract_counts("1,234 cases")["cases"], "value": 1234, "case_definition": "unknown"}


def test_status_words_are_used_only_when_the_source_says_so():
    assert E.ongoing_from_text("The outbreak is ongoing in three provinces.") == "outbreak is ongoing"
    assert E.ongoing_from_text("Twelve cases were reported in the capital.") is None


def _rep(rid, disease, countries, day, text="", src="who_don", w=1.0):
    return {"report_id": rid, "source_id": src, "dataset_id": "x", "title": f"{disease} - {countries}", "url": f"https://example.org/{rid}", "published": day, "last_modified": day,
            "text": text, "fetch_id": "f", "raw_record_ref": rid, "countries_hint": None, "source_weight": w}


def _events(reports, ids=None, today=dt.date(2026, 11, 9)):
    g = E.Geocoder(PLACES, ALIASES, GAZ)
    reps, unmapped = E.normalize_reports([dict(r) for r in reports], E.DiseaseNormalizer(core.load_diseases()), g)
    return E.group_events(reps, ids if ids is not None else {}, today), unmapped


def test_reports_of_one_event_are_grouped_and_ids_stay_stable():
    reps = [_rep("a", "Cholera", "Kenya", "2026-08-01"), _rep("b", "Cholera", "Kenya", "2026-09-10"), _rep("c", "Cholera", "Kenya", "2025-01-10"), _rep("d", "Cholera", "Nigeria", "2026-09-01"), _rep("e", "Measles", "Kenya", "2026-09-01")]
    ids: dict = {}
    ev, _ = _events(reps, ids)
    by = {e["event_id"]: e for e in ev}
    assert len(ev) == 4  # the 2025 notice is too old to belong to the 2026 event; other country and other disease are separate
    grouped = next(e for e in ev if len(e["reports"]) == 2)
    assert [r["report_id"] for r in grouped["reports"]] == ["a", "b"] and grouped["first_report"] == "2026-08-01"
    ev2, _ = _events(reps + [_rep("f", "Cholera", "Kenya", "2026-10-20")], ids)
    assert grouped["event_id"] in {e["event_id"] for e in ev2} and set(by) <= {e["event_id"] for e in ev2}
    assert len(next(e for e in ev2 if e["event_id"] == grouped["event_id"])["reports"]) == 3


def test_a_notice_naming_two_open_groups_merges_them():
    reps = [_rep("a", "Ebola disease", "Democratic Republic of the Congo", "2026-08-15"), _rep("b", "Ebola disease", "Kenya", "2026-10-19", src="cdc_travel", w=0.6),
            _rep("c", "Ebola disease", "Democratic Republic of the Congo, Kenya and Nigeria", "2026-11-06")]
    ev, _ = _events(reps)
    assert len(ev) == 1 and ev[0]["countries"] == ["COD", "KEN", "NGA"] and ev[0]["source_ids"] == ["cdc_travel", "who_don"]


def test_event_status_recency_indicator_and_unmapped_handling():
    ev, unmapped = _events([_rep("a", "Cholera", "Kenya", "2026-01-10", "The outbreak is ongoing."), _rep("b", "Mystery illness", "Kenya", "2026-11-01"),
                            _rep("c", "Marburg virus disease", "Kenya", "2026-02-01", "On 1 February 2026, Kenya declared the end of the outbreak.")])
    by = {e["disease"]: e for e in ev}
    assert by["cholera"]["status"] == "no_recent_update" and by["cholera"]["status_basis"] == "recency-indicator" and by["cholera"]["status_quote"] is None
    assert by["marburg"]["status"] == "declared_over" and by["marburg"]["status_basis"] == "source-stated"
    assert by["other"]["status"] == "reported" and "disease-unmapped" in by["other"]["quality_flags"] and unmapped == ["Mystery illness"]
    assert not by["marburg"]["rank"]["active"] and by["other"]["rank"]["active"]


def test_rank_formula_is_the_documented_weighted_sum():
    ev = {"days_since_last_report": 0, "cases": {"value": 99999}, "deaths": {"value": 9999}, "countries": ["A"] * 5, "status": "reported", "source_weight": 1.0}
    r = E.rank_event(ev)
    assert r["score"] == pytest.approx(1.0, abs=1e-4) and r["method_version"] == "2"
    assert sum(E.RANK_METHOD["weights"].values()) == pytest.approx(1.0)
    older = E.rank_event({**ev, "days_since_last_report": 30})
    assert older["components"]["recency"] == pytest.approx(np.exp(-1), abs=1e-4) and older["score"] < r["score"]
    assert E.rank_event({**ev, "cases": None, "deaths": None})["components"]["cases"] == 0


def test_event_feed_validation_quarantines_floods_and_drops():
    reps = [{"report_id": str(i)} for i in range(500)]
    assert E.validate_events(reps, 100) and E.validate_events(reps[:50], 100) and E.validate_events([], 0)
    assert E.validate_events(reps[:110], 100) == []


def test_who_don_and_cdc_parsers():
    don = {"value": [{"DonId": "2026-DON625", "Title": "T", "OverrideTitle": "Ebola disease - Kenya", "UseOverrideTitle": True, "PublicationDate": "2026-11-06T17:27:28Z", "LastModified": "2026-11-06T20:54:21Z",
                      "UrlName": "2026-DON625", "Summary": "<p>12 confirmed&nbsp;cases</p>", "Overview": "<script>x()</script><p>More</p>"}]}
    r = E.parse_who_don({"id": "who_don_api", "source_id": "who_don", "item_url": "https://www.who.int/emergencies/disease-outbreak-news/item/{UrlName}"}, json.dumps(don).encode(), "f")[0]
    assert r["report_id"] == "who_don:2026-DON625" and r["title"] == "Ebola disease - Kenya" and r["url"].endswith("/2026-DON625") and "x()" not in r["text"] and "12 confirmed cases" in r["text"]
    with pytest.raises(SchemaChange):
        E.parse_who_don({"id": "x", "source_id": "who_don", "item_url": "{UrlName}"}, b'{"value": [{"Title": "x"}]}', "f")
    rss = b"""<?xml version="1.0"?><rss><channel><item><title>Level 2 - Yellow Fever in Colombia</title><description><![CDATA[Cases rose. Country List :  Colombia]]></description>
    <link>https://wwwnc.cdc.gov/travel/notices/level2/yellow-fever-colombia</link><pubDate>Fri, 16 Oct 2026 04:00:00 GMT</pubDate></item></channel></rss>"""
    c = E.parse_cdc_travel({"id": "cdc_travel_rss", "source_id": "cdc_travel"}, rss, "f")[0]
    assert c["published"] == "2026-10-16" and c["countries_hint"] == "Colombia" and c["text"] == "Cases rose."
    with pytest.raises(SchemaChange):
        E.parse_cdc_travel({"id": "x", "source_id": "cdc_travel"}, b"<html></html>", "f")


def test_who_don_uses_the_date_a_notice_was_first_published():
    """WHO re-issued its archive under new dates: a notice from 2000 must never appear as one from 2024."""
    ds = {"id": "who_don_api", "source_id": "who_don", "item_url": "{UrlName}"}
    row = {"Title": "Yellow fever - Brazil", "LastModified": "", "Summary": "", "Overview": ""}
    don = {"value": [{**row, "DonId": "2000DON213", "UrlName": "2000DON213", "PublicationDate": "2024-03-14T09:43:15Z", "PublicationDateAndTime": "2000-01-24T11:00:00Z"},
                     {**row, "DonId": "2026-DON625", "UrlName": "2026-DON625", "PublicationDate": "2026-11-06T17:27:28Z", "PublicationDateAndTime": "2026-11-06T17:27:00Z"},
                     {**row, "DonId": "2026-DON626", "UrlName": "2026-DON626", "PublicationDate": "2026-11-07T10:00:00Z"}]}
    old, new, undated = E.parse_who_don(ds, json.dumps(don).encode(), "f")
    assert old["published"] == "2000-01-24" and old["reissued"] == "2024-03-14"
    assert new["published"] == "2026-11-06" and "reissued" not in new and undated["published"] == "2026-11-07"
    cfg = next(d for d in core.load_yaml(core.CONFIG / "datasets.yaml")["events"] if d["id"] == "who_don_api")
    assert "PublicationDateAndTime" in cfg["url"] and "Epidemiology" not in cfg["url"] and cfg["start"] > old["published"]


def test_table_images_are_listed_and_never_read():
    markup = ('<p>Text</p><img src="https://cdn.who.int/x/table-1.-diphtheria.jpg?v=1" title="Table 1. Diphtheria" alt="a">'
              '<img src="https://cdn.who.int/x/figure-2.png" alt="Epidemic curve"><img src="https://cdn.who.int/x/hantavirus_table.png">')
    got = E.table_images(markup)
    assert [g["label"] for g in got] == ["Table 1. Diphtheria", ""] and got[1]["src"].endswith("hantavirus_table.png")
    assert E.table_images("") == [] and E.table_images('<img src="https://cdn.who.int/x/vegetable.png" alt="Market">') == []


def test_count_review_queue_lists_tables_and_unreviewed_readings():
    import importlib.util
    spec = importlib.util.spec_from_file_location("queue", core.ROOT / "scripts" / "count_review_queue.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rep = {"report_id": "who_don:1", "title": "Cholera - A and B", "url": "https://example.invalid/1", "published": "2026-01-02", "countries": ["KEN", "BDI"],
           "unchecked": [{"field": "cases", "country": None, "value": 10, "quote": "10 cases", "hold": ["earlier-year"]},
                         {"field": "cases", "country": "KEN", "value": 7, "quote": "a total of 7 cases in Kenya", "hold": []}],
           "table_images": [{"label": "Table 1", "src": "https://example.invalid/t.png"}]}
    tables, readings = mod.queue([{"event_id": "e", "reports": [rep]}])
    assert len(tables) == 1 and [(r["field"], r["country"], r["value"]) for r in readings] == [("cases", None, 10), ("cases", "KEN", 7)]
    text = mod.render(tables, readings)
    assert "report_id: who_don:1" in text and "country: KEN" in text and "| cases | KEN | 7 | — |" in text and "| 10 | earlier-year |" in text


def test_rki_state_years_are_complete_years_only():
    from uo import subnational as SN
    head = "Meldewoche\tRegion\tRegion_Id\tAltersgruppe\tFallzahl\tInzidenz\n"
    lines = []
    for w in range(1, 53):  # 2024 has 52 ISO weeks; the national row is there every week
        lines.append(f"2024-W{w:02d}\tDeutschland\t00\t00+\t10\t0.1")
        if w <= 3:  # Bremen has no row in most weeks: no cases were notified there
            lines += [f"2024-W{w:02d}\tBremen\t04\t00+\t2\t0.3", f"2024-W{w:02d}\tBremen\t04\t00-14\t1\t0.3"]
    lines += ["2023-W01\tDeutschland\t00\t00+\t5\t0.1", "2023-W01\tBremen\t04\t00+\t5\t0.1",   # 2023: the file does not cover the year
              "2026-W01\tBremen\t04\t00+\t9\t0.1", "2024-W02\tunbekannt\tNA\t00+\t4\tNA"]
    df = SN.parse_rki_flu_records(("\ufeff" + head + "\n".join(lines)).encode(), dt.date(2026, 11, 25))
    assert df.to_dict("records") == [{"iso3": "DEU", "name": "Bremen", "year": 2024, "value": 6.0, "ptype": "W",
                                      "detail": "laboratory-confirmed cases notified in reporting weeks 1 to 52, all ages"}]
    with pytest.raises(SchemaChange):
        SN.parse_rki_flu_records(b"a\tb\n1\t2\n", dt.date(2026, 1, 1))


def test_ukhsa_region_years_need_every_week_and_no_reporting_delay():
    from uo import subnational as SN
    def rows(year, n_weeks, delay_last=False, value=1.0, age="all"):
        first = dt.date.fromisocalendar(year, 1, 1)
        return [{"date": (first + dt.timedelta(weeks=i)).isoformat(), "metric_value": value, "age": age, "sex": "all", "stratum": "default",
                 "in_reporting_delay_period": delay_last and i == n_weeks - 1} for i in range(n_weeks)]
    doc = {"regions": {"London": rows(2024, 52, value=2.0) + rows(2025, 52, delay_last=True) + rows(2026, 40),   # 2025 still in the delay; 2026 is current
                       "North East": rows(2024, 51) + rows(2024, 52, age="01-04"),                               # a week missing; other ages ignored
                       "South West": rows(2024, 52, value=0.0)}}                                                  # a year of zeros is a real zero
    df = SN.parse_ukhsa_region_records(json.dumps(doc).encode(), dt.date(2026, 11, 25))
    assert [(r["name"], r["year"], r["value"]) for r in df.to_dict("records")] == [("London", 2024, 104.0), ("South West", 2024, 0.0)]
    assert set(df["iso3"]) == {"GBR"}
    with pytest.raises(SchemaChange):
        SN.parse_ukhsa_region_records(b'{"results": []}', dt.date(2026, 1, 1))


def test_dissolve_removes_shared_borders_and_grouping_follows_the_boundary_file():
    from uo import subnational as SN
    sq = lambda x: {"type": "Polygon", "coordinates": [[[x, 0], [x + 1, 0], [x + 1, 1], [x, 1], [x, 0]]]}  # noqa: E731
    left, right = sq(0), {"type": "Polygon", "coordinates": [[[1, 0], [1, 1], [2, 1], [2, 0], [1, 0]][::-1]]}
    right["coordinates"][0] = [[1, 0], [2, 0], [2, 1], [1, 1], [1, 0]]
    got = SN.dissolve([left, right])
    assert got["type"] == "MultiPolygon" and len(got["coordinates"]) == 1
    ring = got["coordinates"][0][0]
    assert ring[0] == ring[-1] and len(ring) == 7 and {tuple(p) for p in ring} == {(0, 0), (1, 0), (2, 0), (2, 1), (1, 1), (0, 1)}
    apart = SN.dissolve([sq(0), sq(5)])            # not neighbours: two outlines
    assert len(apart["coordinates"]) == 2
    shapes = [{"code": "a", "iso3": "GBR", "name": "A", "names": ["A"], "geom": left, "unit": "England", "group": "East"},
              {"code": "b", "iso3": "GBR", "name": "B", "names": ["B"], "geom": right, "unit": "England", "group": "East"},
              {"code": "c", "iso3": "GBR", "name": "C", "names": ["C"], "geom": sq(5), "unit": "Wales", "group": "East Wales"},
              {"code": "d", "iso3": "GBR", "name": "D", "names": ["D"], "geom": sq(7), "unit": "England", "group": ""},   # no region stated: left out
              {"code": "e", "iso3": "FRA", "name": "E", "names": ["E"], "geom": sq(9), "unit": "France", "group": "X"}]
    out = SN.group_shapes(shapes, "GBR", "England")
    assert [(o["code"], o["name"], o["n_members"]) for o in out] == [("GBR-G-east", "East", 2), ("GBR-G-wales", "Wales", 1)]
    aliases = core.load_yaml(core.CONFIG / "admin1_aliases.yaml")["aliases"]["GBR"]
    assert aliases == {"London": "Greater London", "East of England": "East", "Yorkshire and Humber": "Yorkshire and the Humber"}


def test_two_sources_can_cover_one_disease():
    from uo import subnational as SN
    out: dict = {}
    SN.add_products(out, {"measles": {"countries": {"USA": {}}}})
    SN.add_products(out, {"measles": {"countries": {"GBR": {}}}, "influenza": {"countries": {"DEU": {}}}})
    assert [sorted(p["countries"]) for p in out["measles"]] == [["USA"], ["GBR"]] and len(out["influenza"]) == 1


# ----------------------------------------------------------------------------- failures become issues (never pull requests)

def test_source_failure_writes_an_issue_with_last_good_snapshot_and_schema_diff(tmp_path, monkeypatch):
    from uo import build
    monkeypatch.setattr(core, "STATE", tmp_path)
    err = SchemaChange("columns changed", expected=["A", "B"], found=["A", "C"])
    build._issue_for_failure("who_flunet_weekly", core.load_registry()["who_flunet"], err, {"who_flunet_weekly": {"last_good_snapshot": "20261109T000000Z"}})
    rec = json.loads(next((tmp_path / "issues").glob("*.json")).read_text())
    assert "who_flunet" in rec["body"] and "20261109T000000Z" in rec["body"] and "- B" in rec["body"] and "+ C" in rec["body"]
    assert "does not open pull requests" in rec["body"] and rec["kind"] == "source-failure"


def test_http_get_retries_with_backoff_then_fails(monkeypatch):
    import requests
    calls = {"n": 0}

    class R:
        status_code = 503
        content = b""
        headers: dict = {}

    def fake(*a, **k):
        calls["n"] += 1
        return R()
    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setenv("UO_BACKOFF", "0")
    with pytest.raises(PipelineError):
        core.http_get("https://example.org/x", retries=3)
    assert calls["n"] == 3
    R.status_code = 404
    calls["n"] = 0
    with pytest.raises(SchemaChange):  # a moved endpoint is not retried
        core.http_get("https://example.org/x", retries=3)
    assert calls["n"] == 1


def test_raw_archive_respects_redistribution_permission(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "STATE", tmp_path / "state")
    monkeypatch.setattr(core, "R2_OUT", tmp_path / "r2")
    reg = core.load_registry()
    closed = core.archive_raw({"id": "who_flunet_weekly", "source_id": "who_flunet", "raw_ext": "json"}, reg, "https://x", b"{}")
    open_ = core.archive_raw({"id": "owid_measles", "source_id": "owid", "raw_ext": "csv"}, reg, "https://x", b"a,b")
    assert not closed.archive_public and closed.archive_key is None and not (tmp_path / "r2" / "raw" / "who_flunet_weekly").exists()
    assert open_.archive_public and (tmp_path / "r2" / open_.archive_key).read_bytes() == b"a,b"
    assert len(closed.raw_file_hash) == 64 and "raw_path" not in closed.public() and closed.public()["retrieved_at"].endswith("Z")


def test_reviewed_unclassified_names_stay_other_without_raising_an_issue():
    """Names a person reviewed (config: reviewed_unclassified) are never mapped to a disease and are not re-reported."""
    n = E.DiseaseNormalizer(core.load_diseases())
    assert n.normalize("Hurricane") == (None, None)
    ev, unmapped = _events([_rep("a", "Hurricane", "Jamaica", "2026-11-01"), _rep("b", "Mystery illness", "Kenya", "2026-11-01"),
                            _rep("c", "Psittacosis", "Kenya", "2026-11-01")])
    assert unmapped == ["Mystery illness"]
    assert sorted(e["disease"] for e in ev) == ["other", "other", "psittacosis"]
    assert _events([_rep("d", "WHO’s Global Public Health Intelligence Activities", "Kenya", "2026-11-01")])[1] == []   # curly apostrophe


def test_reused_fetch_restores_public_raw_copy_and_local_path(tmp_path, monkeypatch):
    """CI restores state on a fresh machine: a reused fetch must find its raw file locally and re-create the public copy."""
    from uo import build as B
    state, r2 = tmp_path / "state", tmp_path / "r2"
    monkeypatch.setattr(B, "STATE", state); monkeypatch.setattr(B, "R2_OUT", r2)
    h = "ab" * 32
    (state / "raw" / "ds_ok").mkdir(parents=True); (state / "raw" / "ds_ok" / f"{h}.csv").write_bytes(b"x,y\n1,2\n")
    (state / "last_fetch").mkdir()
    rec = dict(fetch_id="ds_ok@abababababab", dataset_id="ds_ok", source_id="s", url="https://example.org/a.csv", retrieved_at="2026-01-01T00:00:00Z",
               raw_file_hash=h, bytes=8, raw_path="/somewhere/else/that/does/not/exist.csv", archive_public=True, archive_key=f"raw/ds_ok/{h}.csv",
               http_last_modified=None, link_kind="deep")
    (state / "last_fetch" / "ds_ok.json").write_text(json.dumps([rec]))
    (f,) = B._load_fetches("ds_ok")
    assert open(f.raw_path, "rb").read() == b"x,y\n1,2\n" and (r2 / "raw" / "ds_ok" / f"{h}.csv").read_bytes() == b"x,y\n1,2\n"
    private = dict(rec, archive_public=False, archive_key=None)
    (state / "last_fetch" / "ds_ok.json").write_text(json.dumps([private]))
    shutil.rmtree(r2); B._load_fetches("ds_ok")
    assert not r2.exists()  # non-redistributable raw files are never copied to the public folder
    (state / "raw" / "ds_ok" / f"{h}.csv").unlink()
    assert B._load_fetches("ds_ok") is None  # no raw bytes behind the record: fetch again


# ----------------------------------------------------------------------------- subnational (first-level regions)

def _shape(code, iso3, name, names=None, box=(0, 0, 1, 1)):
    x0, y0, x1, y1 = box
    return {"code": code, "iso3": iso3, "name": name, "names": names or [name],
            "geom": {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}}


def test_region_names_match_only_exactly_and_never_across_countries():
    from uo import subnational as S
    shapes = [_shape("THA-1", "THA", "Chon Buri"), _shape("THA-2", "THA", "Bangkok Metropolis", ["Bangkok Metropolis", "Krung Thep|Bangkok"]),
              _shape("AUS-1", "AUS", "New South Wales", ["New South Wales", "NSW"]), _shape("X-1", "XXA", "Springfield"), _shape("X-2", "XXA", "Springfield")]
    idx = S.name_index(shapes)
    assert S.match_name("THA", "CHONBURI", idx, {}) == "THA-1"            # spacing differs: same folded name
    assert S.match_name("THA", "BANGKOK", idx, {}) == "THA-2"             # an alternative name listed by the boundary source
    assert S.match_name("AUS", "NSW", idx, {}) == "AUS-1"
    assert S.match_name("THA", "CHON BURY", idx, {}) is None              # a near miss is not a match
    assert S.match_name("AUS", "CHONBURI", idx, {}) is None               # never across countries
    assert S.match_name("XXA", "Springfield", idx, {}) is None            # two regions share the name: ambiguous
    assert S.match_name("THA", "EASTERN SEABOARD", idx, {"THA": {"EASTERN SEABOARD": "Chon Buri"}}) == "THA-1"   # reviewed alias


def test_region_product_keeps_unmatched_names_and_flags_conflicts():
    from uo import subnational as S
    rec = pd.DataFrame([("THA", "CHONBURI", 2020, 10.0, "Y", "confirmed"), ("THA", "CHON BURI", 2020, 12.0, "Y", "confirmed"),
                        ("THA", "CHON BURI", 2021, 7.0, "M", "suspected"), ("THA", "NOWHERE", 2021, 3.0, "Y", "confirmed"),
                        ("ZZZ", "UNKNOWN", 2021, 1.0, "Y", "confirmed")], columns=["iso3", "name", "year", "value", "ptype", "detail"])
    p = S.build_dengue_product(rec, [_shape("THA-1", "THA", "Chon Buri"), _shape("THA-2", "THA", "Rayong", box=(1, 0, 2, 1))], {})
    assert list(p["countries"]) == ["THA"]                                 # a country with nothing matched is not published
    c = p["countries"]["THA"]
    assert c["years"] == [2020, 2021] and c["n_units"] == 3 and c["n_matched"] == 2 and c["conflicts"] == ["Chon Buri 2020"]
    assert p["unmatched"] == ["THA: NOWHERE", "ZZZ: UNKNOWN"]
    assert {u["name_in_source"]: u["id"] for u in c["units"]} == {"CHON BURI": "THA-1", "CHONBURI": "THA-1", "NOWHERE": None}
    assert len(p["boundaries"]["THA"]["features"]) == 2                    # regions without data are still drawn


def test_geometry_simplification_keeps_rings_closed_and_drops_islets():
    from uo import subnational as S
    big = [[0, 0], [5, 0.001], [10, 0], [10, 10], [0, 10], [0, 0]]
    islet = [[20, 20], [20.001, 20], [20.001, 20.001], [20, 20.001], [20, 20]]
    g = S.simplify_geometry({"type": "MultiPolygon", "coordinates": [[big], [islet]]})
    assert g["type"] == "Polygon" and g["coordinates"][0][0] == g["coordinates"][0][-1] and [5, 0.001] not in g["coordinates"][0]


def test_rss_notice_parser_reads_items_and_rejects_a_changed_feed():
    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Updates</title>
      <item><title>Ebola disease: Multi-country outbreak 2026</title><link>https://example.org/en/ebola-2026</link>
        <description>&lt;p&gt;Since May 2026, 12 confirmed cases.&lt;/p&gt;</description><pubDate>Mon, 19 Oct 2026 17:36:21 +0200</pubDate></item>
      <item><title>Job vacancies</title><link>https://example.org/en/jobs</link><description/><pubDate>Tue, 20 Oct 2026 09:00:00 +0200</pubDate></item>
    </channel></rss>"""
    ds = {"id": "x_feed", "source_id": "x", "label": "X feed"}
    reps = E.parse_rss_notices(ds, feed, "x_feed@abc")
    assert [r["report_id"] for r in reps] == ["x:ebola-2026:2026-10-19", "x:jobs:2026-10-20"]
    assert reps[0]["text"] == "Since May 2026, 12 confirmed cases." and reps[0]["countries_hint"] is None and reps[0]["url"].startswith("https://")
    norm = E.DiseaseNormalizer(core.load_diseases())
    assert [norm.normalize(r["title"])[0] for r in reps] == ["ebola", None]     # require_disease keeps only the first
    with pytest.raises(E.SchemaChange):
        E.parse_rss_notices(ds, b"<rss><channel><item><title>No date</title><link>https://example.org/a</link></item></channel></rss>", "f")
    with pytest.raises(E.SchemaChange):
        E.parse_rss_notices(ds, b"<html>moved</html>", "f")


def test_countryless_notices_join_the_single_overlapping_outbreak_and_old_ids_are_remembered():
    """Grouping v2: an "Ebola: multi-country outbreak" notice belongs with the one Ebola event open at the time."""
    reports = [_rep("a", "Ebola disease", "Democratic Republic of the Congo", "2026-05-22"), _rep("m", "Ebola disease", "", "2026-06-01"),
               _rep("b", "Ebola disease", "Democratic Republic of the Congo", "2026-07-01")]
    ids: dict = {}
    ev1, _ = _events(reports, ids=ids, today=dt.date(2026, 7, 10))
    assert len(ev1) == 1 and len(ev1[0]["reports"]) == 3 and ev1[0]["countries"] == ["COD"]
    assert "includes-notices-without-a-country" in ev1[0]["quality_flags"]
    # an id handed out before the merge rule existed keeps resolving
    old = {"a": "ebola-cod-old", "b": "ebola-cod-old", "m": "ebola-multi-old"}
    ev2, _ = _events(reports, ids=old, today=dt.date(2026, 7, 10))
    assert [e["event_id"] for e in ev2] == ["ebola-cod-old"] and ev2[0]["supersedes"] == ["ebola-multi-old"]
    assert old["__superseded__"] == {"ebola-multi-old": "ebola-cod-old"} and old["m"] == "ebola-cod-old"


def test_countryless_notice_is_not_merged_when_two_outbreaks_could_be_meant():
    reports = [_rep("a", "Ebola disease", "Democratic Republic of the Congo", "2026-05-22"), _rep("u", "Ebola disease", "Kenya", "2026-05-25"),
               _rep("m", "Ebola disease", "", "2026-06-01")]
    ev, _ = _events(reports, today=dt.date(2026, 7, 10))
    assert sorted(len(e["reports"]) for e in ev) == [1, 1, 1] and sum(1 for e in ev if not e["countries"]) == 1


def test_a_checked_count_without_a_definition_is_not_a_headline():
    ok = [{"report_id": "who_don:g1", "field": "cases", "action": "confirm", "value": 120, "reviewed": "2026-11-02"}]
    one, _ = _gate_event([("2026-11-01", "A total of 120 confirmed cases and 3 deaths were reported.")], ok)
    assert one["cases"]["value"] == 120 and one["counts_suppressed"] is None and one["deaths"] is None and "deaths" in one["counts_withheld"]
    vague, _ = _gate_event([("2026-11-01", "A total of 120 cases were reported.")], ok)
    assert vague["cases"]["value"] == 120 and vague["counts_suppressed"] == "definition-unknown" and "counts-not-shown-as-headline" in vague["quality_flags"]


def test_every_dataset_states_its_date_basis():
    for ds in core.load_datasets():
        assert ds.get("date_basis") in {"report_date", "source_period", "calendar_year"}, ds["id"]
        assert ds.get("date_basis_field"), ds["id"]


def test_quoted_sentences_are_verbatim_and_limited():
    text = ("On 5 October 2026, WHO was informed about an imported case in Kenya with travel history from the affected area. "
            "Response activities continue. The patient was medically evacuated on 7 October. Symptom onset was on 1 October 2026.")
    route = E.quoted_sentences(text, E.ROUTE_RX)
    assert route == ["On 5 October 2026, WHO was informed about an imported case in Kenya with travel history from the affected area.",
                     "The patient was medically evacuated on 7 October."]
    assert E.quoted_sentences(text, E.ONSET_RX) == ["Symptom onset was on 1 October 2026."]
    assert E.quoted_sentences("Nothing relevant here.", E.ROUTE_RX) == []
    assert all(q in text for q in route)   # quotes are the notice's own words, never rewritten


def test_notice_check_only_reports_unknown_ids():
    from uo.notice_check import new_ids
    assert new_ids(["a:1", "a:2", "b:9", "a:2"], ["a:1", "zz"]) == ["a:2", "b:9"]
    assert new_ids(["a:1"], ["a:1"]) == []
    assert new_ids([], ["a:1"]) == []


def test_notice_check_filters_general_feeds_like_the_pipeline():
    import datetime as dt
    from uo import events as ev
    from uo.core import load_diseases
    from uo.notice_check import recent_reports
    rss = b"""<?xml version="1.0"?><rss><channel>
      <item><title>Measles outbreak update</title><link>https://example.org/a</link><pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate><description>x</description></item>
      <item><title>Annual meeting of the network</title><link>https://example.org/b</link><pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate><description>x</description></item>
    </channel></rss>"""
    ds = {"id": "t", "source_id": "ecdc", "connector": "rss_notices", "url": "https://example.org/feed", "require_disease": True}
    reps = recent_reports(ds, ev.DiseaseNormalizer(load_diseases()), dt.date(2026, 11, 3), get=lambda url, **k: (rss, {}))
    assert [r["title"] for r in reps] == ["Measles outbreak update"]


# ---------------------------------------------------------------- correctness guards added with the Nov 2026 audit

def test_flunet_blank_detections_beside_samples_are_zero_but_never_without_samples():
    import json
    from uo.connectors import parse_flunet
    ds = {"id": "who_flunet_weekly", "source_id": "who_flunet", "disease": "influenza"}
    rows = [
        {"COUNTRY_CODE": "AAA", "ISO_WEEKSTARTDATE": "2026-01-05T00:00:00Z", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": 80, "INF_ALL": None, "INF_NEGATIVE": 80},
        {"COUNTRY_CODE": "AAA", "ISO_WEEKSTARTDATE": "2026-01-12T00:00:00Z", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": 80, "INF_ALL": None},
        {"COUNTRY_CODE": "AAA", "ISO_WEEKSTARTDATE": "2026-01-19T00:00:00Z", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": None, "INF_ALL": None},
        {"COUNTRY_CODE": "AAA", "ISO_WEEKSTARTDATE": "2026-01-26T00:00:00Z", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": 0, "INF_ALL": None},
        {"COUNTRY_CODE": "AAA", "ISO_WEEKSTARTDATE": "2026-02-02T00:00:00Z", "ORIGIN_SOURCE": "SENTINEL", "SPEC_PROCESSED_NB": 80, "INF_ALL": None, "INF_NEGATIVE": 60},
    ]
    df = parse_flunet(ds, json.dumps({"value": rows}).encode(), "f@1", {})
    det = df[df["metric"] == "detections"].set_index("period")["value"].to_dict()
    assert det == {"2026-01-05": 0.0, "2026-01-12": 0.0}   # no samples, zero samples, or a contradicting negative count: stays missing


def test_percent_positive_pairs_systems_and_never_exceeds_100():
    import pandas as pd
    from uo import timeseries as T
    def row(system, metric, value, period="2026-01-05"):
        return {"dataset_id": "who_flunet_weekly", "iso3": "BEL", "period": period, "surveillance_system": system, "metric": metric, "value": value}
    df = pd.DataFrame([
        row("non_sentinel", "detections", 1209),            # detections only: cannot be divided by another system's samples
        row("sentinel", "specimens_processed", 4), row("sentinel", "detections", 0),
        row("not_defined", "specimens_processed", 10), row("not_defined", "detections", 25),   # more detections than samples: not computable
        row("sentinel", "specimens_processed", 200, "2026-01-12"), row("sentinel", "detections", 40, "2026-01-12"),
    ])
    pr = T.flu_paired(df).set_index("period")
    assert (pr["det"].fillna(0) <= pr["spec"].fillna(0)).all()
    assert pr.loc["2026-01-05", ["det", "spec", "n_excluded"]].tolist() == [0, 4, 1]
    assert pr.loc["2026-01-12", ["det", "spec"]].tolist() == [40, 200]


def test_positivity_flag_needs_the_weeks_own_interval_to_clear_the_threshold():
    p = _weeks(30)
    base = [8.0] * 29
    params = {**S.FLAG_PARAMS, **S.POSITIVITY_FLAG_PARAMS}
    # 21.7% from 92 samples (20 positive): above the threshold, but its 95% interval reaches well below it
    small = S.compute_flags(p, base + [21.74], "W", "2099-01-01", False, params, reported=set(p), samples={p[-1]: (20, 92)})
    assert small[-1]["status"] == "suppressed-within-sampling-uncertainty" and small[-1]["interval95"][0] < small[-1]["threshold"]
    big = S.compute_flags(p, base + [21.74], "W", "2099-01-01", False, params, reported=set(p), samples={p[-1]: (2174, 10000)})
    assert big[-1]["status"] == "flagged" and big[-1]["interval95"][0] > big[-1]["threshold"]
    assert S.POSITIVITY_FLAG_PARAMS["min_specimens"] >= 100


def test_batch_reporting_label_only_after_a_week_with_no_report():
    p = _weeks(30)
    params = {**S.FLAG_PARAMS, **S.POSITIVITY_FLAG_PARAMS}
    vals = [8.0] * 28 + [40.0]
    periods = p[:28] + [p[29]]           # week 28 has no percentage (too few samples or no report)
    smp = {p[29]: (4000, 10000)}
    low = S.compute_flags(periods, vals, "W", "2099-01-01", False, params, reported=set(p), samples=smp)
    assert low[-1]["status"] == "suppressed-previous-week-too-few-samples"
    gone = S.compute_flags(periods, vals, "W", "2099-01-01", False, params, reported=set(periods), samples=smp)
    assert gone[-1]["status"] == "suppressed-possible-batch-reporting"
    zero = S.compute_flags(p, [8.0] * 28 + [0.0, 40.0], "W", "2099-01-01", False, params, reported=set(p), samples=smp)
    assert zero[-1]["status"] == "flagged"   # 0% the week before is a real value, not a sign of batching


def test_completeness_lag_counts_thin_recent_periods():
    p = _weeks(30)
    n = {x: 100 for x in p}
    n[p[-1]], n[p[-2]], n[p[-3]] = 20, 60, 71     # 71% of the usual reporters is still incomplete
    out = S.completeness_lag(n, p[-1], "W")
    assert out["lag_periods"] == 3 and out["share_at_first_complete"] == 1.0
    assert S.completeness_lag({x: 100 for x in p}, p[-1], "W")["lag_periods"] == 0


def test_a_notice_listing_many_countries_does_not_glue_or_inflate_events():
    import datetime as dt
    from uo import events as E
    def rep(i, pub, countries):
        return {"report_id": f"t:{i}", "disease": "measles", "published": pub, "countries": countries, "disease_name_in_source": "Measles",
                "title": "t", "url": "https://example.org", "source_id": "who_don", "dataset_id": "who_don_api", "last_modified": "", "fetch_id": "f",
                "raw_record_ref": "r", "counts": {}, "status_stated": None, "status_quote": None, "locations": [], "text": "", "source_weight": 1.0,
                "route_quotes": [], "onset_quotes": [], "origin_type": "source-reported"}
    world = [f"C{i:02d}" for i in range(40)]
    evs = E.group_events([rep(1, "2026-01-05", ["C01"]), rep(2, "2026-01-20", ["C30"]), rep(3, "2026-02-01", world)], {}, dt.date(2026, 3, 1))
    assert max(len(e["countries"]) for e in evs) == 1                      # the global notice adds no country to any event
    assert len([e for e in evs if e["countries"]]) == 2                    # and does not merge the two outbreaks
    assert E.GROUP_METHOD["max_notice_countries"] <= 12



@pytest.mark.parametrize("titles, scope", [
    (["Yellow fever - WHO African Region"], "who_afr"), (["Dengue – the Region of the Americas"], "who_amr"), (["Psittacosis – European region"], "who_eur"),
    (["Cholera – Global situation"], "global"), (["Level 1 - Global Dengue"], "global"), (["Mpox worldwide overview"], "global"),
    (["Measles – Region of the Americas", "Level 1 - Global Measles"], "global"),                       # the widest area stated
    (["Yellow fever - African Region (AFRO)", "Yellow fever - Region of the Americas"], "multiple_countries"),
    (["Severe acute hepatitis of unknown origin in children - Multicountry"], "multiple_countries"),
    (["Yellow fever - East, West, and Central Africa"], "multiple_countries"),
    (["Rabies"], "unknown"), (["WHO’s Global Public Health Intelligence Activities – 2025"], "unknown"),  # "global" here is not a place
])
def test_scope_comes_from_the_titles_only(titles, scope):
    from uo import events as E
    assert E.title_scope([{"title": t, "source_id": "who_don"} for t in titles]) == scope


def test_a_who_region_is_read_from_who_notices_only():
    from uo import events as E
    assert E.title_scope([{"title": "Measles - European region", "source_id": "ecdc"}]) == "unknown"

def _geo_two():
    places = {"COD": {"name": "Democratic Republic of the Congo", "centroid": [23, -3]}, "UGA": {"name": "Uganda", "centroid": [32, 1]},
              "KEN": {"name": "Kenya", "centroid": [38, 0]}}
    return E.Geocoder(places, {"aliases": {"COD": ["DRC"]}}, {})


def test_a_count_is_given_to_a_country_only_when_one_sentence_states_its_total_and_names_it_alone():
    g = _geo_two()
    text = ("As of 3 November, a total of 10 668 confirmed cases, including 5 198 deaths, have been reported. "
            "Uganda has reported a total of 46 confirmed cases and 12 deaths as of 2 November. "
            "Kenya and Uganda together reported a total of 50 suspected cases. "
            "In the DRC, an additional 964 confirmed cases have been recorded. "
            "To date, 9 900 confirmed cases have been recorded in the DRC; so far 4 800 deaths were recorded in the DRC. "
            "In 2018, a total of 23 confirmed cases were reported from Kenya. "
            "Kenya has reported 7 cases. "
            "Tanzania reported a total of 3 cases.")
    cc = E.extract_country_counts(text, ["COD", "UGA", "KEN"], g, 2026)
    assert cc["UGA"]["cases"]["value"] == 46 and cc["UGA"]["cases"]["case_definition"] == "confirmed" and cc["UGA"]["deaths"]["value"] == 12
    assert cc["UGA"]["cases"]["quote"] == "Uganda has reported a total of 46 confirmed cases and 12 deaths as of 2 November."
    assert cc["COD"]["cases"]["value"] == 9900 and cc["COD"]["deaths"]["value"] == 4800   # the "additional 964" sentence is not a total
    assert "KEN" not in cc      # named with Uganda; a 2018 background figure; a figure with no totals wording: none is used
    assert E.extract_country_counts(text, ["COD"], g, 2026).keys() == {"COD"}             # a country the notice is not about is ignored
    assert E.extract_country_counts("Cases were reported in Uganda as of 2 November.", ["UGA", "KEN"], g, 2026) == {}


def test_a_review_confirms_corrects_rejects_or_adds_a_reading_and_reports_what_does_not_match():
    def rep():
        return {"report_id": "x:1", "counts": {"cases": {"value": 46, "case_definition": "confirmed", "quote": "46 confirmed cases"}, "deaths": {"value": 12, "quote": "12 deaths"}},
                "country_counts": {"UGA": {"cases": {"value": 40, "quote": "Uganda has reported 40 confirmed cases."}}}}
    r = rep()
    assert E.apply_count_reviews(r, [{"field": "cases", "action": "confirm", "value": 46, "reviewed": "2026-11-25"}]) == []
    assert r["counts"]["cases"]["review"]["action"] == "confirmed" and r["counts"]["cases"]["value"] == 46
    r = rep()
    assert E.apply_count_reviews(r, [{"field": "cases", "country": "UGA", "action": "correct", "value": 41, "reviewed": "2026-11-25"}]) == []
    assert r["country_counts"]["UGA"]["cases"]["value"] == 41 and r["country_counts"]["UGA"]["cases"]["review"]["previous_value"] == 40
    r = rep()
    assert E.apply_count_reviews(r, [{"field": "deaths", "action": "reject", "reviewed": "2026-11-25"}]) == []
    assert "deaths" not in r["counts"] and r["rejected_counts"][0]["value"] == 12
    r = rep()
    assert E.apply_count_reviews(r, [{"field": "deaths", "country": "KEN", "action": "correct", "value": 3, "quote": "Kenya: 3 deaths (Table 1)", "quote_from": "table", "reviewed": "2026-11-25"}]) == []
    assert r["country_counts"]["KEN"]["deaths"]["method"] == "human_review" and r["country_counts"]["KEN"]["deaths"]["review"]["action"] == "added"
    r = rep()
    bad = E.apply_count_reviews(r, [{"field": "cases", "action": "confirm", "value": 99}, {"field": "deaths", "country": "KEN", "action": "confirm"}, {"field": "cases", "action": "correct"}])
    assert len(bad) == 3 and r == rep()         # nothing changes when a review does not match
    r = {**rep(), "text": "Kenya reported\n three deaths."}
    bad = E.apply_count_reviews(r, [{"field": "deaths", "country": "KEN", "action": "correct", "value": 3, "quote": "Kenya reported 3 deaths."}])
    assert "word for word" in bad[0] and "KEN" not in r["country_counts"]
    assert E.apply_count_reviews(r, [{"field": "deaths", "country": "KEN", "action": "correct", "value": 3, "quote": "Kenya reported three deaths."}]) == []


def test_us_state_figures_take_the_last_week_of_each_completed_year_and_only_complete_sums():
    import datetime as _dt, json as _json
    from uo import subnational as S
    def row(state, year, week, label, m3=None, flag=None, loc=True):
        r = {"states": state, "year": str(year), "week": str(week), "label": label}
        if loc: r["location1"] = state
        if m3 is not None: r["m3"] = str(m3)
        if flag: r["m3_flag"] = flag
        return r
    rows = [
        row("Texas", 2025, 52, "Measles, Imported", 3), row("Texas", 2025, 52, "Measles, Indigenous", 700),
        row("Texas", 2025, 53, "Measles, Imported", 4), row("Texas", 2025, 53, "Measles, Indigenous", 762),   # week 53 is the year's last week
        row("Ohio", 2025, 53, "Measles, Imported", flag="-"), row("Ohio", 2025, 53, "Measles, Indigenous", 30),  # "-" means no reported cases
        row("Utah", 2025, 53, "Measles, Imported", flag="N"), row("Utah", 2025, 53, "Measles, Indigenous", 5),   # not reportable: no total
        row("Iowa", 2025, 53, "Measles, Indigenous", 9),                                                         # one label missing: no total
        row("U.S. Residents", 2025, 53, "Measles, Imported", 85, loc=False), row("U.S. Residents", 2025, 53, "Measles, Indigenous", 2000, loc=False),
        row("Texas", 2026, 46, "Measles, Imported", 1), row("Texas", 2026, 46, "Measles, Indigenous", 2),        # current year: left out
        row("Texas", 2024, 40, "Measles, Imported", 1), row("Texas", 2024, 40, "Measles, Indigenous", 2),        # year's data stop before week 52: left out
        row("Texas", 2025, 53, "Mpox", 77),
    ]
    df = S.parse_nndss_records(_json.dumps(rows).encode(), _dt.date(2026, 11, 25), ["Measles, Imported", "Measles, Indigenous"])
    got = {(r.name, r.year): r.value for r in df.itertuples(index=False)}
    assert got == {("Texas", 2025): 766.0, ("Ohio", 2025): 30.0}
    assert set(df["iso3"]) == {"USA"} and "week 53" in df.iloc[0]["detail"]
    ny = [row("NEW YORK", 2024, 52, "Mpox", 10), row("NEW YORK CITY", 2024, 52, "Mpox", 30), row("New York", 2025, 53, "Mpox", 5), row("TEXAS", 2024, 52, "Mpox", 2), row("Texas", 2025, 53, "Mpox", 3)]
    got = {(r.name, r.year): r.value for r in S.parse_nndss_records(_json.dumps(ny).encode(), _dt.date(2026, 11, 25), ["Mpox"]).itertuples(index=False)}
    assert got == {("New York", 2024): 40.0, ("Texas", 2024): 2.0, ("Texas", 2025): 3.0}   # 2025: the city's figure is missing, so no state figure
    one = S.parse_nndss_records(_json.dumps(rows).encode(), _dt.date(2026, 11, 25), ["Mpox"])
    assert [(r.name, r.value) for r in one.itertuples(index=False)] == [("Texas", 77.0)]

# ---------------------------------------------------------------- "declared over" (status_from_notice v2)
# The sentences below are WHO's own, from the notices named beside them.

NIGERIA = "On 7 December 2026, Nigeria declared the end of its imported BVD outbreak after 42 consecutive days without a new confirmed case."  # 2026-DON636
UGANDA = "On 28 July, the Ministry of Health of Uganda declared the end of the BVD outbreak in the country, following 42 days without a new confirmed locally transmitted case."  # 2026-DON614
BVD = "The outbreak of Bundibugyo virus disease (BVD) was first reported in May."   # how the notices introduce the abbreviation
KENYA_COUNTDOWN = "Kenya started its 42 days countdown on 12 November and will be declared free of Ebola on 23 December 2026 if no new case is recorded during that period."


def _status(title, text, day):
    ev, _ = _events([_rep_t("a", title, day, text)], today=dt.date.fromisoformat(day) + dt.timedelta(days=5))
    return ev[0]


def _rep_t(rid, title, day, text=""):
    return {**_rep(rid, "x", "", day, text), "title": title}


def test_one_country_ending_does_not_close_an_outbreak_that_continues_elsewhere():
    """2026-DON636: Nigeria's imported outbreak ended while transmission continued in the DR Congo."""
    drc = "Ebola disease - Democratic Republic of the Congo"
    e = _status(drc, f"{BVD} Transmission remains sustained. {NIGERIA} {KENYA_COUNTDOWN}", "2026-12-18")
    assert e["status"] == "reported" and e["status_quote"] is None and e["rank"]["active"]
    # the same with the notices that name every affected country in one event
    reps = [_rep_t("n", "Ebola disease - Democratic Republic of the Congo, Kenya and Nigeria", "2026-11-06", "The outbreak is ongoing."),
            _rep_t("m", drc, "2026-12-18", f"{BVD} {NIGERIA}")]
    ev, _ = _events(reps, today=dt.date(2026, 12, 24))
    assert len(ev) == 1 and ev[0]["status"] == "reported" and ev[0]["rank"]["active"]
    assert list(ev[0]["countries_over"]) == ["NGA"] and ev[0]["countries_over"]["NGA"]["quote"] == NIGERIA


def test_a_title_without_a_spaced_dash_is_still_read_for_status():
    """2026-DON636 is published as "...Bundibugyo virus- Democratic Republic of the Congo"."""
    e = _status("Ebola disease caused by Bundibugyo virus- Democratic Republic of the Congo", NIGERIA, "2026-12-18")
    assert e["status"] == "reported"


def test_an_ending_dated_without_a_year_is_read_in_the_notices_year():
    e = _status("Ebola disease - Kenya and Nigeria", BVD + " " + UGANDA.replace("Uganda", "Nigeria") + " The last case left care on 16 June 2026.", "2026-08-01")
    assert e["status"] == "reported" and list(e["countries_over"]) == ["NGA"] and E._dates(UGANDA, dt.date(2026, 8, 1)) == [dt.date(2026, 7, 28)]
    assert E._dates("On 30 December the outbreak ended.", dt.date(2026, 1, 5)) == [dt.date(2025, 12, 30)]
    assert E._dates("declared over on July 4, 2021.", dt.date(2026, 1, 5)) == [dt.date(2021, 7, 4)]


def test_an_event_closes_when_every_country_in_it_has_ended():
    reps = [_rep_t("a", "Marburg virus disease - Kenya and Nigeria", "2026-05-01", "Cases were reported."),
            _rep_t("b", "Marburg virus disease - Kenya", "2026-06-02", "On 2 June 2026, the Ministry of Health of Kenya declared the end of its first documented outbreak."),
            _rep_t("c", "Marburg virus disease - Nigeria", "2026-06-09", "On 8 June 2026, the Ministry of Health of Nigeria declared the end of the outbreak.")]
    partial, _ = _events(reps[:2], today=dt.date(2026, 6, 5))
    assert partial[0]["status"] == "reported" and list(partial[0]["countries_over"]) == ["KEN"]
    full, _ = _events(reps, today=dt.date(2026, 6, 12))
    assert full[0]["status"] == "declared_over" and full[0]["status_basis"] == "source-stated" and "Nigeria declared the end" in full[0]["status_quote"]
    # a later notice about one of them, without a new ending, opens the event again
    again, _ = _events(reps + [_rep_t("d", "Marburg virus disease - Kenya", "2026-07-01", "One new case was confirmed.")], today=dt.date(2026, 7, 3))
    assert again[0]["status"] == "reported" and list(again[0]["countries_over"]) == ["NGA"]


@pytest.mark.parametrize("title,day,text", [
    ("Marburg virus disease - Kenya", "2024-11-13", "The outbreak will only be declared over if no new infections arise during the 42-day countdown."),  # 2024-DON544
    ("Marburg virus disease - Kenya", "2024-11-01", "Enhanced surveillance must be maintained until the outbreak is declared over."),  # 2024-DON543
    ("Ebola disease - Kenya", "2025-02-21", "Should no additional cases be reported, the outbreak will be declared over in 42 days, that is two incubation periods."),  # 2025-DON556
    ("Ebola disease - Kenya", "2026-07-17", "The country has therefore begun the 42-day period of enhanced surveillance required before the end of the outbreak can be declared."),  # 2026-DON613
    ("Ebola disease - Kenya", "2026-07-17", "This is to detect any cases that were missed before the declaration of the end of the outbreak."),  # 2026-DON613
    ("Cholera - Kenya", "2023-02-24", "Prior to the current outbreak, there were cholera outbreaks in eight districts in three provinces during the first half of 2022, which were declared over."),  # 2023-DON443
    ("Hepatitis E - Kenya", "2022-01-17", "The last known outbreak of HEV in Kenya began in August 2016 and lasted for 17 months before the Ministry of Health declared the end of the outbreak in February 2018."),  # 2022-DON352
    ("Polio - Kenya", "2023-01-12", "The end of the outbreak was declared in August 2022, after the Outbreak Response Assessment (OBRA) was conducted from 2 July to 1 August 2022."),  # 2023-DON362
    ("Ebola disease - Kenya", "2022-08-25", "The last EVD outbreak in Kenya was in Equateur province and declared over on 4 July 2022."),  # 2022-DON404
])
def test_future_conditional_and_earlier_endings_do_not_close_an_event(title, day, text):
    assert _status(title, text, day)["status"] != "declared_over"


@pytest.mark.parametrize("text", [
    "On 1 December 2025, the Ministry of Health (MoH) of Kenya declared the end of the Ebola virus disease (EVD) outbreak which had been declared on 4 September 2025.",  # 2025-DON589
    "On 2 May 2025, the Ministry of Health of Kenya declared the end of the outbreak.",
    "A total of 572 contacts were followed up.On 1 December 2025, the Ministry of Health of Kenya declared the end of the outbreak.",  # as 2025-DON589, run together in the source
])
def test_a_real_ending_closes_a_single_country_event_and_is_quoted_in_full(text):
    e = _status("Ebola virus disease - Kenya", text, "2025-05-03" if "May" in text else "2025-12-01")
    assert e["status"] == "declared_over" and e["status_basis"] == "source-stated"
    assert e["status_quote"] in text and e["status_quote"].endswith(".") and not e["rank"]["active"]


def test_a_global_notice_never_closes_an_event_but_a_country_it_lists_as_ended_can():
    text = "Outbreaks were declared over in Kenya and Nigeria on 19 December 2023."
    g = E.Geocoder(PLACES, ALIASES, GAZ)
    assert _status("Dengue - Global situation", "Outbreaks were declared over in Kenya and Nigeria.", "2023-12-21")["status"] != "declared_over"
    assert sorted(E.endings_from_text("Outbreaks were declared over in Kenya and Nigeria.", ["KEN", "NGA"], g, "2023-12-21")) == ["KEN", "NGA"]
    assert E.endings_from_text(text, [], g, "2023-12-21") == {}   # a date after the list is not a country: left out
    assert E.endings_from_text("Outbreaks in 10 of 15 states were declared over in Nigeria.", ["NGA"], g, "2023-12-21") == {}


@pytest.mark.parametrize("text", [
    # an ending elsewhere, whatever the word order
    "On 7 December 2026, the Ministry of Health declared the end of the outbreak in Nigeria. Transmission in Ituri continues.",
    "Cases are linked to the outbreak that was declared over on 1 December 2026 in Nigeria.",
    "Kenya and Nigeria are at risk; the Ministry of Health declared the end of the outbreak.",
    # denials and plans
    "The outbreak has not been declared over.", "The outbreak has not yet been declared over and response activities continue.",
    "The outbreak may be declared over on 5 January 2027.", "The outbreak is expected to be declared over.", "The outbreak in Kenya, declared over on 28 January 2027.",
    # "over" as "more than"
    "Kenya has declared over 500 cholera cases.", "The Ministry of Health has declared over 5000 cases in 2026.", "In the outbreak there have been declared over 500 cases.",
    # part of a country
    "On 7 December 2026, the Ministry of Health declared the end of the outbreak in Equateur Province. Cases continue to be reported in North Kivu.",
    "The outbreak was declared over in Equateur Province on 7 December 2026, while transmission is ongoing in Ituri.",
    "The outbreak in Equateur Province was declared over on 7 December 2026.",
    # earlier outbreaks
    "This is the fifteenth outbreak in the country; the fourteenth outbreak was declared over in November 2026.", "The most recent outbreak was declared over on 14 November 2026.",
    "The new outbreak comes less than two months after the outbreak was declared over on 4 December 2026.", "The outbreak in the country was declared over on July 4, 2021.",
    "The outbreak in 2018-2020 was declared over after 3470 cases.",
    # started again
    "On 1 December 2026, the Ministry of Health declared the end of the outbreak. On 15 December 2026, a new confirmed case was reported and the outbreak is ongoing.",
    "On 1 December 2026, the Ministry of Health declared the end of the outbreak. On 15 December 2026, a new confirmed case was reported.",
    "Two days after the end of the outbreak was declared, a new case was confirmed.",
    "On 10 December 2026, the Ministry of Health of Kenya declared the end of the outbreak. Since then, five new cases have been confirmed.",
    "On 10 December 2026, the Ministry of Health of Kenya declared the end of the outbreak. Transmission continues in Nairobi.",
    "On 10 November 2026, the Ministry of Health of Kenya declared the end of the outbreak. On 15 December 2026, the Ministry of Health declared a new outbreak in Nairobi.",
    "The outbreak in Kenya was declared over on 4 December 2026, and on 15 December 2026 a new case was confirmed.",
    "On 10 December 2026, Kenya declared the end of the outbreak. On 15 December 2026, a confirmed case was reported in Nairobi.",
    # part of the country, of the outbreak or of the response, with the country named
    "On 7 December 2026, the Ministry of Health of Kenya declared the end of the outbreak in Nairobi County. Cases continue to be reported elsewhere.",
    "On 7 December 2026, the Ministry of Health of Kenya declared the end of the outbreak in northern Turkana.", "Kenya declared the end of the outbreak on 7 December 2026 in Nairobi County.",
    "The outbreak in three of the six affected counties of Kenya was declared over on 7 December 2026.", "Two of the five outbreaks in Kenya were declared over on 7 December 2026.",
    "On 7 December 2026, Kenya declared the end of the acute phase of the outbreak.", "On 7 December 2026, Kenya declared the end of the second wave of the outbreak.",
    "On 7 December 2026, the Ministry of Health of Kenya announced the end of the vaccination campaign launched in response to the outbreak.",
    # another country, not named as one
    "On 7 December 2026, Nigerian authorities declared the end of the outbreak.", "In Nigeria, all contacts completed follow-up. On 7 December 2026, the Ministry of Health declared the end of the outbreak.",
    # another disease
    "On 7 December 2026, Kenya declared the end of the Marburg virus disease outbreak.", "On 7 December 2026, Kenya declared the end of the cholera outbreak, freeing staff for the Ebola response.",
    # the end of something else
    "WHO declared the end of the public health emergency of international concern.", "The Government declared the end of the state of emergency caused by the outbreak.",
])
def test_unclear_or_unrelated_sentences_never_close_an_outbreak(text):
    """Wordings found by an independent review of the first version of this rule."""
    assert _status("Ebola disease - Kenya", text, "2026-12-18")["status"] != "declared_over", text


@pytest.mark.parametrize("text", [
    "On 10 December 2026, the Government of Kenya announced the end of the Ebola disease outbreak.",
    "The Ebola disease outbreak in Kenya was officially declared over on December 10, 2026.",
    "Kenya officially declared the end of the outbreak; surveillance will continue for 90 days.",
    "Ebola virus disease (EVD) was confirmed in May. On 10 December 2026, Kenya declared the end of the EVD outbreak. No new cases have been reported since then.",
])
def test_common_wordings_of_a_real_ending_are_read(text):
    assert _status("Ebola disease - Kenya", text, "2026-12-18")["status"] == "declared_over", text


def test_later_notices_about_other_or_many_countries_keep_an_event_open():
    end = "On 7 December 2026, Nigeria declared the end of the outbreak."
    a = _rep_t("a", "Ebola disease - Nigeria", "2026-12-08", end)
    # merged although its country could not be read from the title
    ev, _ = _events([a, _rep_t("b", "Ebola disease caused by Bundibugyo virus- Democratic Republic of the Congo", "2026-12-18", "The outbreak is ongoing.")], today=dt.date(2026, 12, 20))
    assert all(e["status"] != "declared_over" for e in ev if any(r["report_id"] == "b" for r in e["reports"]))
    ev, _ = _events([a, _rep_t("c", "Ebola disease: multi-country outbreak", "2026-12-18", "The outbreak is ongoing in several countries.")], today=dt.date(2026, 12, 20))
    assert all(e["status"] != "declared_over" for e in ev if any(r["report_id"] == "c" for r in e["reports"]))


K = "On 7 December 2026, Kenya declared the end of the outbreak."


@pytest.mark.parametrize("text", [
    # a state, or a place inside the country, is the one declaring
    "In Kenya, Nairobi County declared the end of its outbreak on 7 December 2026.", "On 7 December 2026, New Kenya declared the end of its outbreak.",
    "In Kenya, provincial health authorities in Turkana declared the end of the outbreak on 7 December 2026.", "Following importation from Kenya, Ugandan authorities declared the end of the outbreak on 7 December 2026.",
    # going on, said before the ending
    "The outbreak in Turkana is ongoing, with 40 new cases in the past week. " + K, "Transmission remains intense in Turkana. " + K, "On 15 December 2026, a new outbreak was declared in Turkana. " + K,
    # going on, said after it
    K + " Transmission continues in Turkana, which borders Nigeria.", K + " Cases continue to be reported, including among people not listed as contacts.",
    K + " On 15 December 2026, a flare-up was confirmed in Turkana.", K + " A resurgence was reported on 15 December 2026.", K + " On 15 December 2026, three people tested positive.",
    # part of it
    "Kenya declared the end of the Ebola outbreak in three of the six affected counties.", "Kenya declared the end of the Ebola outbreak in the capital.", "Kenya declared the end of the outbreak affecting Turkana County.",
    "Kenya declared the end of the outbreak across Turkana County.", "Kenya declared the end of the outbreak in poultry.", "Kenya declared the end of the first outbreak.",
])
def test_statements_about_a_part_and_outbreaks_that_go_on_never_close_an_event(text):
    assert _status("Ebola disease - Kenya", K, "2026-12-18")["status"] == "declared_over"
    assert _status("Ebola disease - Kenya", text, "2026-12-18")["status"] != "declared_over", text


def test_the_end_of_another_ebola_species_is_not_the_end_of_this_one():
    text = "On 7 December 2026, Kenya declared the end of the Sudan virus disease outbreak."
    assert _status("Ebola disease caused by Bundibugyo virus - Kenya", text, "2026-12-18")["status"] != "declared_over"
    assert _status("Sudan virus disease - Kenya", text, "2026-12-18")["status"] == "declared_over"


def test_one_country_of_a_list_can_go_on_and_any_later_wide_notice_opens_the_event():
    title = "Ebola disease - Kenya and Nigeria"
    for text in ("The outbreak was declared over in Kenya, while transmission continues in Nigeria.", "The outbreak was declared over in Kenya but remains active in Nigeria."):
        assert _status(title, text, "2026-12-18")["status"] != "declared_over"
    a = _rep_t("a", "Ebola disease - Kenya", "2026-12-02", "On 1 December 2026, Kenya declared the end of the outbreak.")
    for text in ("As of 17 December 2026, 40 new cases have been reported in Uganda and Kenya.", "Transmission continues.", "Cases continue to be reported in all countries listed."):
        ev, _ = _events([a, _rep_t("b", "Ebola disease: multi-country outbreak", "2026-12-18", text)], today=dt.date(2026, 12, 20))
        assert len(ev) > 1 or ev[0]["status"] != "declared_over", text


def test_an_undated_ending_repeated_elsewhere_does_not_close_a_reopened_country():
    ev, _ = _events([_rep_t("a", "Ebola disease - Kenya and Nigeria", "2026-12-08", "On 7 December 2026, Nigeria declared the end of the outbreak."), _rep_t("b", "Ebola disease - Nigeria", "2026-12-12", "One new case was confirmed."),
                     _rep_t("c", "Ebola disease - Kenya", "2026-12-18", "Nigeria declared the end of the outbreak. On 16 December 2026, Kenya declared the end of the outbreak.")], today=dt.date(2026, 12, 20))
    assert ev[0]["status"] != "declared_over" and list(ev[0]["countries_over"]) == ["KEN"]


def test_an_old_ending_repeated_later_does_not_close_a_country_that_was_opened_again():
    end = "On 7 December 2026, Nigeria declared the end of the outbreak."
    ev, _ = _events([_rep_t("a", "Ebola disease - Kenya and Nigeria", "2026-12-08", end), _rep_t("b", "Ebola disease - Nigeria", "2026-12-12", "One new case was confirmed."),
                     _rep_t("c", "Ebola disease - Kenya", "2026-12-18", f"{end} On 16 December 2026, Kenya declared the end of the outbreak.")], today=dt.date(2026, 12, 20))
    assert len(ev) == 1 and ev[0]["status"] == "reported" and list(ev[0]["countries_over"]) == ["KEN"]


def test_a_partly_closed_event_can_still_be_ongoing_and_long_quotes_show_the_statement():
    ev, _ = _events([_rep_t("a", "Ebola disease - Kenya and Nigeria", "2026-12-08", "x"), _rep_t("b", "Ebola disease - Nigeria", "2026-12-18", "On 7 December 2026, Nigeria declared the end of the outbreak. An ongoing outbreak in Kenya is reported.")], today=dt.date(2026, 12, 20))
    assert ev[0]["status"] in ("ongoing", "reported")
    long = "On 7 December 2026, " + "after a very long introduction, " * 20 + "Kenya declared the end of the outbreak."
    q = _status("Ebola disease - Kenya", long, "2026-12-18")["status_quote"]
    assert "declared the end of the outbreak" in q and len(q) < 340


def test_names_of_pathogens_do_not_name_countries():
    g = E.Geocoder({**PLACES, "SDN": {"name": "Sudan", "centroid": [0, 0]}}, ALIASES, GAZ)
    assert g.countries("Crimean-Congo haemorrhagic fever") == [] and g.countries("Ebola disease caused by Sudan ebolavirus, Sudan virus disease") == []
    assert g.countries("Cholera in Sudan and the Congo") == ["SDN", "COG"]

# ---------------------------------------------------------------- places in titles (title_place v2)
# Titles as WHO, CDC and ECDC published them. Before v2 none of these was placed.

WORLD = {k: {"iso3": k, "name": n, "centroid": [0, 0]} for k, n in {
    "IND": "India", "NGA": "Nigeria", "GIN": "Guinea", "GNB": "Guinea-Bissau", "TLS": "Timor Leste", "OMN": "Oman", "ARE": "United Arab Emirates",
    "SAU": "Saudi Arabia", "TZA": "Tanzania", "RWA": "Rwanda", "DEU": "Germany", "COD": "Democratic Republic of the Congo", "UGA": "Uganda",
    "KEN": "Kenya", "SSD": "South Sudan", "SDN": "Sudan", "ISR": "Israel", "PNG": "Papua New Guinea", "MRT": "Mauritania", "SEN": "Senegal",
    "ETH": "Ethiopia", "BOL": "Bolivia", "USA": "United States", "GBR": "United Kingdom", "CHN": "China", "MEX": "Mexico", "FRA": "France",
    "CPV": "Cabo Verde", "SYR": "Syria", "COL": "Colombia", "IRQ": "Iraq", "COG": "Republic of the Congo", "CUB": "Cuba", "VNM": "Vietnam"}.items()}


def _world_events(rows, ids=None, today=dt.date(2026, 12, 24)):
    """rows: (id, date, title[, country list of the feed])"""
    g = E.Geocoder(WORLD, core.load_yaml(core.CONFIG / "country_aliases.yaml"), {"admin1": {}, "cities": {}})
    reps = [{**_rep_t(r[0], r[2], r[1]), "countries_hint": r[3] if len(r) > 3 else None} for r in rows]
    reps, _ = E.normalize_reports(reps, E.DiseaseNormalizer(core.load_diseases()), g)
    return reps, E.group_events(reps, ids if ids is not None else {}, today)


@pytest.mark.parametrize("title,want", [
    ("Nipah virus infection-India", ["IND"]),
    ("Middle East respiratory syndrome coronavirus –Oman", ["OMN"]),
    ("Middle East respiratory syndrome coronavirus –United Arab Emirates", ["ARE"]),
    ("Middle East respiratory syndrome coronavirus-Kingdom of Saudi Arabia", ["SAU"]),
    ("Marburg Virus Disease–United Republic of Tanzania", ["TZA"]),
    ("Marburg virus disease– The Republic of Rwanda", ["RWA"]),
    ("Mpox clade Ia, Germany", ["DEU"]),
    ("Ebola disease caused by Bundibugyo virus, Democratic Republic of the Congo & Uganda", ["COD", "UGA"]),
    ("Ebola disease caused by Bundibugyo virus- Democratic Republic of the Congo, Kenya and Nigeria", ["COD", "KEN", "NGA"]),
    ("Level 2 - Yellow Fever in the Republic of South Sudan", ["SSD"]),
    ("Level 2 - Meningococcal Disease in the Democratic Republic of the Congo", ["COD"]),
    ("Circulating vaccine-derived poliovirus type 1- Israel", ["ISR"]),
    ("Rift Valley fever- Mauritania and Senegal", ["MRT", "SEN"]),
    ("Chapare haemorrhagic fever- the Plurinational State of Bolivia", ["BOL"]),
    ("Influenza A (H1N2) variant virus-United States of America", ["USA"]),
    ("Avian Influenza A(H9N2)- Viet Nam", ["VNM"]),
    ("Upsurge of respiratory illnesses among children-Northern China", ["CHN"]),
    ("Detection of circulating vaccine derived polio virus 2 (cVDPV2) in environmental samples– the United Kingdom of Great Britain and Northern Ireland and the United States of America", ["GBR", "USA"]),
    ("Cholera-Guinea-Bissau", ["GNB"]),
    ("Rabies- Timor-Leste", ["TLS"]),
    ("Sudan virus disease-Uganda", ["UGA"]),
    # already read correctly: must stay so
    ("Ebola disease caused by Sudan ebolavirus – Uganda", ["UGA"]),
    ("Crimean-Congo hemorrhagic fever - Iraq", ["IRQ"]),
    # no place, or a country that is not where the outbreak is
    ("Circulating vaccine-derived poliovirus", []),
    ("Avian Influenza A(H10N5) and Influenza A(H3N2) coinfection", []),
    ("Crimean-Congo haemorrhagic fever", []),
    ("Dengue - Global situation", []),
    ("Two cases of Middle East respiratory syndrome (MERS) in travellers returning to France from the Arabian Peninsula", []),
    ("Epidemiological update: Shigellosis and other gastrointestinal infections in travellers returning from Cabo Verde", []),
])
def test_the_place_in_a_title_is_read_however_the_dash_is_written(title, want):
    reps, _ = _world_events([("a", "2026-12-01", title)])
    assert reps[0]["countries"] == want


def test_notices_are_not_filed_under_another_country():
    """UAE and Oman MERS notices were shown under Saudi Arabia, Tanzania's Marburg under Rwanda, Israel's polio under Papua New Guinea."""
    _, ev = _world_events([
        ("uae", "2026-07-24", "Middle East respiratory syndrome coronavirus –United Arab Emirates"), ("sau", "2026-08-29", "Middle East respiratory syndrome coronavirus - Saudi Arabia"),
        ("rwa", "2026-09-30", "Marburg virus disease - Rwanda"), ("tza", "2026-10-14", "Marburg virus disease– United Republic of Tanzania"),
        ("png", "2026-05-20", "Circulating vaccine-derived poliovirus type 2 - Papua New Guinea"), ("isr", "2026-08-20", "Circulating vaccine-derived poliovirus type 1- Israel")])
    assert sorted((e["countries"], [r["report_id"] for r in e["reports"]]) for e in ev) == sorted(
        [(["ARE"], ["uae"]), (["SAU"], ["sau"]), (["RWA"], ["rwa"]), (["TZA"], ["tza"]), (["PNG"], ["png"]), (["ISR"], ["isr"])])


def test_a_global_notice_never_joins_a_single_country_event():
    many = ", ".join(WORLD[k]["name"] for k in list(WORLD)[:14])
    _, ev = _world_events([("g1", "2026-09-23", "Level 2 - Global Polio", many), ("syr", "2026-11-23", "Circulating vaccine-derived poliovirus type 1 – Syrian Arab Republic"),
                           ("g2", "2026-12-09", "Level 2 - Global Polio", many), ("yg", "2026-06-24", "Yellow fever - Global"), ("yc", "2026-10-16", "Level 2 - Yellow Fever in Colombia"),
                           ("om", "2026-08-23", "Oropouche virus disease - Region of the Americas"), ("oc", "2026-06-11", "Oropouche virus disease - Cuba")])
    by = {tuple(r["report_id"] for r in e["reports"]): e for e in ev}
    assert set(by) == {("g1", "g2"), ("syr",), ("yg",), ("yc",), ("om",), ("oc",)}
    assert by[("syr",)]["last_report"] == "2026-11-23" and by[("g1", "g2")]["countries"] == []


def test_a_multi_country_notice_joins_only_an_event_with_several_countries():
    multi = ("m", "2026-10-19", "Ebola disease: Multi-country outbreak 2026")
    _, one = _world_events([("a", "2026-10-01", "Ebola disease - Uganda"), multi])
    _, two = _world_events([("a", "2026-10-01", "Ebola disease - Democratic Republic of the Congo and Uganda"), multi])
    assert len(one) == 2 and len(two) == 1 and two[0]["countries"] == ["COD", "UGA"]


def test_when_an_event_is_split_ids_name_the_right_country_and_old_addresses_still_lead_on():
    ids = {"uae": "mers-sau-202608-17494c", "sau": "mers-sau-202608-17494c", "g1": "polio-afg-202609-7d9d7f", "syr": "polio-afg-202609-7d9d7f", "nga": "diphtheria-multi-202604-5d6651",
           "x": "ebola-multi-202605-aaaaaa", "__superseded__": {"polio-old-202501-111111": "polio-afg-202609-7d9d7f"}}
    many = ", ".join(WORLD[k]["name"] for k in list(WORLD)[:14])
    rows = [("uae", "2026-07-24", "Middle East respiratory syndrome coronavirus –United Arab Emirates"), ("sau", "2026-08-29", "Middle East respiratory syndrome coronavirus - Saudi Arabia"),
            ("g1", "2026-09-23", "Level 2 - Global Polio", many), ("syr", "2026-11-23", "Circulating vaccine-derived poliovirus type 1 – Syrian Arab Republic"),
            ("nga", "2026-04-27", "Diphtheria-Nigeria")]
    _, ev = _world_events(rows, ids)
    by = {e["reports"][0]["report_id"]: e for e in ev}
    assert by["sau"]["event_id"] == "mers-sau-202608-17494c"   # the country the id names keeps it
    assert by["uae"]["event_id"].startswith("mers-are-202607-") and by["syr"]["event_id"].startswith("polio-syr-202611-")
    assert by["g1"]["event_id"].startswith("polio-multi-202609-") and by["nga"]["event_id"].startswith("diphtheria-nga-202604-")
    # the old address goes to the event the page was about, and an address retired before that follows it
    assert by["syr"]["supersedes"] == ["polio-afg-202609-7d9d7f", "polio-old-202501-111111"] and by["nga"]["supersedes"] == ["diphtheria-multi-202604-5d6651"]
    first = {e["event_id"] for e in ev}
    _, again = _world_events(rows, ids)
    assert {e["event_id"] for e in again} == first   # and nothing moves on the next run


# ---------------------------------------------------------------- reporting lag v2

def _history(series, snaps):
    """series: {series_id: {period: [value per snapshot, None when not yet reported]}}; only changes are stored."""
    rows = []
    for sid, per in series.items():
        for p, vals in per.items():
            last = None
            for s, v in zip(snaps, vals):
                if v is not None and v != last:
                    rows.append({"series_id": sid, "period": p, "snapshot_id": s, "value": float(v)})
                    last = v
    return pd.DataFrame(rows)


def _weeks_back(end, n):
    d = dt.date.fromisoformat(end)
    return [(d - dt.timedelta(weeks=i)).isoformat() for i in range(n)]


def test_corrections_to_old_data_do_not_hide_recent_weeks():
    """COVID-19 and influenza were shown 12 weeks behind because years-old values were being corrected."""
    snaps = {f"2026{d}": dt.date(2026, int(d[:2]), int(d[2:])) for d in ("1110", "1117", "1124", "1201", "1208", "1215")}
    wk = _weeks_back("2026-11-02", 200)
    series = {f"x.y.cases.c.s.W.A{chr(65 + i)}A": {p: [100] * 6 for p in wk[:60]} | {p: [50, 50, 90, 90, 90, 90] for p in wk[150:]} for i in range(20)}
    est = S.estimate_lag(_history(series, list(snaps)), "W", 2, snaps)
    assert est["lag_periods"] == 2 and est["basis"] == "estimated-from-revisions"


def test_recent_weeks_that_still_grow_are_marked_incomplete_and_the_age_is_counted_from_the_newest_period():
    snaps = {f"2026{d}": dt.date(2026, int(d[:2]), int(d[2:])) for d in ("1110", "1117", "1124", "1201", "1208", "1215")}
    # the source publishes about three weeks late: its newest period at the first snapshot is 19 October
    wk = _weeks_back("2026-10-19", 30)
    grow = {0: [40, 70, 90, 100, 100, 100], 1: [60, 80, 95, 100, 100, 100], 2: [80, 90, 100, 100, 100, 100], 3: [90, 95, 100, 100, 100, 100]}
    series = {f"x.y.cases.c.s.W.A{chr(65 + i)}A": {p: grow.get(a, [100] * 6) for a, p in enumerate(wk)} for i in range(20)}
    est = S.estimate_lag(_history(series, list(snaps)), "W", 2, snaps)
    assert est["lag_periods"] == 3   # ages 0 to 2 still moved by 5% or more; the three weeks of publishing delay are not added


def test_lag_keeps_the_default_until_there_is_enough_follow_up():
    snaps = {"20261210": dt.date(2026, 12, 10), "20261215": dt.date(2026, 12, 15)}
    h = _history({"x.y.cases.c.s.W.AAA": {p: [1, 5] for p in _weeks_back("2026-12-07", 40)}}, list(snaps))
    est = S.estimate_lag(h, "W", 2, snaps)
    assert est["lag_periods"] == 2 and est["basis"] == "configured-default"


# ---------------------------------------------------------------- changes shown in the weekly briefing

def test_a_change_keeps_the_sources_own_previous_value():
    from uo import signals
    tr = signals.trend_summary(["2026-01-05", "2026-01-12"], [3064739.0, 10267077.0], "W", "2026-02-01")
    assert tr["prev_value"] == 3064739.0 and tr["change_pct"] == 235.0


def test_the_briefing_lists_only_changes_the_source_published_that_week():
    from uo.publish import weekly_movers
    base = {"disease": "d", "iso3": "AAA", "value": 500.0, "prev_value": 100.0, "change_pct": 400.0, "abs_change": 400.0, "prev_period": "2026-11-23"}
    movers = [{**base, "skey": "a.W", "period": "2026-11-30", "period_type": "W"}, {**base, "skey": "b.W", "period": "2026-11-30", "period_type": "W"},
              {**base, "skey": "c.Y", "period": "2024-01-01", "prev_period": "2023-01-01", "period_type": "Y"}]
    hist = pd.DataFrame([{"series_id": "a.W.AAA", "period": "2026-11-30", "snapshot_id": "20261222T120000Z", "value": 500.0}, {"series_id": "b.W.AAA", "period": "2026-11-30", "snapshot_id": "20261210T120000Z", "value": 500.0},
                         {"series_id": "c.Y.AAA", "period": "2024-01-01", "snapshot_id": "20261222T120000Z", "value": 500.0}])
    assert [m["skey"] for m in weekly_movers(movers, hist, "2026-12-17")] == ["a.W"]


# ---------------------------------------------------------------- mpox: half the countries report once a month

def test_mpox_also_has_monthly_totals_so_monthly_reporters_do_not_make_a_weekly_spike():
    from uo.connectors import parse_who_mpox
    ds = {"id": "who_mpox_daily", "source_id": "who_mpox", "disease": "mpox"}
    def row(iso3, day, n): return {"ISO3": iso3, "DATE": day, "NEW_CONF_CASES": n, "NEW_PROB_CASES": None, "NEW_CONF_DEATHS": 0}
    vals = [row("WKL", (dt.date(2026, 8, 3) + dt.timedelta(weeks=i)).isoformat(), 10) for i in range(14)] + [row("MTH", d, 40) for d in ("2026-08-12", "2026-09-16", "2026-10-14")]
    df = parse_who_mpox(ds, json.dumps({"value": vals}).encode(), "f", {})
    m = df[(df["period_type"] == "M") & (df["metric"] == "cases")]
    assert m.groupby("period")["value"].sum().to_dict() == {"2026-08-01": 90.0, "2026-09-01": 80.0, "2026-10-01": 80.0, "2026-11-01": 10.0}
    assert set(df["period_type"]) == {"W", "M"} and m["raw_record_ref"].str.contains("DATE in").all()
    d = next(x for x in core.load_diseases()["diseases"] if x["id"] == "mpox")
    assert d["default_series"]["period_type"] == "M"


# ---------------------------------------------------------------- checks of what the site is about to say (uo.checks)

def _closing(n1, n2, history=None, reviews=()):
    from uo import checks
    ev, _ = _events([_rep_t("a", "Ebola disease - Kenya", "2026-11-20", f"A total of {n1} confirmed cases were reported."),
                     _rep_t("b", "Ebola disease - Kenya", "2026-12-08", f"A total of {n2} confirmed cases were reported. On 7 December 2026, Kenya declared the end of the outbreak.")], today=dt.date(2026, 12, 10))
    assert ev[0]["status"] == "declared_over"
    reviews = [{"event_id": ev[0]["event_id"], "status": "declared_over", **r} for r in reviews]
    held, problems = checks.hold_doubtful_closures(ev, {ev[0]["event_id"]: history} if history else {}, reviews)
    return ev[0], held, problems


def test_an_ending_is_held_while_cases_are_still_rising_until_a_person_decides():
    e, held, _ = _closing(12550, 13392, [{"snapshot_id": "s", "status": "ongoing"}])
    assert e["status"] == "ongoing" and e["rank"]["active"] and "ending-held-for-review" in e["quality_flags"] and "12,550 to 13,392" in held[0]
    e, held, _ = _closing(66, 66)
    assert e["status"] == "declared_over" and held == []
    e, held, _ = _closing(100, 200, reviews=[{"action": "approve", "reviewed": "2026-12-10"}])
    assert e["status"] == "declared_over" and held == [] and e["review"]["action"] == "approved"
    e, held, _ = _closing(66, 66, reviews=[{"action": "reject"}])
    assert e["status"] == "reported" and held == []
    e, held, _ = _closing(100, 200, [{"snapshot_id": "s", "status": "declared_over"}])
    assert e["status"] == "declared_over" and held == []   # closed before: a review reopens it, a check does not


def test_status_reviews_that_match_nothing_are_reported():
    from uo import checks
    _, problems = checks.hold_doubtful_closures([], {}, [{"event_id": "x", "status": "declared_over", "action": "approve"}, {"event_id": "y", "action": "maybe"}])
    assert len(problems) == 2
    assert (core.load_yaml(core.CONFIG / "status_reviews.yaml")["reviews"] or []) == []


def test_events_whose_place_does_not_add_up_are_reported():
    from uo import checks
    reps, ev = _world_events([("a", "2026-12-01", "Cholera - Haiti and Kenya"), ("b", "2026-12-02", "Two cases of measles in travellers returning to France")])
    assert checks.inconsistent_events(ev) == [] and checks.unplaced_titles(reps) == []
    ev[0]["countries"].append("FRA")
    ev[1]["event_id"] = "measles-deu-202612-aaaaaa"
    assert len(checks.inconsistent_events(ev)) == 2
    odd, _ = _world_events([("c", "2026-12-02", "Kenya reports measles")])
    assert checks.unplaced_titles(odd) == ["c: “Kenya reports measles” names KEN"]


def test_a_headline_far_behind_the_newest_well_reported_period_is_reported():
    from uo import checks
    n = {"2026-09-07": 58, "2026-11-23": 61, "2026-11-30": 59, "2026-12-07": 20}
    well = checks.newest_well_reported(n, 63)
    assert well == "2026-11-30" and checks.headline_behind(well, "2026-09-07", "W") == 12   # COVID-19 on 24 December 2026
    assert checks.headline_behind(well, "2026-11-16", "W") == 0 and checks.headline_behind(None, "2026-11-16", "W") == 0


def _what(*texts, title="Measles - Kenya"):
    ev, _ = _events([_rep_t(f"r{i}", title, f"2026-12-{10 + i:02d}", t) for i, t in enumerate(texts)], today=dt.date(2026, 12, 24))
    return ev[0]["what"] and ev[0]["what"]["quote"]


def test_what_happened_is_one_unchanged_sentence_about_the_outbreak():
    lead = "On 5 December 2026, the Ministry of Health of Kenya notified WHO of 12 confirmed cases of measles."
    assert _what("Situation at a glance. " + lead + " Two people died.") == lead
    # the newest notice that has such a sentence wins, and an older one is used when the newest has none
    newer = "As of 11 December 2026, 40 confirmed cases have been reported in Kenya."
    assert _what(lead, newer) == newer
    assert _what(lead, "WHO advises routine vaccination for travellers.") == lead
    may = "On 5 May 2026, the Ministry of Health of Kenya notified WHO of 12 confirmed cases of measles."
    assert _what(may) == may
    for title, text in (("Yellow fever - Kenya", "The Ministry of Health has reported cases of yellow fever in Nairobi, where vaccine was previously not recommended."),
                        ("Malaria - Kenya", "Increased cases of malaria have been reported in areas of Kenya that were previously considered no-risk."),
                        ("Avian Influenza A(H5N1) - Kenya", "On 4 November 2026, Kenya notified WHO of three laboratory-confirmed human infections with influenza A(H5) virus.")):
        assert _what(text, title=title) == text


@pytest.mark.parametrize("text", [
    "WHO advises routine vaccination for travellers to all areas.",
    "In 2019, an outbreak in the same district caused 3470 confirmed cases of measles.",   # an earlier outbreak
    "Officials reported " + "many different things about the measles outbreak, " * 9 + "in Kenya.",   # too long: never cut
    "On 5 December 2026, the Ministry of Health of Kenya declared the end of the measles outbreak.",
    "On 5 December 2026, 14 confirmed cases of cholera were reported in Kenya.",   # another disease
    "On 5 December 2026, 14 confirmed cases of measles were reported in Nigeria.",   # another country
    "During the same period, 300 confirmed cases of measles were reported in Kenya.",   # which period?
    # sentences chosen from real notices of December 2026 by a first version of the rule
    "The public is informed through the Disease Outbreak News (DON) web page and emergency situation reports.",
    "Chinese authorities state that no epidemiological link among the three cases has been identified thus far.",
    "The authorities also reported that no biosecurity incidents had occurred in the laboratory, contrary to reports in the media, and that there were no further case of severe pneumonia linked to this case.",
    "While the epidemiology and burden of these diseases vary by location, recent increases in their transmission have been reported in several WHO Regions, including in previously unaffected areas.",
    ""])
def test_what_happened_says_nothing_rather_than_something_wrong(text):
    assert _what(text) is None


# ---------------------------------------------------------------- found by the independent review of 24 December 2026

def test_a_renamed_event_keeps_its_history_and_is_not_judged_again():
    from uo import checks
    reps = [_rep_t("a", "Ebola disease-Kenya", "2026-05-20", "A total of 100 confirmed cases were reported."),
            _rep_t("b", "Ebola disease-Kenya", "2026-06-08", "A total of 200 confirmed cases were reported. On 7 June 2026, Kenya declared the end of the outbreak.")]
    old = "ebola-multi-202605-aaaaaa"
    history = {old: [{"snapshot_id": "20260609T000000Z", "status": "declared_over"}]}
    ev, _ = _events(reps, {"a": old, "b": old}, today=dt.date(2026, 12, 24))
    assert ev[0]["event_id"].startswith("ebola-ken-") and ev[0]["supersedes"] == [old]
    E.carry_history(ev, history)
    held, _ = checks.hold_doubtful_closures(ev, history, [])
    assert held == [] and ev[0]["status"] == "declared_over" and history[ev[0]["event_id"]] == history[old]
    # with no history at all it is held, and shown as an old event rather than a current one
    ev, _ = _events(reps, {}, today=dt.date(2026, 12, 24))
    held, _ = checks.hold_doubtful_closures(ev, {}, [])
    assert len(held) == 1 and (ev[0]["status"], ev[0]["status_basis"]) == ("no_recent_update", "recency-indicator")


@pytest.mark.parametrize("text", ["reviews: [ebola-x]", "reviews: [null]", "reviews: [{event_id: [a], status: declared_over, action: approve}]", "- a", "reviews: {a: 1}", "reviews: [", "x: 1"])
def test_a_mistake_in_the_reviews_file_is_reported_and_stops_nothing(tmp_path, text):
    from uo import checks
    f = tmp_path / "r.yaml"
    f.write_text(text)
    reviews, unreadable = checks.read_status_reviews(f)
    _, problems = checks.hold_doubtful_closures([], {}, reviews)
    assert len(unreadable + problems) == 1
    assert checks.read_status_reviews(core.CONFIG / "status_reviews.yaml") == ([], [])


def test_an_approval_does_not_cover_a_later_ending():
    e, held, problems = _closing(100, 200, reviews=[{"action": "approve", "reviewed": "2026-11-01"}])
    assert e["status"] == "reported" and len(held) == 1 and len(problems) == 1


@pytest.mark.parametrize("title", ["Dengue - South-East Asia", "Dengue - Asia", "Dengue - Western Pacific", "Dengue - Latin America", "Dengue - several countries", "Dengue: Eastern Mediterranean situation"])
def test_a_regional_notice_never_joins_the_event_of_one_country(title):
    ev, _ = _events([_rep_t("a", "Dengue - Kenya", "2026-12-01"), _rep_t("b", title, "2026-12-10")], today=dt.date(2026, 12, 24))
    assert sorted(len(e["reports"]) for e in ev) == [1, 1]


def test_the_middle_east_in_a_disease_name_is_not_a_region():
    assert not E.WIDE_TITLE_RX.search("Middle East respiratory syndrome coronavirus") and E.WIDE_TITLE_RX.search("Cholera - Middle East")


def test_one_worldwide_notice_does_not_keep_the_others_apart():
    ev, _ = _events([_rep_t("a", "Ebola disease - Nigeria and Kenya", "2026-12-01"), _rep_t("g", "Ebola disease - Global update", "2026-12-03"),
                     _rep_t("b", "Ebola disease: Multi-country outbreak 2026", "2026-12-05")], today=dt.date(2026, 12, 24))
    assert sorted([r["report_id"] for r in e["reports"]] for e in ev) == [["a", "b"], ["g"]]


@pytest.mark.parametrize("title,want", [("Mpox clade I in a person with travel to Uganda, Germany", []), ("Lassa fever, Kenya, ex-Nigeria", []), ("Lassa fever - Kenya (ex-Nigeria)", ["KEN"]),
                                        ("Measles in Travelers Returning from Kenya", [])])
def test_a_travellers_country_is_not_where_the_outbreak_is(title, want):
    assert _events([_rep_t("a", title, "2026-12-01")], today=dt.date(2026, 12, 24))[0][0]["countries"] == want


def test_a_series_added_by_this_site_is_not_news_from_the_source():
    from uo.publish import weekly_movers
    m = {"disease": "x", "iso3": "AAA", "value": 500.0, "prev_value": 100.0, "change_pct": 400.0, "abs_change": 400.0, "period": "2026-11-01", "prev_period": "2026-10-01", "period_type": "M", "skey": "x.y.cases.M"}
    row = lambda s, snap: {"series_id": s, "period": "2026-11-01", "snapshot_id": snap, "value": 500.0}
    old, new = row("x.y.cases.W.AAA", "20261101T000000Z"), row("x.y.cases.M.AAA", "20261224T000000Z")
    assert weekly_movers([m], pd.DataFrame([old, new]), "2026-12-17") == []
    assert len(weekly_movers([m], pd.DataFrame([old, row("x.y.cases.M.AAA", "20261110T000000Z"), new]), "2026-12-17")) == 1


# ----------------------------------------------------------------------------- found by the data review of December 2026

def _flu(code, week, system, det, spec=100, **kw):
    return {"COUNTRY_CODE": code, "ISO_WEEKSTARTDATE": week, "ORIGIN_SOURCE": system, "SPEC_PROCESSED_NB": spec, "INF_A": None, "INF_B": None, "INF_ALL": det, **kw}


class _Raw:
    def __init__(self, rows):
        self.content, self.fetch_id = json.dumps({"value": rows}).encode(), "f1"


def test_a_country_reported_in_parts_is_added_up_only_when_every_part_reported():
    uk = ["X09", "X10", "X11", "X12"]
    rows = [_flu(c, "2026-11-16", "SENTINEL", n) for c, n in zip(uk, (1, 2, 3, 4))]
    rows += [_flu(c, "2026-11-23", "SENTINEL", 5) for c in uk[:3]]               # one nation is late
    rows += [_flu("FRA", "2026-11-16", "SENTINEL", 7), _flu("Q99", "2026-11-16", "SENTINEL", 1)]
    ref = {"iso3_set": {"GBR", "FRA"}}
    df = C.parse_dataset(DS(connector="flunet"), [_Raw(rows)], ref)
    gbr = df[(df["iso3"] == "GBR") & (df["metric"] == "detections") & (df["surveillance_system"] == "sentinel")]
    assert gbr["value"].tolist() == [10.0] and gbr["period"].tolist() == ["2026-11-16"]
    assert gbr["origin_type"].tolist() == ["site-derived"] and gbr["raw_record_ref"].iloc[0].count("COUNTRY_CODE=X") == 4
    assert set(df["iso3"]) == {"GBR", "FRA"} and df.attrs["left_out"] == {"Q99": 2}
    # a row for the country itself wins, so nothing is counted twice
    df = C.parse_dataset(DS(connector="flunet"), [_Raw([*rows, _flu("GBR", "2026-11-16", "SENTINEL", 99)])], ref)
    assert df[(df["iso3"] == "GBR") & (df["metric"] == "detections") & (df["surveillance_system"] == "sentinel")]["value"].tolist() == [99.0]


def test_a_blank_total_beside_detections_by_type_is_not_read_as_zero():
    df = C.parse_flunet(DS(), json.dumps({"value": [_flu("BTN", "2026-11-16", "SENTINEL", None, INF_A=40), _flu("BTN", "2026-11-23", "SENTINEL", None)]}).encode(), "f1", REF)
    d = df[df["metric"] == "detections"]
    assert d["period"].tolist() == ["2026-11-23"] and d["value"].tolist() == [0.0]


@pytest.mark.parametrize("text,value", [
    ("COVID-19 cases have risen; 412 confirmed cases", 412), ("COVID‑19 cases rose", None), ("H5N1 cases were found", None),
    ("by the end of 2025 112 confirmed cases", 112), ("4.5 cases per 100 000", None), ("between 10-12 cases", None), ("10–12 cases", None),
    ("In 2025 cases rose", None), ("a total of 2025 cases", 2025), ("(19 cases)", 19), ("13 392 confirmed cases", 13392),
    ("resulting in 2012 confirmed cases", 2012), ("poliovirus type 2 cases", None), ("clade 1 cases", None), ("12 cases per 100 000", None), ("By 2025 cases rose", None)])
def test_disease_names_years_and_decimals_are_not_counts(text, value):
    assert (E.extract_counts(text).get("cases") or {}).get("value") == value


@pytest.mark.parametrize("text", ["124 cases—12 deaths", "124 cases/12 deaths", "124 cases,12 deaths", "124 cases, including 12 deaths", "124 cases (12 deaths)"])
def test_deaths_right_after_cases_are_read(text):
    c = E.extract_counts(text)
    assert (c["cases"]["value"], c["deaths"]["value"]) == (124, 12)
    assert E.extract_counts("resulted in 2000 deaths")["deaths"]["value"] == 2000


def test_the_total_of_a_country_in_parts_is_what_its_parts_reported():
    uk, ref = ["X09", "X10", "X11", "X12"], {"iso3_set": {"GBR"}}

    def total(rows):
        df = C.parse_dataset({**DS(connector="flunet"), "id": "who_flunet_weekly"}, [_Raw(rows)], ref)
        df = pd.concat([df, T.derive_flu_all_systems(df)], ignore_index=True)
        d = df[(df["metric"] == "detections") & (df["surveillance_system"] == "all_reported")]
        assert not d.duplicated(["iso3", "period"]).any()
        return d["value"].tolist(), df.attrs, C.parse_dataset({**DS(connector="flunet"), "id": "who_flunet_weekly"}, [_Raw(rows)], ref).attrs["late_parts"]
    w = "2026-11-16"
    non = [_flu(c, w, "NONSENTINEL", 100) for c in uk]
    assert total([*non, _flu("X09", w, "SENTINEL", 500)])[0] == [900.0]                                     # one nation uses a second system
    assert total([_flu("X09", w, "NONSENTINEL", 1), *[_flu(c, w, "SENTINEL", 10) for c in uk[1:]]])[0] == [31.0]    # different systems
    assert total(non[:3])[0] == []                                                                          # a nation is missing
    late = [_flu(c, d, "SENTINEL", 1) for d in _weeks(8, "2026-09-07") for c in uk[:3]]
    assert "X12" in total([_flu(c, "2026-08-31", "SENTINEL", 1) for c in uk] + late)[2][0]


def test_unusual_changes_in_a_file_are_reported():
    base = pd.concat([_frame([100.0] * 30, iso3=c) for c in ("KEN", "FRA", "BDI", "COD")], ignore_index=True)
    today = dt.date(2026, 8, 10)
    assert T.doubtful_changes(base, base, today) == []
    assert "no longer in the file: COD" in T.doubtful_changes(base[base["iso3"] != "COD"], base, today)[0]
    assert "went back" in T.doubtful_changes(base[base["period"] < "2026-05-01"], base, today)[0]
    assert "1000 times" in T.doubtful_changes(base.assign(value=base["value"] * 1000), base, today)[0]
    shifted = base.assign(period=[(dt.date.fromisoformat(p) + dt.timedelta(days=2)).isoformat() for p in base["period"]])
    assert "Monday" in T.doubtful_changes(shifted, None, today)[0]


def test_a_new_year_with_few_countries_does_not_replace_the_last_full_one():
    n = {f"{y}-01-01": 60 for y in range(2015, 2025)}
    assert S.thin_years({**n, "2025-01-01": 5}, "2025-01-01") == 1 and S.thin_years(n, "2024-01-01") == 0
    # the cholera series as reported: thin years that are simply how the source is
    chol = {f"{y}-01-01": v for y, v in zip(range(2011, 2025), (58, 48, 47, 42, 42, 38, 34, 34, 31, 27, 35, 44, 45, 60))}
    assert all(S.thin_years({p: v for p, v in chol.items() if p <= f"{y}-01-01"}, f"{y}-01-01") == 0 for y in range(2016, 2025))


def test_one_country_that_goes_on_reporting_does_not_make_a_source_look_alive():
    from uo import publish
    weeks = _weeks(60)
    n = pd.Series([60] * 50 + [1] * 10, index=weeks)
    assert publish.widely_reported(n, "W") == weeks[49]
    assert publish.widely_reported(pd.Series([60] * 60, index=weeks), "W") == weeks[59]


def test_parts_of_a_disease_are_not_compared_with_its_total():
    a, b, c = (_frame([v], iso3="COD").assign(dataset_id=d, surveillance_system="s", series_id=d) for d, v in (("total", 100.0), ("total2", 100.0), ("wild", 6.0)))
    df = pd.concat([a, b, c], ignore_index=True)
    assert T.reconcile(df)["disagree"].any() and not T.reconcile(df, leave_out={"wild"})["disagree"].any()


def test_corrections_below_zero_are_not_activity():
    w = _weeks(40)
    assert S.trend_summary(w[:2], [100, -50], "W", "2099-01-01")["change_pct"] is None
    vals = [100.0] * 38 + [-50.0, 400.0]
    assert [f["status"] for f in S.compute_flags(w, vals, "W", "2099-01-01", False)] == ["suppressed-possible-batch-reporting"]


def test_world_totals_are_compared_among_places_that_reported_both():
    from uo import publish
    dd = pd.DataFrame([(c, "a", 10.0) for c in "ABCDEF"] + [(c, "b", 20.0) for c in "ABCDEF"] + [("G", "b", 1.0)], columns=["iso3", "period", "value"])
    r = publish.same_places(dd, "b", "a", "previous")
    assert (r["value"], r["other_value"], r["n"]) == (120, 60, 6)
    r = publish.same_places(pd.concat([dd, pd.DataFrame([("H", "b", 500.0)], columns=dd.columns)]), "b", "a", "previous")
    assert (r["value"], r["n"], r["share"]) == (120, 6, 0.1932)      # a small share is stated, not hidden


def test_a_flag_is_new_once_and_a_change_of_method_makes_none_new(tmp_path, monkeypatch):
    from uo import publish
    monkeypatch.setattr(publish, "STATE", tmp_path)
    f = lambda i: {"series_id": i, "period": "2026-11-09"}  # noqa: E731
    d = dt.date(2026, 12, 20)
    assert publish.newly_flagged([f("a")], d, "2026-12-13") == []                       # first run: nothing is known to be new
    assert [x["series_id"] for x in publish.newly_flagged([f("a"), f("b")], d, "2026-12-13")] == ["b"]
    assert publish.newly_flagged([f("a"), f("b")], d + dt.timedelta(days=9), "2026-12-22") == []
    assert publish.newly_flagged([f("a")], d, "2026-12-13") == []
    assert [x["series_id"] for x in publish.newly_flagged([f("a"), f("b")], d, "2026-12-13")] == ["b"]   # dropped out for a day
    monkeypatch.setitem(publish.signals.FLAG_PARAMS, "k", 4.0)
    assert publish.newly_flagged([f("a"), f("c")], d, "2026-12-13") == []


def test_a_rejected_file_does_not_replace_the_record_of_the_last_good_one():
    src = (core.ROOT / "pipeline" / "uo" / "build.py").read_text(encoding="utf-8")
    body = src[src.index("# ---- time series"):src.index("# ---- revision history")]
    assert body.index("validate_dataset") < body.index("_save_fetches(dsid, fetches)")


# ----------------------------------------------------------------------------- weekly cholera, recent reports, printed totals

def _ms(day: str) -> int:
    return int(dt.datetime.fromisoformat(day + "T00:00:00+00:00").timestamp() * 1000)


def _cholera_ds():
    return next(d for d in core.load_datasets() if d["id"] == "who_cholera_weekly")


def test_weekly_cholera_uses_the_date_and_leaves_blanks_out():
    rows = [{"iso_3_code": "MOZ", "date_wk": _ms("2026-03-23"), "cases": 10, "deaths": 1, "epiwk": 12},
            {"iso_3_code": "MOZ", "date_wk": _ms("2024-10-27"), "cases": 5, "deaths": None, "epiwk": 44},   # a Sunday
            {"iso_3_code": "MOZ", "date_wk": _ms("2024-07-06"), "cases": None, "deaths": 0, "epiwk": 27}]   # a Saturday
    df = C.parse_who_cholera_awd(_cholera_ds(), json.dumps({"features": [{"attributes": r} for r in rows]}).encode(), "f", {})
    got = {(r.period, r.metric): r.value for r in df.itertuples()}
    assert got == {("2026-03-23", "cases"): 10, ("2026-03-23", "deaths"): 1, ("2024-10-28", "cases"): 5, ("2024-07-01", "deaths"): 0}
    assert set(df.case_definition) == {"notified"} and "watery" in df.case_definition_detail.iloc[0]
    # Sudan, 2024: a report dated Sunday and one dated the Saturday after belong to one week, and WHO's running total has both
    two = [{"iso_3_code": "SDN", "date_wk": _ms("2024-10-27"), "cases": 2058, "deaths": 92}, {"iso_3_code": "SDN", "date_wk": _ms("2024-11-02"), "cases": 2269, "deaths": 52}]
    df = C.parse_who_cholera_awd(_cholera_ds(), json.dumps({"features": [{"attributes": r} for r in two]}).encode(), "f", {})
    assert {(r.period, r.metric): r.value for r in df.itertuples()} == {("2024-10-28", "cases"): 4327, ("2024-10-28", "deaths"): 144} and df.attrs["conflicts"] == 0
    twice = [two[0], {**two[0], "cases": 1}]
    df = C.parse_who_cholera_awd(_cholera_ds(), json.dumps({"features": [{"attributes": r} for r in twice]}).encode(), "f", {})
    assert df.attrs["conflicts"] == 1 and len(df) == 2
    with pytest.raises(SchemaChange):
        C.parse_who_cholera_awd(_cholera_ds(), b'{"features": []}', "f", {})


def test_arcgis_table_is_read_whole_and_in_a_stable_order():
    table = [{"iso_3_code": c, "date_wk": i, "cases": i} for i in range(3) for c in ("B", "A")]

    def service(rows, count=None):
        def get(url):
            if "returnCountOnly" in url:
                return json.dumps({"count": len(rows) if count is None else count}).encode(), {}
            o = int(url.rsplit("=", 1)[1])
            return json.dumps({"features": [{"attributes": {**r, "ObjectId": o + i}} for i, r in enumerate(rows[o:o + 4])]}).encode(), {}
        return get
    a = C.fetch_arcgis_table("https://x", 4, service(table))
    assert a == C.fetch_arcgis_table("https://x", 4, service(table[::-1])) and b"ObjectId" not in a and len(json.loads(a)["features"]) == 6
    with pytest.raises(SchemaChange):     # the table changed while it was read
        C.fetch_arcgis_table("https://x", 4, service(table, count=9))


def test_totals_the_source_printed_are_compared():
    df = pd.DataFrame({"iso3": ["AAA", "BBB", "AAA"], "period": ["2026-01-05", "2026-01-12", "2026-02-02"], "metric": "cases", "value": [600.0, 460.0, 999.0]})
    doc = lambda v: {"tell": 0.05, "hold": 0.15, "min_difference": 50, "totals": [{"dataset": "x", "metric": "cases", "from": "2026-01-01", "to": "2026-01-31", "value": v, "url": "u"}]}  # noqa: E731
    assert checks.against_published_totals(df, "x", doc(1040)) == ([], [])
    assert [len(x) for x in checks.against_published_totals(df, "x", doc(1160))] == [1, 0]
    assert [len(x) for x in checks.against_published_totals(df, "x", doc(2000))] == [0, 1]
    assert checks.against_published_totals(df, "other", doc(2000)) == ([], [])
    real = core.load_yaml(core.CONFIG / "published_totals.yaml")
    ids = {d["id"] for d in core.load_datasets()}
    assert all(t["dataset"] in ids and t["url"].startswith("https://") and t["from"] <= t["to"] for t in real["totals"])


def test_recent_reports_keep_to_what_was_reported():
    def rows(iso3, ptype, vals, skey):
        return [{"iso3": iso3, "period": p, "value": v, "skey": skey, "dataset_id": "d", "metric": "cases", "period_type": ptype, "case_definition": "notified"} for p, v in vals]
    wk = lambda day, n: [((dt.date.fromisoformat(day) + dt.timedelta(days=7 * i)).isoformat(), 10.0) for i in range(n)]  # noqa: E731
    df = pd.DataFrame(rows("AAA", "W", wk("2025-01-06", 100), "w") + rows("BBB", "M", [("2025-10-01", 7.0), ("2026-10-01", 3.0)], "m")
                      + rows("CCC", "W", [("2026-11-02", 1.0), ("2026-11-16", 5.0)], "w") + rows("DDD", "M", [("2024-01-01", 9.0)], "m") + rows("EEE", "W", [("2025-01-06", 2.0)], "w"))
    meta = df.groupby("skey", as_index=False).agg(dataset_id=("dataset_id", "first"), metric=("metric", "first"), case_definition=("case_definition", "first"),
                                                  period_type=("period_type", "first"), n_places=("iso3", "nunique")).assign(source_id="s")
    got = publish.recent_reports(df, meta, {"datasets": ["d"], "total": True}, {"d|W": {"incomplete_from": "2026-11-16"}, "d|M": {"incomplete_from": "2026-10-01"}}, dt.date(2026, 12, 26))
    p = got["places"]
    assert (p["AAA"]["value"], p["AAA"]["year_before"], p["AAA"]["n_periods"]) == (40, 40, 4)
    assert (p["BBB"]["value"], p["BBB"]["year_before"], p["BBB"]["period_type"]) == (3, 7, "M")
    assert (p["CCC"]["value"], p["CCC"]["n_periods"], p["CCC"]["year_before"]) == (5, 1, None)   # a week is missing: no four-week sum
    assert "DDD" not in p and got["total"]["period_type"] == "W"


def test_a_newer_release_is_noticed():
    from types import SimpleNamespace as N
    from uo.build import address_changed, newer_release
    assert address_changed({"release": "V2", "url": "b"}, [N(url="a")]) and not address_changed({"release": "V2", "url": "b"}, [N(url="b")])
    assert not address_changed({"url": "b?{start}"}, [N(url="a")]) and not address_changed({"release": "V2", "url": "b"}, None)
    assert newer_release(["V1.0", "V1.4", "V1.3.1", "README.md"], "V1.4") is None
    assert newer_release(["V1.4", "V1.4.1", "V1.10"], "V1.4") == "V1.10"


# ----------------------------------------------------------------------------- places in notices, counts written as words

def _gaz():
    a = lambda n, i, name=None: {"name": name or n, "ascii": n, "code": f"X.{i}", "geonameid": str(i), "lon": 1.0, "lat": 2.0, "n_cities": 1}  # noqa: E731
    return {"admin1": {"IND": [a("Telangana", 1), a("Kerala", 2), a("West Bengal", 3)], "COD": [a("Ituri", 10), a("North Kivu", 11), a("South Kivu", 12), a("Haut-Uele", 13, "Haut-Uélé"), a("Tshopo", 14), a("Sud-Ubangi", 15), a("Nord-Ubangi", 16)],
                       "DEU": [a("Hamburg", 20), a("Schleswig-Holstein", 21)], "MEX": [a("Mexico", 30, "México"), a("Sonora", 31)], "USA": [a("Washington", 40), a("Idaho", 41)], "SYR": [a("Deir ez-Zor", 50, "Deir ez-Zor Governorate")]},
            "admin2": {"IND": [a("Jagtial", 101), a("Karimnagar", 102), a("Kozhikode", 103)], "SYR": [a("Al Mayadin District", 150, "Al Mayādīn District")], "USA": [a("Washington County", 140), a("Washington County", 141)]}, "cities": {}}


def _places(iso3, text, year=2026):
    pl = {c: {"name": n, "centroid": [0, 0], "iso2": c[:2]} for c, n in (("IND", "India"), ("COD", "Democratic Republic of the Congo"), ("DEU", "Germany"), ("MEX", "Mexico"), ("USA", "United States"), ("SYR", "Syria"))}
    return [(l["precision"], l["name"]) for l in E.Geocoder(pl, {}, _gaz()).locate([iso3], text, year)[1:]]


@pytest.mark.parametrize("iso3,text,want", [
    ("IND", "India notified WHO of seven cases, including five deaths, in Jagtial and Karimnagar districts, Telangana State.", ["Jagtial", "Karimnagar", "Telangana"]),
    ("IND", "Since 2018, India has reported NiV outbreaks in Kerala and West Bengal States.", []),
    ("IND", "Earlier outbreaks in 2023 affected Kerala State.", []),
    ("IND", "The Kerala State Health Department confirmed one case.", []),
    ("DEU", "WHO was notified of five cases from the States of Hamburg and Schleswig-Holstein.", ["Hamburg", "Schleswig-Holstein"]),
    ("COD", "Confirmed cases have been identified in 69 of 178 health zones across eight provinces: Ituri, Nord Kivu, Haut-Uélé, Tshopo, Sud Kivu, Sud-Ubangi and Nord-Ubangi.", ["Ituri", "North Kivu", "Haut-Uélé", "Tshopo", "South Kivu", "Sud-Ubangi", "Nord-Ubangi"]),
    ("COD", "Cases have been reported from 36 health zones (HZ) from Ituri (24/36 HZ), North Kivu (11/35 HZ) and South Kivu provinces (1/34 HZ).", ["Ituri", "North Kivu", "South Kivu"]),
    ("COD", "There is a risk of spread to Tshopo Province.", []),
    ("MEX", "Cases were reported in the northern region of Mexico.", []),
    ("MEX", "Cases were reported in Sonora State.", ["Sonora"]),
    ("USA", "Samples were tested at the Washington State Public Health Laboratory.", []),
    ("USA", "The patient lives in Washington County.", []),       # two counties share the name
    ("SYR", "A cluster of four cases was identified in Al-Mayadin District, Deir Ez Zor Governorate.", ["Al Mayādīn District", "Deir ez-Zor Governorate"]),
])
def test_places_are_read_from_the_wording_of_real_notices(iso3, text, want):
    assert sorted(n for _, n in _places(iso3, text)) == sorted(want)


def test_districts_are_marked_as_districts():
    assert ("admin2", "Jagtial") in _places("IND", "Cases were found in Jagtial district.") and ("admin1", "Kerala") in _places("IND", "Cases were found in Kerala State.")


@pytest.mark.parametrize("text,want", [
    ("The Agency notified the World Health Organization of three laboratory-confirmed cases of MERS.", (3, "confirmed")),
    ("The Focal Point of India notified WHO of seven laboratory-confirmed cases of NiV infection, including five deaths.", (7, "confirmed")),
    ("The current event involves a single confirmed case, with no secondary transmission.", (1, "confirmed")),
    ("In 2023, the ministry reported two cases of the disease.", None),
    ("All three cases were over 50 years of age.", None),
])
def test_counts_written_as_words_are_only_suggested(text, want):
    got = E.suggest_count(text, "2026-12-20")
    assert (got and (got["value"], got["case_definition"])) == want
    assert "cases" not in E.extract_counts(text)          # never published as a reading


# ----------------------------------------------------------------------------- counts are published only after a person checked them

def _gate_event(texts, reviews=(), title="Cholera - Kenya", prefix="who_don:g"):
    g = _geo_two()
    reps = [{"report_id": f"{prefix}{i}", "source_id": "who_don", "dataset_id": "who_don_api", "title": title, "url": f"https://example.invalid/{i}",
             "published": day, "last_modified": day, "text": text, "fetch_id": "f", "raw_record_ref": "r", "countries_hint": None, "source_weight": 1.0}
            for i, (day, text) in enumerate(texts, 1)]
    problems = []
    reps, _ = E.normalize_reports(reps, E.DiseaseNormalizer(core.load_diseases()), g, list(reviews), problems)
    return E.group_events(reps, {}, dt.date(2026, 11, 20))[0], problems


def test_an_unreviewed_count_is_never_published_as_a_number():
    e, _ = _gate_event([("2026-11-01", "Kenya is affected. In 2019 there were 4 000 confirmed cases. As of 30 October 2026, 120 confirmed cases including 5 deaths were reported.")])
    assert e["cases"] is None and e["deaths"] is None and e["country_counts"] == {}
    w = e["counts_withheld"]["cases"]
    assert "value" not in w and w["quote"] == "In 2019 there were 4 000 confirmed cases." and w["report_id"] == "who_don:g1"
    assert e["reports"][0]["counts"] == {} and "value" not in json.dumps(e["counts_withheld"])
    assert e["rank"]["components"]["cases"] == 0 and "counts-not-checked" in e["quality_flags"]
    assert E.event_fingerprint(e)["cases"] is None


def test_a_reviewed_count_is_published_with_its_data_date_and_the_newest_reviewed_one_wins():
    texts = [("2026-10-01", "As of 28 September 2026, 100 confirmed cases were reported."), ("2026-11-01", "As of 30 October 2026, 120 confirmed cases were reported."),
             ("2026-11-10", "As of 8 November 2026, 9 999 confirmed cases were reported in the world.")]
    ok = lambda i, v: {"report_id": f"who_don:g{i}", "field": "cases", "action": "confirm", "value": v, "reviewed": "2026-11-12"}  # noqa: E731
    e, problems = _gate_event(texts, [ok(1, 100), ok(2, 120)])
    assert problems == [] and (e["cases"]["value"], e["cases"]["as_of"], e["cases"]["data_as_of"]) == (120, "2026-11-01", "2026-10-30")
    assert e["counts_withheld"]["cases"]["report_id"] == "who_don:g3"          # a newer figure is waiting, and the page can say so
    assert e["counts_suppressed"] is None


def test_a_total_can_be_labelled_with_the_one_country_it_covers():
    rv = [{"report_id": "who_don:g1", "field": "cases", "action": "confirm", "value": 900, "scope": ["COD"], "data_as_of": "2026-10-29", "reviewed": "2026-11-12"}]
    e, problems = _gate_event([("2026-11-01", "A total of 900 confirmed cases were reported.")], rv, title="Cholera - Kenya, Democratic Republic of the Congo")
    assert problems == [] and e["cases"]["scope"] == ["COD"] and e["cases"]["data_as_of"] == "2026-10-29"
    assert e["country_counts"]["COD"]["cases"]["value"] == 900 and "KEN" not in e["country_counts"]


@pytest.mark.parametrize("sentence,published,reason", [
    ("A total of 830 deaths has been reported, including two in Uganda.", "2026-07-17", "part-of-total"),
    ("In 2018, 54 confirmed cases were reported.", "2022-04-28", "earlier-year"),
    ("Since the previous outbreak, 40 cases were reported.", "2026-01-01", "other-time"),
    ("Of these, 12 cases were severe.", "2026-01-01", "part-of-total"),
])
def test_doubtful_sentences_carry_a_reason_for_the_reviewer(sentence, published, reason):
    assert reason in E.hold_reasons(sentence, published)
    assert E.hold_reasons("A total of 12 confirmed cases were reported.", "2026-01-01") == []


def _country_review(**over):
    return {"event_id": over.pop("eid"), "country": "UGA", "status": "ended", "date": "2026-10-28", "quote": "Uganda declared the end of the outbreak.",
            "report_id": "who_don:g1", "reviewed": "2026-11-12", **over}


def _two_country_event():
    texts = [("2026-11-01", "Uganda declared the end of the outbreak. Kenya still reports cases."), ("2026-11-10", "Transmission remains sustained in Kenya.")]
    e, _ = _gate_event(texts, title="Cholera - Kenya and Uganda")
    reports = [{"report_id": f"who_don:g{i}", "text": t, "context_text": "WHO advises against travel restrictions." if i == 2 else ""} for i, (_, t) in enumerate(texts, 1)]
    return e, reports


def test_each_country_keeps_its_own_status_and_only_a_person_can_say_ongoing():
    from uo import reviews as RV
    e, reports = _two_country_event()
    assert RV.apply_country_status([e], reports, []) == [] and e["country_status"] == {}
    was = e["status"]
    problems = RV.apply_country_status([e], reports, [_country_review(eid=e["event_id"])])
    assert problems == [] and e["country_status"]["UGA"]["status"] == "ended" and e["country_status"]["UGA"]["published"] == "2026-11-01"
    assert e["status"] == was and "KEN" not in e["country_status"]          # one country's end does not close the event
    RV.apply_country_status([e], reports, [_country_review(eid=e["event_id"], country="KEN", status="ongoing", quote="Transmission remains sustained in Kenya.", report_id="who_don:g2")])
    assert e["status"] == "ongoing" and e["status_quote"] == "Transmission remains sustained in Kenya."


def test_a_country_status_that_is_not_in_the_notice_is_left_out_and_reported():
    from uo import reviews as RV
    e, reports = _two_country_event()
    bad = [_country_review(eid=e["event_id"], quote="Uganda is free of cholera."), _country_review(eid=e["event_id"], status="over"), _country_review(eid="nothing"),
           _country_review(eid=e["event_id"], report_id="who_don:x"), _country_review(eid=e["event_id"], reviewed="YYYY-MM-DD"), "text"]
    assert len(RV.apply_country_status([e], reports, bad)) == 6 and e["country_status"] == {}


def test_a_who_statement_reaches_an_event_only_through_a_reviewed_entry_with_its_exact_words():
    from uo import reviews as RV
    e, reports = _two_country_event()
    ok = {"event_id": e["event_id"], "type": "travel_advice", "quote": "WHO advises against travel restrictions.", "report_id": "who_don:g2", "reviewed": "2026-11-12"}
    assert RV.apply_statements([e], reports, []) == [] and e["who_statements"] == []
    assert len(RV.apply_statements([e], reports, [{**ok, "quote": "WHO advises travel restrictions."}, {**ok, "type": "alert"}, {**ok, "reviewed": None}])) == 3 and e["who_statements"] == []
    assert RV.apply_statements([e], reports, [ok]) == []
    assert [(s["type"], s["published"]) for s in e["who_statements"]] == [("travel_advice", "2026-11-10")]


def test_who_context_text_is_kept_apart_from_the_text_that_is_read():
    row = {"DonId": "2026-DON1", "Title": "Cholera - Kenya", "PublicationDate": "2026-11-01T00:00:00Z", "UrlName": "x", "Summary": "<p>Cases.</p>", "Overview": "", "Assessment": "<p>999 deaths. Risk is high.</p>", "Advice": None}
    r = E.parse_who_don({"source_id": "who_don", "id": "d", "item_url": "u/{UrlName}"}, json.dumps({"value": [row]}).encode(), "f")[0]
    assert "999" not in r["text"] and r["context_text"].startswith("999 deaths.")


def test_the_review_files_in_the_repository_can_be_read():
    from uo import reviews as RV
    rows, bad = RV.read_review_list(core.CONFIG / "status_reviews.yaml", "countries")
    st, bad2 = RV.read_review_list(core.CONFIG / "who_statements.yaml", "statements")
    assert bad == bad2 == [] and all(r["status"] in RV.COUNTRY_STATUSES for r in rows) and all(s["type"] in RV.STATEMENT_TYPES for s in st)
    assert {r["country"]: r["status"] for r in rows if r["event_id"].startswith("ebola")}["KEN"] == "countdown"   # no declaration, so not "ended"


def test_event_tables_count_each_outbreak_once_and_join_on_its_id():
    from uo import event_tables as T
    ok = lambda i, f, v: {"report_id": f"who_don:g{i}", "field": f, "action": "confirm", "value": v, "reviewed": "2026-11-12"}  # noqa: E731
    texts = [("2026-10-01", "As of 28 September 2026, 100 confirmed cases were reported. Cases were reported in Nairobi city."), ("2026-11-01", "120 confirmed cases were reported.")]
    e, problems = _gate_event(texts, [ok(1, "cases", 100)])
    e["locations"] = [{"iso3": "KEN", "precision": "country", "name": "Kenya", "lon": 38.0, "lat": 0.5}, {"iso3": "KEN", "precision": "admin1", "name": "A", "lon": 37.0, "lat": 1.0, "admin1_code": "KE.01"},
                      {"iso3": "KEN", "precision": "admin1", "name": "B", "lon": 36.0, "lat": 1.0, "admin1_code": "KE.02"}]
    unplaced = {**e, "event_id": "x-unplaced", "locations": [], "countries": []}
    t = T.build([e, unplaced], {"who_don": {"license": "L"}}, "S")
    assert list(t["events"]["event_id"]) == [e["event_id"], "x-unplaced"] or len(t["events"]) == 2
    assert t["events"]["cases"].sum() == 200 and t["events"]["event_id"].is_unique          # once per outbreak, not once per place
    assert list(t["event_locations"]["location_precision"]) == ["admin1", "admin1"] and not {"cases", "deaths"} & set(t["event_locations"])
    c = t["event_counts"][t["event_counts"]["event_id"] == e["event_id"]]
    assert c["value"].dropna().tolist() == [100] and c["review_status"].tolist() == ["confirmed", "unreviewed"] and set(c["location_iso3"]) == {"KEN"}
    assert t["events"]["first_report"].iloc[0] == dt.date(2026, 10, 1)
    for name, spec in T.TABLES.items():
        assert [n for n, _, _ in spec] == list(t[name].columns)
    gj = T.geojson([e, unplaced], t["event_locations"], {})
    assert len(gj["features"]) == 3 and gj["features"][-1]["geometry"] is None and "120" not in json.dumps(gj) and "cases" not in json.dumps(gj)


def test_a_city_is_not_also_found_inside_a_longer_city_name():
    pl = {"ARG": {"name": "Argentina", "centroid": [-64, -34]}}
    city = lambda i, n: {"geonameid": i, "name": n, "ascii": n, "lon": 0, "lat": 0}  # noqa: E731
    g = E.Geocoder(pl, {}, {"admin1": {}, "cities": {"ARG": [city(1, "San Miguel"), city(2, "San Miguel de Tucuman")]}})
    names = lambda t: [l["name"] for l in g.locate(["ARG"], t) if l["precision"] == "point"]  # noqa: E731
    assert names("Cases occurred in the city of San Miguel de Tucuman.") == ["San Miguel de Tucuman"]
    assert names("Cases occurred in the city of San Miguel.") == ["San Miguel"]


def _shapezip(rows):
    import io, zipfile, shapefile
    shp, dbf, shx = io.BytesIO(), io.BytesIO(), io.BytesIO()
    w = shapefile.Writer(shp=shp, dbf=dbf, shx=shx)
    for f in ("ADM0_A3", "ISO_A3_EH", "NAME", "BRK_NAME"):
        w.field(f, "C", 40)
    for adm, iso, name, polys in rows:
        w.poly(polys)
        w.record(adm, iso, name, name)
    w.close()
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x.shp", shp.getvalue()), f.writestr("x.dbf", dbf.getvalue())
    return z.getvalue()


def test_map_shapes_are_one_per_country_code_and_overseas_parts_with_a_code_stand_alone():
    from uo import reference as R
    sq = lambda x, y, n: [[x, y], [x, y + n], [x + n, y + n], [x + n, y], [x, y]]  # noqa: E731
    horseshoe = [[100, 0], [100, 10], [110, 10], [110, 9], [101, 9], [101, 1], [110, 1], [110, 0], [100, 0]]
    countries = _shapezip([("AUS", "AUS", "Australia", [sq(130, -30, 10)]), ("ATC", "AUS", "Ashmore and Cartier Is.", [sq(123, -12, 1)]),
                           ("FRA", "FRA", "France", [sq(0, 45, 5), sq(-54, 3, 2)]), ("KOS", "-99", "Kosovo", [sq(20, 42, 1)]), ("VNM", "VNM", "Horseshoe", [horseshoe])])
    units = _shapezip([("FRA", "FRA", "France", [sq(0, 45, 5)]), ("FRA", "GUF", "French Guiana", [sq(-54, 3, 2)]), ("GBR", "GBR", "Scotland", [sq(-5, 55, 1)]), ("GBR", "FRA", "Wales", [sq(-5, 51, 1)])])
    fc = R.parse_natural_earth(countries, units=units)
    by = {f["id"]: f for f in fc["features"]}
    assert len(by) == len(fc["features"]) and "KOS" not in by and by["XKX"]["properties"]["name"] == "Kosovo"
    assert by["AUS"]["properties"]["name"] == "Australia" and R.polygon_centroid(by["AUS"]["geometry"]) == (135.0, -25.0)      # not the reef in the Timor Sea
    assert R.point_in(by["GUF"]["geometry"], -53, 4) and not R.point_in(by["FRA"]["geometry"], -53, 4)
    for f in fc["features"]:
        assert R.point_in(f["geometry"], *R.polygon_centroid(f["geometry"])), f["id"]


def test_a_change_is_listed_in_the_week_its_period_first_counts_as_complete():
    from uo.publish import weekly_movers
    m = {"disease": "covid19", "iso3": "THA", "value": 500.0, "prev_value": 100.0, "change_pct": 400.0, "abs_change": 400.0, "period": "2026-12-07", "prev_period": "2026-11-30", "period_type": "W", "skey": "covid19.who.cases.c.s.W"}
    # the source published the week on 14 December, when it was still incomplete; its newest week then was 7 December, now it is 14 December
    hist = pd.DataFrame([{"series_id": "covid19.who.cases.c.s.W.THA", "period": p, "snapshot_id": sn, "value": 500.0} for p, sn in
                         (("2026-11-23", "20261130T000000Z"), ("2026-11-30", "20261207T000000Z"), ("2026-12-07", "20261214T000000Z"), ("2026-12-14", "20261222T000000Z"))])
    lags = {"who|W": {"lag_periods": 1}}
    assert weekly_movers([m], hist, "2026-12-21") == []                                        # the old rule: published earlier, so never listed
    assert [x["iso3"] for x in weekly_movers([m], hist, "2026-12-21", end="2026-12-27", lags=lags)] == ["THA"]
    later = pd.concat([hist, pd.DataFrame([{"series_id": "covid19.who.cases.c.s.W.THA", "period": "2026-12-21", "snapshot_id": "20261229T000000Z", "value": 5.0}])])
    assert weekly_movers([m], later, "2027-01-04", end="2027-01-10", lags=lags) == []          # and only once


def test_a_comparison_of_the_same_places_is_always_given_with_its_share():
    from uo.publish import same_places
    rows = [{"iso3": f"A{i:02d}", "period": p, "value": v} for i in range(6) for p, v in (("2023-01-01", 100), ("2024-01-01", 90))] + [{"iso3": "ZZZ", "period": "2023-01-01", "value": 400}]
    c = same_places(pd.DataFrame(rows), "2024-01-01", "2023-01-01", "previous")
    assert (c["value"], c["other_value"], c["n"], c["share"], c["other_share"]) == (540, 600, 6, 1.0, 0.6)


def test_a_zero_from_a_place_that_usually_has_cases_is_marked_unconfirmed():
    from uo.publish import unconfirmed_zero
    months = [f"2026-{m:02d}-01" for m in range(4, 11)]
    col = lambda *v: pd.Series(v, index=months)  # noqa: E731
    nan = float("nan")
    assert unconfirmed_zero(col(300, 280, 250, 260, 240, 200, 0), ["2026-10-01"], "M")
    assert not unconfirmed_zero(col(0, 0, 1, 0, 0, 0, 0), ["2026-10-01"], "M")                 # few cases before: a zero is no surprise
    assert not unconfirmed_zero(col(300, 280, 250, 260, 240, 200, 5), ["2026-10-01"], "M")
    assert not unconfirmed_zero(col(300, 280, 250, 260, 240, 200, nan), ["2026-10-01"], "M")   # no report is not a zero
    assert not unconfirmed_zero(col(300, nan, nan, nan, nan, 200, 0), ["2026-10-01"], "M")


def test_weekly_briefings_run_from_monday_to_sunday_and_miss_no_notice(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uo import publish as P
    monkeypatch.setattr(P, "STATE", tmp_path)
    ev = lambda i, first, last: {"event_id": i, "first_report": first, "last_report": last, "source_ids": ["who_don"]}  # noqa: E731
    idx = [ev("sun", "2026-12-20", "2026-12-20"), ev("mon", "2026-12-21", "2026-12-21"), ev("both", "2026-12-01", "2026-12-22")]
    ctx = SimpleNamespace(now=dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc), event_history={}, history=None, snapshot_id="S", report_days={"both": ["2026-12-01", "2026-12-18", "2026-12-22"]})
    now = P.build_weekly(ctx, idx, [], [], None)
    assert (now["week"], now["from"], now["to"], now["week_ends"]) == ("2026-W52", "2026-12-21", "2026-12-22", "2026-12-27")
    before = P.build_weekly(ctx, idx, [], [], None, day=dt.date(2026, 12, 15), kept={"movers": ["m"], "new_flags": []})
    assert (before["from"], before["to"]) == ("2026-12-14", "2026-12-20") and before["movers"] == ["m"]
    assert [e["event_id"] for e in now["new_events"]] == ["mon"] and [e["event_id"] for e in before["new_events"]] == ["sun"]
    assert [e["event_id"] for e in now["updated_events"]] == ["both"] == [e["event_id"] for e in before["updated_events"]]


def test_last_weeks_briefing_never_shows_a_later_notice():
    """Rewritten in the following week, a briefing gains late notices of its own week and nothing newer."""
    from types import SimpleNamespace
    from uo import publish as P
    fig = lambda v, d: {"value": v, "as_of": d, "quote": "q", "report_id": "r", "review": {"action": "confirmed"}}  # noqa: E731
    now = {"event_id": "x", "first_report": "2026-12-22", "last_report": "2026-12-30", "n_reports": 2, "status": "ongoing", "cases": fig(500, "2026-12-30"), "deaths": None,
           "source_ids": ["who_don"], "what": {"quote": "new", "published": "2026-12-30"}, "country_counts": {"COD": {"cases": {"value": 500, "as_of": "2026-12-30", "checked": True}}}, "country_status": {"COD": {"status": "ongoing", "published": "2026-12-30"}}}
    then = {**now, "last_report": "2026-12-22", "n_reports": 1, "cases": fig(40, "2026-12-22"), "status": "reported"}
    late = {**now, "event_id": "late"}
    ctx = SimpleNamespace(now=dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc), history=None, snapshot_id="S2", report_days={"x": ["2026-12-22", "2026-12-30"], "late": ["2026-12-22", "2026-12-30"]},
                          event_history={"late": [{"snapshot_id": "20261227T040000Z", "status": "reported"}, {"snapshot_id": "20261231T040000Z", "status": "ongoing"}]})
    week = P.build_weekly(ctx, [now, late], [], [], None, day=dt.date(2026, 12, 24), kept={"new_events": [then], "updated_events": []})
    got = {e["event_id"]: e for e in week["new_events"]}
    assert got["x"]["cases"]["value"] == 40 and got["x"]["last_report"] == "2026-12-22"
    assert (got["late"]["cases"], got["late"]["what"], got["late"]["n_reports"], got["late"]["last_report"], got["late"]["status"]) == (None, None, 1, "2026-12-22", "reported")
    assert not got["late"]["country_counts"] and not got["late"]["country_status"]


def test_a_checked_count_carries_the_day_its_sentence_states():
    from uo import event_tables as T, events as E
    c = {"value": 13, "quote": "As of 2 July, 13 cases", "case_definition": "confirmed", "review": {"action": "confirmed"}}
    r = {"report_id": "a", "source_id": "who_don", "published": "2026-07-04", "url": "u", "countries": ["ARG"], "counts": {"cases": c}, "country_counts": {}, "unchecked": []}
    assert E.public_reports({"reports": [r]})[0]["counts"]["cases"]["data_as_of"] == "2026-07-02"
    assert "data_as_of" not in c


def test_the_boundary_policy_moves_joins_and_leaves_out_areas():
    from uo import reference as R
    from uo.core import CONFIG, SchemaChange, load_yaml
    sq = lambda x, y, n, m=None: [[x, y], [x, y + (m or n)], [x + n, y + (m or n)], [x + n, y], [x, y]]  # noqa: E731
    countries = _shapezip([("RUS", "RUS", "Russia", [sq(40, 40, 10), sq(30, 30, 2)]), ("UKR", "UKR", "Ukraine", [sq(30, 32.005, 5)]), ("SOM", "SOM", "Somalia", [sq(0, 0, 5)]), ("SOL", "-99", "Somaliland", [sq(0, 5, 5)]),
                           ("IND", "IND", "India", [sq(70, 0, 10)]), ("KOS", "-99", "Kosovo", [sq(20, 60, 1)])])
    disputed = _shapezip([("RUS", "RUS", "Crimea", [sq(30, 30, 2)]), ("IND", "IND", "J and K", [sq(72, 8, 2)])])
    policy = {"belongs_to": [{"area": "Crimea", "to": "UKR"}, {"unit": "SOL", "to": "SOM"}], "undetermined": [{"name": "JK", "areas": ["J and K"], "note": "n"}], "outlined": [{"unit": "KOS", "name": "Kosovo", "note": "n"}]}
    fc = R.parse_natural_earth(countries, disputed=disputed, policy=policy)
    by = {f["id"]: f["geometry"] for f in fc["features"]}
    assert R.point_in(by["UKR"], 31, 31) and not R.point_in(by["RUS"], 31, 31) and R.point_in(by["RUS"], 45, 45)
    assert len(R._polys(by["UKR"])) == 1 and "SOL" not in by and R.point_in(by["SOM"], 2, 7) and len(R._polys(by["SOM"])) == 1      # joined, with no line between
    assert not R.point_in(by["IND"], 73, 9) and R.point_in(by["IND"], 71, 1) and "XKX" in by
    assert [(f["properties"]["name"], f["properties"]["kind"]) for f in fc["disputed"]["features"]] == [("JK", "undetermined"), ("Kosovo", "outlined")]
    with pytest.raises(SchemaChange):      # a renamed area stops the build; a border never moves silently
        R.parse_natural_earth(countries, disputed=disputed, policy={**policy, "belongs_to": [{"area": "Krym", "to": "UKR"}]})
    real = load_yaml(CONFIG / "boundary_policy.yaml")
    assert {r.get("area") or r["unit"]: r["to"] for r in real["belongs_to"]} == {"Crimea": "UKR", "Golan Heights": "SYR", "W. Sahara": "ESH", "SOL": "SOM", "CYN": "CYP"}


# ----------------------------------------------------------------------------- linked reports (ReliefWeb)

def _rw(i, title, **k):
    f = {"title": title, "url": f"https://reliefweb.int/node/{i}", "url_alias": f"https://reliefweb.int/report/x/{i}", "date": {"original": "2026-12-20T00:00:00+00:00", "created": "2026-12-21T09:00:00+00:00"},
         "source": [{"name": "World Health Organization", "shortname": "WHO"}], "country": [{"iso3": "cod"}], "format": [{"name": "Situation Report"}], "language": [{"code": "en"}], **k}
    return {"id": str(i), "fields": f}


def test_linked_reports_are_listed_only_when_the_title_names_a_disease():
    from uo import reports as R
    body = json.dumps({"totalCount": 6, "data": [
        _rw(1, "Cholera situation report 12"), _rw(2, "Health cluster bulletin"), _rw(3, "Cholera situation report 12"),
        _rw(4, "Cholera - Haiti", origin="https://www.who.int/emergencies/disease-outbreak-news/item/2026-DON1"),
        _rw(5, "Cholera from the future", date={"original": "2027-05-01T00:00:00+00:00"}), _rw(6, "Measles in two places", country=[{"iso3": "ken"}, {"iso3": "wld"}])]}).encode()
    got = R.by_disease(R.parse(body), E.DiseaseNormalizer(core.load_diseases()), {"COD", "KEN"}, dt.date(2026, 12, 30))
    assert {k: [r["title"] for r in v] for k, v in got.items()} == {"cholera": ["Cholera situation report 12"], "measles": ["Measles in two places"]}
    r = got["cholera"][0]
    assert r["countries"] == ["COD"] and r["published"] == "2026-12-20" and r["publishers"] == ["WHO"] and r["url"].startswith("https://reliefweb.int/report/")
    assert got["measles"][0]["countries"] == ["KEN"] and "origin" not in r


def test_linked_reports_reject_an_answer_that_changed_shape():
    from uo import reports as R
    for bad in ({"error": "x"}, {"data": [_rw(1, "")]}, {"data": [_rw(1, "Cholera", url_alias="https://example.org/a")]}):
        with pytest.raises(SchemaChange):
            R.parse(json.dumps(bad).encode())


def test_linked_reports_ask_for_no_text_and_read_every_page(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from uo import reports as R
    monkeypatch.setattr(core, "STATE", tmp_path)
    ds = {**core.load_yaml(core.CONFIG / "datasets.yaml")["linked_reports"], "page_size": 2, "max_pages": 2}
    asked = []

    def get(url):
        asked.append(parse_qs(urlsplit(url).query))
        return json.dumps({"totalCount": 3, "data": [_rw(len(asked), "Cholera")]}).encode(), {}
    assert len(R.fetch(ds, core.load_registry(), dt.date(2026, 12, 30), get)) == 2
    assert [q["offset"] for q in asked] == [["0"], ["2"]] and asked[0]["filter[conditions][1][value][from]"] == ["2026-10-31T00:00:00+00:00"]
    assert not any("body" in f for f in asked[0]["fields[include][]"])
    with pytest.raises(SchemaChange):
        R.fetch({**ds, "max_pages": 1}, core.load_registry(), dt.date(2026, 12, 30), get)


# ----------------------------------------------------------------------------- vaccination coverage (data.who.int)
def _cov(ind, rows):
    head = "IND_ID,DIM_TIME,DIM_TIME_TYPE,DIM_GEO_CODE_M49,DIM_GEO_CODE_TYPE,DIM_PUBLISH_STATE_CODE,IND_NAME,RATE_PER_100_N"
    return "\n".join(["\ufeff" + head, *(f"{ind['id']}X,{y},YEAR,{m},{kind},PUBLISHED,{ind['source_name']},{v}" for m, y, v, kind in rows)]).encode()


def test_a_coverage_of_zero_is_not_shown_as_nobody_vaccinated():
    from uo import coverage as C
    ds = core.load_yaml(core.CONFIG / "datasets.yaml")["vaccine_coverage"]
    a, b = ds["indicators"]
    parsed = {a["key"]: C.parse(_cov(a, [("180", 2023, 60, "COUNTRY"), ("180", 2024, 65, "COUNTRY"), ("001", 2024, 85, "GLOBAL"), ("999", 2024, 50, "COUNTRY")]), a),
              b["key"]: C.parse(_cov(b, [("180", 2023, 0, "COUNTRY"), ("180", 2024, 51, "COUNTRY"), ("275", 2024, 99, "NATIONAL LIBERATION MOVEMENT")]), b)}
    f = {i["key"]: core.Fetch(fetch_id="f", dataset_id="d", source_id="s", url="u", retrieved_at="r", raw_file_hash="h", bytes=1, raw_path="p", archive_public=False, archive_key=None,
                              http_last_modified="Tue, 15 Jul 2025 12:47:06 GMT", link_kind="deep") for i in ds["indicators"]}
    doc = C.document(parsed, ds, {"180": "COD", "275": "PSE"}, f, "2026-12-31T00:00:00Z")
    assert doc["years"] == [2023, 2024] and doc["places"]["COD"] == {"dtp3": {"values": [60, 65], "zero_years": []}, "mcv2": {"values": [None, 51], "zero_years": [2023]}}
    assert doc["places"]["PSE"] == {"mcv2": {"values": [None, 99], "zero_years": []}}      # a year that is missing is not a zero
    assert doc["unmatched_m49"] == ["999"] and doc["origin_type"] == "source-reported"       # the world total is not a place


@pytest.mark.parametrize("rows, least", [([("180", 2024, 101, "COUNTRY")], 0), ([("180", 2024, 60, "COUNTRY"), ("180", 2024, 61, "COUNTRY")], 0), ([("180", 2024, 60, "COUNTRY")], 2)])
def test_coverage_rejects_impossible_doubled_or_missing_rows(rows, least):
    from uo import coverage as C
    ind = core.load_yaml(core.CONFIG / "datasets.yaml")["vaccine_coverage"]["indicators"][0]
    with pytest.raises(SchemaChange):
        C.parse(_cov(ind, rows), ind, least)


def test_coverage_rejects_another_indicator_in_the_same_file():
    from uo import coverage as C
    a, b = core.load_yaml(core.CONFIG / "datasets.yaml")["vaccine_coverage"]["indicators"]
    with pytest.raises(SchemaChange):
        C.parse(_cov(b, [("180", 2024, 60, "COUNTRY")]), a)


def test_a_failed_coverage_download_keeps_the_last_good_files(tmp_path, monkeypatch):
    from uo import build as B, coverage as C
    monkeypatch.setattr(core, "STATE", tmp_path)
    monkeypatch.setattr(B, "STATE", tmp_path)
    issues = []
    monkeypatch.setattr(B, "_issue_for_failure", lambda *a: issues.append(a[0]))
    ds = core.load_yaml(core.CONFIG / "datasets.yaml")["vaccine_coverage"]
    by_id = {i["id"]: i for i in ds["indicators"]}
    good = lambda url: (_cov(by_id[url.split("/")[-1].split("_")[0]], [(f"{n:03d}", 2024, 60, "COUNTRY") for n in range(1, 191)]), {})  # noqa: E731
    real = C.fetch
    monkeypatch.setattr(C, "fetch", lambda d, r: real(d, r, good))
    codes = {f"{n:03d}": "COD" if n == 180 else f"X{n}" for n in range(1, 191)}
    status, reg, now = {}, core.load_registry(), dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc)
    first = B.build_coverage(reg, codes, False, now, status, {}, print)
    assert first["places"]["COD"]["dtp3"]["values"] == [60] and not issues

    def broken(d, r):
        raise SchemaChange("changed")
    monkeypatch.setattr(C, "fetch", broken)
    B.build_coverage(reg, codes, False, now + dt.timedelta(days=5), status, {}, print)
    assert not issues                                                                       # asked once a month, not at every run
    later = B.build_coverage(reg, codes, False, now + dt.timedelta(days=31), status, {}, print)
    assert later["places"] == first["places"] and issues == [ds["id"]] and status[ds["id"]]["state"] == "quarantined"
    issues.clear()
    assert B.build_coverage(reg, {"180": "COD"}, True, now, status, {}, print) is None and issues == [ds["id"]]   # codes that no longer match are reported
