"""Checks of what the site is about to say, run on every update.

The other tests show that the site works. These look for statements that are probably wrong. A doubtful change is held:
the last published value stays, the rest of the update goes on, and one GitHub issue asks a person to look. A person
answers in ``config/status_reviews.yaml``.
"""
from __future__ import annotations

from .core import load_yaml
from .events import NO_RECENT_UPDATE_DAYS, TRAVEL_TITLE_RX, id_fits, rank_event

# Cases that grew by at least this much between the last two notices with a count are "still rising".
RISING = {"min_share": 0.05, "min_cases": 10}
# A headline may trail the newest well-reported period by this many periods. Two weeks is the configured minimum lag
# for weekly sources, and revisions normally add up to two more; monthly sources settle within two months. A dataset
# with a slower routine sets its own ``headline_max_behind`` in config/datasets.yaml.
HEADLINE_MAX_BEHIND = {"W": 4, "M": 2, "Y": 1}


def cases_rising(event: dict) -> tuple[int, int] | None:
    """(previous, latest) case count when the newest notice with a count is clearly above the one before it."""
    def read(r):   # checked or not: this only decides whether a person is asked
        got = [(r.get("counts") or {}).get("cases")] + [u for u in r.get("unchecked", []) if u["field"] == "cases" and not u["country"]]
        return next((c["value"] for c in got if c), None)
    counts = [v for v in map(read, event["reports"]) if v is not None]
    if len(counts) < 2:
        return None
    a, b = counts[-2:]
    return (a, b) if b - a >= max(RISING["min_cases"], RISING["min_share"] * a) else None


def read_status_reviews(path) -> tuple[list, list[str]]:
    return read_review_list(path, "reviews")


def read_review_list(path, key: str) -> tuple[list, list[str]]:
    """(entries, problems) of one list in a reviews file. A mistake in the file is reported and never stops an update."""
    try:
        doc = load_yaml(path)
    except Exception as e:  # noqa: BLE001 - any unreadable file means the same: no reviews, and a person is told
        return [], [f"the file could not be read, so no review was applied ({type(e).__name__})"]
    if doc is None:
        return [], []
    reviews = doc.get(key) if isinstance(doc, dict) else None
    if reviews is None and isinstance(doc, dict) and key in doc:
        return [], []
    return (reviews, []) if isinstance(reviews, list) else ([], [f"the file needs one list named `{key}`, so no review was applied"])


def hold_doubtful_closures(events: list[dict], history: dict, reviews: list[dict]) -> tuple[list[str], list[str]]:
    """Keep an event open when it would close while its case count is still rising, until a person decides.

    Changes the events in place. Returns (doubtful closures, reviews that match no event). A review reads
    ``{event_id, status: declared_over, action: approve | reject, reviewed, note}``; ``reject`` also keeps an event open
    that no check doubts.
    """
    by_id: dict[str, dict] = {}
    problems = []
    for rv in reviews:
        if not isinstance(rv, dict) or not isinstance(rv.get("event_id"), str):
            problems.append(f"{rv!r}: each entry needs event_id, status and action")
        elif rv.get("status") != "declared_over" or rv.get("action") not in ("approve", "reject"):
            problems.append(f"{rv.get('event_id')}: needs event_id, status: declared_over and action: approve or reject")
        else:
            by_id[rv["event_id"]] = rv
    known = {e["event_id"] for e in events} | {o for e in events for o in e.get("supersedes", [])}
    problems += [f"{i}: the review names an event that does not exist" for i in sorted(set(by_id) - known)]
    held = []
    for e in events:
        if e["status"] != "declared_over":
            continue
        rv = next((by_id[i] for i in [e["event_id"], *e.get("supersedes", [])] if i in by_id), None)
        past = [h for h in history.get(e["event_id"], [])]
        already = bool(past) and past[-1].get("status") == "declared_over"
        rise = None if already else cases_rising(e)
        ended = max((o["as_of"] for o in (e.get("countries_over") or {}).values()), default="")
        if rv and rv["action"] == "approve" and str(rv.get("reviewed", ""))[:10] < ended:
            # an approval is about the ending it was written for, not about a later one of the same event
            if rise:
                problems.append(f"{rv['event_id']}: approved on {rv.get('reviewed', 'no date')}, before the notice of {ended} that states the ending; add the date of a new review")
            rv = None
        if rv and rv["action"] == "approve":
            e["review"] = {"status": "declared_over", "action": "approved", "date": str(rv.get("reviewed", ""))}
            continue
        if not (rv or rise):
            continue
        quote = e["status_quote"]
        before = past[-1]["status"] if past and past[-1].get("status") in ("reported", "ongoing") else "reported"
        if e["days_since_last_report"] > NO_RECENT_UPDATE_DAYS:
            before = "no_recent_update"
        basis = {"ongoing": "source-stated", "no_recent_update": "recency-indicator"}.get(before, "source-published")
        e.update(status=before, status_basis=basis, status_quote=None)
        e["quality_flags"] = [*e["quality_flags"], "ending-held-for-review" if not rv else "ending-rejected-by-review"]
        e["rank"] = rank_event(e)
        if not rv:
            held.append(f"`{e['event_id']}`: a notice says “{quote}”, but reported cases went from {rise[0]:,} to {rise[1]:,} between its last two notices with a count. "
                        f"It stays “{before.replace('_', ' ')}”. See {e['reports'][-1]['url']}")
    return held, problems


def against_published_totals(df, dataset_id: str, doc: dict) -> tuple[list[str], list[str]]:
    """(to look at, too far off) for one dataset, from ``config/published_totals.yaml``.

    Compares totals the source printed itself with the sum of the rows this site read for the same period. Places that report
    through several systems would be added up twice, so an entry must name a series that has one row per place and period."""
    tell, hold = [], []
    for t in doc.get("totals") or []:
        if t["dataset"] != dataset_id:
            continue
        rows = df[(df["metric"] == t["metric"]) & (df["period"] >= t["from"]) & (df["period"] <= t["to"])]
        for col in ("iso3", "case_definition", "period_type"):
            if t.get(col):
                rows = rows[rows[col] == t[col]]
        ours, theirs = float(rows["value"].sum()), float(t["value"])
        diff = abs(ours - theirs)
        if diff < doc.get("min_difference", 50) or diff <= doc["tell"] * theirs:
            continue
        line = f"{t.get('iso3', 'all places')}, {t['metric']}, {t['from']} to {t['to']}: this site adds up {ours:,.0f}, the source printed {theirs:,.0f} ({t['url']})"
        (hold if diff > doc["hold"] * theirs else tell).append(line)
    return tell, hold


def unplaced_titles(reports: list[dict]) -> list[str]:
    """Notices whose title names a country the site did not place them in (titles about travellers are expected)."""
    return sorted(f"{r['report_id']}: “{r['title']}” names {', '.join(r['status_scope'])}" for r in reports
                  if not r["countries"] and r.get("status_scope") and not TRAVEL_TITLE_RX.search(r["title"]))


def inconsistent_events(events: list[dict]) -> list[str]:
    """Events whose id, countries and notices do not agree."""
    out = []
    for e in events:
        named = {c for r in e["reports"] if not r.get("broad") for c in r["countries"]}
        extra = [c for c in e["countries"] if c not in named]
        if extra:
            out.append(f"`{e['event_id']}`: no notice of this event names {', '.join(extra)}")
        if not id_fits(e["event_id"], e["countries"]):
            out.append(f"`{e['event_id']}`: its address names a place that is not among its countries ({', '.join(e['countries']) or 'none'})")
    return out


def headline_behind(newest_well_reported: str | None, anchor: str, ptype: str, limit: int | None = None) -> int:
    """How many periods a headline trails the newest well-reported period beyond what is normal (0 when it is fine)."""
    from .timeseries import periods_between
    if not newest_well_reported or newest_well_reported <= anchor:
        return 0
    n = periods_between(anchor, newest_well_reported, ptype)
    return n if n > (limit if limit is not None else HEADLINE_MAX_BEHIND[ptype]) else 0


def newest_well_reported(n_by_period: dict[str, int], usual: float | None, share: float = 0.9) -> str | None:
    """The newest period that at least ``share`` of the usual number of places have reported."""
    if not usual:
        return None
    return max((p for p, n in n_by_period.items() if n >= share * usual), default=None)
