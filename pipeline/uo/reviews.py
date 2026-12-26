"""What a person read in a notice and wrote down: the state of an outbreak in each country, and WHO's own words on risk.

Both come from files only a person edits (``config/status_reviews.yaml``, ``config/who_statements.yaml``). The program checks
each entry against the notice it names and leaves out any whose quote is not in that notice word for word. It never writes
an entry and never works out a status or a risk level itself.
"""
from __future__ import annotations

import re

from .checks import read_review_list
from .events import NO_RECENT_UPDATE_DAYS, rank_event

COUNTRY_STATUS_METHOD = {"name": "country_status_review", "version": "1", "source": "config/status_reviews.yaml"}
STATEMENT_METHOD = {"name": "who_statement_review", "version": "1", "source": "config/who_statements.yaml"}
# "countdown": the notice says the days without a new case are being counted, and no end has been declared.
COUNTRY_STATUSES = ("ongoing", "countdown", "ended", "imported_only", "not_read")
STATEMENT_TYPES = ("risk", "emergency_status", "travel_advice")
MAX_QUOTE = 420


def _plain(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _checked_source(rv: dict, event: dict | None, texts: dict[str, str]) -> tuple[dict | None, str | None]:
    """(the notice an entry quotes, None) or (None, why the entry cannot be used)."""
    if event is None:
        return None, "names an event that does not exist"
    rep = next((r for r in event["reports"] if r["report_id"] == rv.get("report_id")), None)
    if rep is None:
        return None, f"{rv.get('report_id')} is not a notice of this event"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(rv.get("reviewed", ""))[:10]):
        return None, "needs the date it was reviewed"
    quote = _plain(str(rv.get("quote") or ""))
    if not quote or len(quote) > MAX_QUOTE:
        return None, f"needs a quote of at most {MAX_QUOTE} characters"
    if quote not in _plain(texts.get(rep["report_id"], "")):
        return None, "the quote is not in the notice word for word"
    return rep, None


def _event_of(events: list[dict], eid) -> dict | None:
    return next((e for e in events if eid == e["event_id"] or eid in e.get("supersedes", [])), None)


def apply_country_status(events: list[dict], reports: list[dict], entries: list) -> list[str]:
    """Attach ``country_status`` to events. Per country the entry about the newest notice counts. Returns problems.

    The event as a whole becomes "ongoing" only when a person marked a country as ongoing from its newest notice."""
    texts = {r["report_id"]: f"{r['text']} {r.get('context_text', '')}" for r in reports}
    problems = []
    for e in events:
        e["country_status"] = {}
    for rv in entries:
        if not isinstance(rv, dict):
            problems.append(f"{rv!r}: each entry needs event_id, country, status, quote, report_id and reviewed")
            continue
        label, e = f"{rv.get('event_id')} {rv.get('country')}", _event_of(events, rv.get("event_id"))
        if rv.get("status") not in COUNTRY_STATUSES or not re.fullmatch(r"[A-Z]{3}", str(rv.get("country"))):
            problems.append(f"{label}: needs an ISO3 country and a status ({', '.join(COUNTRY_STATUSES)})")
            continue
        rep, why = _checked_source(rv, e, texts)
        if why:
            problems.append(f"{label}: {why}")
            continue
        old = e["country_status"].get(rv["country"])
        if old and old["published"] > rep["published"]:
            continue
        e["country_status"][rv["country"]] = {"status": rv["status"], "date": str(rv["date"])[:10] if rv.get("date") else None, "quote": _plain(rv["quote"]), "report_id": rep["report_id"],
                                              "published": rep["published"], "url": rep["url"], "source_id": rep["source_id"], "reviewed": str(rv["reviewed"])[:10]}
    for e in events:
        if e["country_status"]:
            e["methods"]["country_status"] = COUNTRY_STATUS_METHOD
        now = [v for v in e["country_status"].values() if v["status"] == "ongoing" and v["report_id"] == e["reports"][-1]["report_id"]]
        if now and e["status"] == "reported" and e["days_since_last_report"] <= NO_RECENT_UPDATE_DAYS:
            e.update(status="ongoing", status_basis="source-stated", status_quote=now[0]["quote"])
            e["rank"] = rank_event(e)
    return problems


def apply_statements(events: list[dict], reports: list[dict], entries: list) -> list[str]:
    """Attach at most one checked statement of each type to an event: the one from the newest notice. Returns problems."""
    texts = {r["report_id"]: f"{r['text']} {r.get('context_text', '')}" for r in reports}
    problems = []
    for e in events:
        e["who_statements"] = []
    for rv in entries:
        if not isinstance(rv, dict):
            problems.append(f"{rv!r}: each entry needs event_id, type, quote, report_id and reviewed")
            continue
        label, e = f"{rv.get('event_id')} {rv.get('type')}", _event_of(events, rv.get("event_id"))
        if rv.get("type") not in STATEMENT_TYPES:
            problems.append(f"{label}: type must be one of {', '.join(STATEMENT_TYPES)}")
            continue
        rep, why = _checked_source(rv, e, texts)
        if why or rep["source_id"] != "who_don":
            problems.append(f"{label}: {why or 'only a WHO notice can be quoted here'}")
            continue
        old = next((s for s in e["who_statements"] if s["type"] == rv["type"]), None)
        if old and old["published"] > rep["published"]:
            continue
        if old:
            e["who_statements"].remove(old)
        e["who_statements"].append({"type": rv["type"], "quote": _plain(rv["quote"]), "level": rv.get("level"), "geography": rv.get("geography") or [], "published": rep["published"],
                                    "report_id": rep["report_id"], "url": rep["url"], "reviewed": str(rv["reviewed"])[:10]})
    for e in events:
        e["who_statements"].sort(key=lambda s: STATEMENT_TYPES.index(s["type"]))
        if e["who_statements"]:
            e["methods"]["who_statements"] = STATEMENT_METHOD
    return problems


__all__ = ["apply_country_status", "apply_statements", "read_review_list"]
