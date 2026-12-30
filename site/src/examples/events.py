import pandas as pd

def read(name):
    return pd.read_csv(name + ".csv.gz", dtype="string",
                       keep_default_na=False, na_values=[""])

events = read("events")
places = read("event_locations")
counts = read("event_counts")
key = "event_id"
summary = events[[key, "snapshot_id", "n_reports"]].copy()
if events[key].isna().any() or not events[key].is_unique or events.snapshot_id.nunique() != 1:
    raise ValueError("Expected one release and unique event IDs")

for child, label in [(places, "places"), (counts, "measures")]:
    if child.snapshot_id.isna().any() or events.snapshot_id.isna().any() or not (
        child.snapshot_id.isin(events.snapshot_id) & child[key].isin(events[key])
    ).all():
        raise ValueError("Mixed releases or unknown event")
    sizes = child.groupby(key).size().rename(label)
    summary = summary.join(sizes, on=key, validate="one_to_one")
    summary[label] = summary[label].fillna(0).astype(int)  # rows only
print(events[key].nunique(), summary.head())

# Supply independently checked source details. No place join.
def country_measure(event, report, iso3, population, start, cutoff, measure):
    match = dict(event_id=event, report_id=report, scope=iso3,
                 population=population, period_start=start, data_as_of=cutoff, measure=measure)
    if not set(match).union({"qualifier"}) <= set(counts):
        return counts.iloc[:0]  # older release
    if not all(isinstance(v, str) and v.strip() for v in match.values()) or len(iso3) != 3:
        return counts.iloc[:0]
    ok = counts.review_status.isin(["confirmed", "corrected", "added"])
    ok &= counts.value.notna() & counts.qualifier.isin(["exact", "minimum", "maximum", "approximate"])
    for field, value in match.items():
        ok &= counts[field].eq(value)
    rows = counts[ok]
    return rows if len(rows) == 1 else counts.iloc[:0]
