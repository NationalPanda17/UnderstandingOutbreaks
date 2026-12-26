"""Weekly regional tables, spread and clusters. All inputs are TEST DATA."""
import datetime as dt
import json

import pytest

from uo import core, regional as R
from uo.core import SchemaChange


def week(i, start="2026-01-05"):
    return R.add_weeks(start, i)


def table(values: dict, pop=None, complete=None):
    n = len(next(iter(values.values())))
    return {"periods": [week(i) for i in range(n)], "incomplete_from": week(n if complete is None else complete),
            "units": [{"id": k, "name": k, "values": v, **({"population": pop[k]} if pop else {})} for k, v in values.items()]}


def grid(n=7):
    """An n by n board of square regions with their neighbours."""
    sq = lambda x, y: {"type": "Polygon", "coordinates": [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]}  # noqa: E731
    return [{"code": f"{x}{y}", "geom": sq(x, y)} for x in range(n) for y in range(n)]


def test_us_weeks_start_on_the_sunday_before_the_named_monday():
    assert R.mmwr_monday(2026, 1) == "2026-01-05" and R.mmwr_monday(2025, 1) == "2024-12-30" and R.mmwr_monday(2025, 53) == "2025-12-29"


def nndss(rows):
    return json.dumps([{"year": str(y), "week": str(w), "label": lab, "location1": n, **({"m3": str(v)} if v is not None and v != "-" else {"m3_flag": "-"} if v == "-" else {})}
                       for n, lab, y, w, v in rows]).encode()


def test_us_states_use_the_growth_of_the_cumulative_count():
    rows = [("OHIO", "A", 2025, 52, 40.0), ("OHIO", "A", 2025, 53, 41.0), ("Ohio", "A", 2026, 1, "-"), ("Ohio", "A", 2026, 2, 5.0), ("Ohio", "A", 2026, 3, 4.0),
            ("Ohio", "A", 2026, 4, 9.0), ("New York City", "A", 2026, 1, 2.0), ("New York", "A", 2026, 1, 3.0), ("New York", "A", 2026, 2, 3.0), ("New York City", "A", 2026, 2, None)]
    df = R.nndss_weekly(nndss(rows), ["A"], {"New York": ("New York City", "New York")})
    got = {(r.name, r.period): r.value for r in df.itertuples(index=False)}
    assert got[("Ohio", "2025-12-29")] == 1 and got[("Ohio", "2026-01-05")] == 0 and got[("Ohio", "2026-01-12")] == 5
    assert ("Ohio", "2026-01-19") not in got            # the count was corrected downwards: no figure, not a negative one
    assert got[("Ohio", "2026-01-26")] == 5
    assert got[("New York", "2026-01-05")] == 5 and ("New York", "2026-01-12") not in got     # the city has no figure
    with pytest.raises(SchemaChange):
        R.nndss_weekly(b"[]", ["A"], {})


def test_german_weeks_without_a_row_are_zero_only_when_the_country_reported():
    tsv = "Meldewoche\tRegion\tRegion_Id\tAltersgruppe\tFallzahl\n2026-W01\tDeutschland\t00\t00+\t5\n2026-W02\tDeutschland\t00\t00+\t7\n2026-W01\tBerlin\t11\t00+\t5\n2026-W02\tBremen\t04\t00+\t7\n2026-W02\tBremen\t04\t60+\t3\n"
    got = {(r.name, r.period): r.value for r in R.rki_weekly(tsv.encode()).itertuples(index=False)}
    assert got == {("Berlin", "2025-12-29"): 5, ("Berlin", "2026-01-05"): 0, ("Bremen", "2025-12-29"): 0, ("Bremen", "2026-01-05"): 7}


def test_a_missing_week_is_never_added_up():
    assert R.window_sum([1, 2, 3, 4], 3) == 10 and R.window_sum([1, None, 3, 4], 3) is None and R.window_sum([1, 2], 1) is None


def test_two_names_for_one_region_are_left_out_not_added():
    import pandas as pd
    df = pd.DataFrame([("X", "Old", week(0), 1.0), ("X", "New", week(0), 2.0), ("X", "New", week(1), 3.0), ("X", "Moon", week(1), 9.0)], columns=R.COLS)
    t = R.weekly_table(df, lambda n: None if n == "Moon" else ("r", "Region"), None, None)
    assert t["units"][0]["values"] == [None, 3.0] and t["unmatched_names"] == ["Moon"]


def test_neighbours_share_a_border_not_a_corner():
    near = R.neighbours(grid(3))
    assert near["11"] == ["01", "10", "12", "21"] and near["00"] == ["01", "10"]


def test_spread_lists_new_places_and_their_neighbours():
    quiet, busy = [0] * 12, [1] * 16
    t = table({"a": quiet + [0, 0, 0, 2], "b": busy, "c": quiet[:-1] + [None, 0, 0, 0, 3], "d": [0] * 16})
    s = R.spread(t, {"a": ["b", "d"]})
    assert [(x["id"], x["cases"], x["neighbours_before"]) for x in s["newly_reporting"]] == [("a", 2.0, ["b"])]   # c has a gap before: not known to be new
    assert s["history"][-1] == {"to": week(15), "with_cases": 3, "with_data": 4}


def test_incomplete_weeks_are_not_used():
    t = table({"a": [1, 1, 1, 1, 500]}, complete=4)
    assert R.last_complete(t) == 3 and R.spread(t, {})["history"][-1]["to"] == week(3)


def cluster_table(hot, base=20.0, high=90.0, pop=1e6):
    codes = [g["code"] for g in grid()]
    return table({c: [high if c in hot else base + (int(c) * 7) % 5, 0, 0, 0] for c in codes}, {c: pop for c in codes})


def test_a_block_of_high_neighbours_is_found_and_scattered_ones_are_not():
    near = R.neighbours(grid())
    block = {"22", "23", "32", "33", "34", "43", "24"}
    c = R.clusters(cluster_table(block), near)
    found = {r["id"] for g in c["groups"] for r in g["regions"]}
    assert c["tested"] and "33" in found and found <= block | {"44", "42"} and c["groups"][0]["rate"] > c["rate"]
    assert R.clusters(cluster_table(block), near) == c                       # the same input always gives the same answer
    assert R.clusters(cluster_table({"00", "03", "06", "30", "63", "66", "36"}), near)["groups"] == []
    assert R.clusters(cluster_table(set(), base=20, high=20), near)["groups"] == []


def test_clusters_say_why_they_were_not_checked():
    near = R.neighbours(grid())
    few = cluster_table({"22"}, base=0.0, high=3.0)
    for u in few["units"]:
        u["values"] = [1.0 if u["id"] == "22" else 0.0, 0, 0, 0]
    assert R.clusters(few, near)["reason"] == "too-few-cases"
    gaps = cluster_table({"22"})
    for u in gaps["units"][:15]:
        u["values"][0] = None
    assert R.clusters(gaps, near)["reason"] == "incomplete-reporting"
    assert R.clusters(table({"a": [1, 1, 1, 1]}), {})["reason"] == "no-population"
    assert R.clusters(table({"a": [1, 1]}, {"a": 1}), {})["reason"] == "too-few-weeks"


def test_region_populations_add_up_to_the_printed_total():
    doc = core.load_yaml(core.CONFIG / "region_population.yaml")["countries"]
    assert {k: len(v["regions"]) for k, v in doc.items()} == {"USA": 51, "DEU": 16}
    for c in doc.values():
        assert sum(c["regions"].values()) == c["total"] and c["url"].startswith("https://")
        dt.date.fromisoformat(c["checked"])
