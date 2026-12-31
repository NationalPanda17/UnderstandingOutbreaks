"""Linked reports: recent humanitarian and health reports about a disease, listed by title and link only (method ``linked_reports`` v1).

ReliefWeb (UN OCHA) collects reports from many organizations. This list is reading matter beside the official notices. It
never creates or changes an outbreak, a status or a count, and no report text is fetched, kept or shown.
"""
from __future__ import annotations

import datetime as dt
import json
from urllib.parse import urlencode

from .core import Fetch, SchemaChange, archive_raw, http_get

METHOD = {"name": "linked_reports", "version": "1"}
FIELDS = ("title", "url", "url_alias", "origin", "date.created", "date.original", "source.name", "source.shortname", "country.iso3", "format.name", "language.code")
MAX_PER_DISEASE = 300


def query_url(ds: dict, today: dt.date, offset: int = 0) -> str:
    """Address of one page of reports with the theme Health, newest first. Only the fields shown are asked for."""
    since = today - dt.timedelta(days=ds["window_days"])
    q = [("appname", ds["appname"]), ("limit", ds["page_size"]), ("offset", offset), ("sort[]", "date.created:desc"), ("filter[operator]", "AND"),
         ("filter[conditions][0][field]", "theme.name"), ("filter[conditions][0][value]", "Health"),
         ("filter[conditions][1][field]", "date.created"), ("filter[conditions][1][value][from]", f"{since.isoformat()}T00:00:00+00:00")]
    return ds["url"] + "?" + urlencode(q + [("fields[include][]", f) for f in FIELDS])


def fetch(ds: dict, registry: dict, today: dt.date, get=http_get) -> list[Fetch]:
    out: list[Fetch] = []
    for page in range(ds["max_pages"]):
        url = query_url(ds, today, page * ds["page_size"])
        content, headers = get(url)
        out.append(archive_raw(ds, registry, url, content, headers, part=f"p{page + 1}"))
        doc = json.loads(content)
        if not doc.get("data") or (page + 1) * ds["page_size"] >= int(doc.get("totalCount") or 0):
            return out
    raise SchemaChange(f"more than {ds['max_pages'] * ds['page_size']} reports in the window: raise max_pages or shorten window_days")


def parse(content: bytes) -> list[dict]:
    doc = json.loads(content)
    if not isinstance(doc.get("data"), list):
        raise SchemaChange("ReliefWeb: no list of reports", expected=["data"], found=sorted(doc))
    out = []
    for x in doc["data"]:
        f = x.get("fields") or {}
        title, url = str(f.get("title") or "").strip(), str(f.get("url_alias") or f.get("url") or "")
        day = str((f.get("date") or {}).get("original") or (f.get("date") or {}).get("created") or "")[:10]
        if not title or not f.get("source") or not day:
            raise SchemaChange("ReliefWeb: report fields missing", expected=["title", "source", "date"], found=sorted(f))
        dt.date.fromisoformat(day)
        if not url.startswith("https://reliefweb.int/"):
            raise SchemaChange(f"ReliefWeb: a report links outside reliefweb.int: {url[:80]!r}")
        out.append({"id": f"reliefweb:{x['id']}", "title": title, "url": url, "published": day, "origin": f.get("origin"),
                    "publishers": [s.get("shortname") or s["name"] for s in f["source"]],
                    "countries": sorted({c["iso3"].upper() for c in f.get("country") or [] if c.get("iso3")}),
                    "format": ((f.get("format") or [{}])[0]).get("name"), "languages": [c["code"] for c in f.get("language") or [] if c.get("code")]})
    return out


def by_disease(reports: list[dict], normalizer, places: set[str], today: dt.date) -> dict[str, list[dict]]:
    """Reports whose own title names a disease in the vocabulary, newest first. A copy of a WHO notice the site already lists is left out."""
    out: dict[str, list[dict]] = {}
    seen = set()
    for r in sorted(reports, key=lambda r: (r["published"], r["id"]), reverse=True):
        did = normalizer.normalize(r["title"])[0]
        key = (r["title"].casefold(), tuple(r["publishers"]))
        if did is None or key in seen or r["published"] > today.isoformat() or "/disease-outbreak-news/" in (r["origin"] or ""):
            continue
        seen.add(key)
        out.setdefault(did, []).append({**{k: v for k, v in r.items() if k != "origin"}, "countries": [c for c in r["countries"] if c in places]})
    return out


def documents(found: dict[str, list[dict]], ds: dict, checked_at: str, snapshot_id: str) -> dict[str, dict]:
    return {did: {"disease": did, "origin_type": "source-reported", "source_ids": [ds["source_id"]], "snapshot_id": snapshot_id, "method": METHOD,
                  "checked_at": checked_at, "window_days": ds["window_days"], "total": len(rs), "reports": rs[:MAX_PER_DISEASE]} for did, rs in found.items()}
