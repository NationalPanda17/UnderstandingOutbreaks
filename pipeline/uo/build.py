"""Pipeline orchestrator.

    python -m uo.build            # fetch, validate, record revisions, compute, publish
    python -m uo.build --offline  # re-use the last fetched raw files (no network)

Order: fetch -> archive raw (hash) -> change detection -> validate (quarantine on failure) -> record revisions
-> lag estimates and signal flags -> events -> publish static files atomically. Failures never remove the last
good data; they write an issue request (issues only, never pull requests).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import os
import sys
import traceback
from pathlib import Path

import pandas as pd

from . import checks, connectors, coverage as coverage_mod, events as ev, publish, reference, reports as reports_mod, reviews as reviews_mod, signals, subnational, timeseries as ts
from .core import (http_get, CADENCE_DAYS, CONFIG, DATA_OUT, R2_OUT, STATE, Fetch, PipelineError, SchemaChange, iso, load_datasets,
                   load_diseases, load_registry, load_site, load_yaml, read_json, record_issue, utcnow, write_json)

CHECK_EVERY_DAYS = {"daily": 1, "weekly": 1, "monthly": 7, "yearly": 30}


def _save_fetches(name: str, fetches: list[Fetch]) -> None:
    write_json(STATE / "last_fetch" / f"{name}.json",
               [{**f.public(), "raw_path": f.raw_path} for f in fetches], compact=False)


def _load_fetches(name: str) -> list[Fetch] | None:
    recs = read_json(STATE / "last_fetch" / f"{name}.json")
    if not recs:
        return None
    out = []
    for r in recs:
        f = Fetch(**r)
        # State may have been restored on another machine (CI restores it from the private bucket), so stored
        # absolute paths are not trusted: find the raw file by dataset and hash inside this machine's state.
        local = next(iter(sorted((STATE / "raw" / f.dataset_id).glob(f.raw_file_hash + ".*"))), None)
        if local is None:
            return None  # raw bytes are gone: fetch again rather than reuse a record with nothing behind it
        f.raw_path = str(local)
        # The public archive folder is rebuilt on every run and is not part of state. A reused fetch must put
        # its redistributable raw file back, or the snapshot would list a public file that was never uploaded.
        if f.archive_public and f.archive_key:
            pub = R2_OUT / f.archive_key
            if not pub.exists():
                pub.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(local, pub)
        out.append(f)
    return out


def _restore_public_raw(snapshot_id: str) -> None:
    """Put back the redistributable raw files the current snapshot lists.

    The public archive folder is rebuilt on every run. When a run finds no changes it keeps the previous snapshot,
    whose manifest can list a raw file this run did not download again (a reference file that has since been
    replaced upstream, for instance). The bytes are still in private state, so copy them back."""
    snap = read_json(DATA_OUT / "snapshots" / f"{snapshot_id}.json", {})
    for f in snap.get("raw_files", []):
        if not (f.get("archive_public") and f.get("archive_key")):
            continue
        pub = R2_OUT / f["archive_key"]
        if pub.exists():
            continue
        local = next(iter(sorted((STATE / "raw" / f["dataset_id"]).glob(f["raw_file_hash"] + ".*"))), None)
        if local is not None:
            pub.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local, pub)


def _issue_for_failure(ds_id: str, source: dict, err: Exception, status: dict) -> None:
    last_good = status.get(ds_id, {}).get("last_good_snapshot") or "none yet"
    body = [f"**Failing source:** {source['name']} (`{source['id']}`), dataset `{ds_id}`",
            f"**Error:** {type(err).__name__}: {err}",
            f"**Last good snapshot:** {last_good}",
            "**Effect:** the last good data for this dataset stays live. Nothing was changed automatically.",
            "A person needs to review and fix this. The pipeline does not open pull requests."]
    if isinstance(err, SchemaChange):
        body.append("**Schema diff (expected vs found):**\n```diff\n" + err.diff() + "\n```")
    record_issue("source-failure", f"Source failure: {ds_id}", "\n\n".join(body), source_id=source["id"],
                 dedupe_key=f"source-failure-{ds_id}")


def _tell_about_doubts(ds: dict, df: pd.DataFrame, prev: pd.DataFrame | None, today: dt.date) -> None:
    """One issue per dataset for things a person should look at. The update goes on."""
    doubts = ts.doubtful_changes(df, prev, today)
    if df.attrs.get("left_out"):
        doubts.append("rows left out because their code is not a country: " + ", ".join(f"{k} ({v})" for k, v in list(df.attrs["left_out"].items())[:30]))
    doubts += df.attrs.get("late_parts") or []
    doubts += df.attrs.get("totals") or []
    if df.attrs.get("conflicts"):
        doubts.append(f"{df.attrs['conflicts']} places and periods are listed twice with different figures; the first is shown")
    if doubts:
        print("[uo]   to look at,", ds["id"] + ":", " | ".join(doubts), file=sys.stderr, flush=True)
        record_issue("source-doubt", f"Please look at {ds['id']}", "The update went on and the new data is published. These points are unusual:\n\n- "
                     + "\n- ".join(doubts), source_id=ds["source_id"], dedupe_key=f"source-doubt-{ds['id']}")


def address_changed(ds: dict, stored: list[Fetch] | None) -> bool:
    """A numbered release was changed in the configuration: read the new file now, not when the next check is due."""
    return bool(ds.get("release") and stored and stored[0].url != ds["url"])


def newer_release(names: list[str], current: str) -> str | None:
    """The highest release folder above the one in use (V1.4, V1.4.1, V2.0), or None."""
    key = lambda n: tuple(int(x) for x in n[1:].split("."))  # noqa: E731
    found = [n for n in names if re.fullmatch(r"V\d+(\.\d+)*", n) and key(n) > key(current)]
    return max(found, key=key, default=None)


def tell_about_newer_releases(datasets: list[dict], log) -> None:
    """A source that publishes numbered releases stays on the one a person checked; a newer one opens an issue.

    A release can change old figures, so it is never taken over by itself. Not being able to look is not a failure."""
    for ds in datasets:
        if not ds.get("release_listing"):
            continue
        try:
            new = newer_release([x["name"] for x in json.loads(http_get(ds["release_listing"])[0])], ds["release"])
        except Exception as e:  # noqa: BLE001
            log(f"  {ds['id']}: could not look for a newer release ({type(e).__name__})")
            continue
        if new:
            record_issue("new-release", f"A newer release of {ds['id']} is available",
                         f"This site uses {ds['release']}; {new} has been published. Releases can change earlier figures, so compare the two before "
                         "changing `url` and `release` in `config/datasets.yaml`.", source_id=ds["source_id"], dedupe_key=f"new-release-{ds['id']}")


def run(offline: bool = False, now: dt.datetime | None = None) -> dict:
    now = now or utcnow()
    today = now.date()
    site = load_site()
    registry = load_registry()
    diseases_doc = load_diseases()
    datasets = load_datasets()
    ds_by_id = {d["id"]: d for d in datasets}
    status: dict = read_json(STATE / "dataset_status.json", {})
    snapshot_id = now.strftime("%Y%m%dT%H%M%SZ")
    log = lambda *a: print("[uo]", *a, file=sys.stderr, flush=True)  # noqa: E731

    # ---- reference data (places, population, boundaries, gazetteer)
    ref_fetches = None if not offline else {d["id"]: (_load_fetches(d["id"]) or [None])[0]
                                             for d in load_yaml(CONFIG / "datasets.yaml")["reference"]}
    if not ref_fetches or any(v is None for v in ref_fetches.values()):
        log("fetching reference data")
        ref_fetches = reference.fetch_reference(registry)
        for k, f in ref_fetches.items():
            _save_fetches(k, [f])
    rb = lambda k: open(ref_fetches[k].raw_path, "rb").read()  # noqa: E731
    countryinfo = reference.parse_countryinfo(rb("geonames_countryinfo"))
    population = reference.parse_worldbank_population(rb("worldbank_population"))
    boundaries = reference.parse_natural_earth(rb("ne_admin0_50m"), units=rb("ne_map_units_50m"), disputed=rb("ne_disputed_50m"), policy=load_yaml(CONFIG / "boundary_policy.yaml"))
    places = reference.build_places(countryinfo, population, boundaries)
    ref = reference.build_ref(places)
    gazetteer = reference.build_gazetteer(places, reference.parse_admin1(rb("geonames_admin1")),
                                          reference.parse_cities(rb("geonames_cities15000")), reference.parse_admin2(rb("geonames_admin2")))
    boundaries["features"] = [f for f in boundaries["features"] if f["id"] in places]

    # ---- time series: fetch, parse, validate; quarantine on failure
    frames, all_fetches, quarantined = [], {}, []
    for ds in datasets:
        dsid, source = ds["id"], registry[ds["source_id"]]
        st = status.setdefault(dsid, {})
        prev_path = STATE / "normalized" / f"{dsid}.parquet"
        prev = pd.read_parquet(prev_path) if prev_path.exists() else None
        fresh = False
        try:
            due = True
            if st.get("last_checked") and not offline:
                age = (now - dt.datetime.fromisoformat(st["last_checked"].replace("Z", "+00:00"))).total_seconds() / 86400
                due = age >= CHECK_EVERY_DAYS[source["cadence"]] - 0.2 or address_changed(ds, _load_fetches(dsid))
            fetches = _load_fetches(dsid) if (offline or not due) else None
            if fetches is None:
                log("fetching", dsid)
                fetches = connectors.fetch_dataset(ds, registry)
                fresh = True
            # parser_version is part of the key so that a change to how a file is read re-parses unchanged raw files
            raw_hash = "+".join(f.raw_file_hash[:16] for f in fetches) + (f"|p{ds['parser_version']}" if ds.get("parser_version") else "")
            if prev is not None and st.get("raw_hash") == raw_hash and st.get("parser_ok"):
                df = prev  # change detection: identical raw content, nothing to re-validate
            else:
                df = connectors.parse_dataset(ds, fetches, ref)
                problems = ts.validate_dataset(ds, df, prev, today)
                differs, too_far = checks.against_published_totals(df, dsid, load_yaml(CONFIG / "published_totals.yaml"))
                problems += [f"differs from a total the source printed: {x}" for x in too_far]
                if differs:
                    df.attrs["totals"] = [f"differs from a total the source printed: {x}" for x in differs]
                if problems:
                    raise PipelineError("validation failed: " + "; ".join(problems))
                _tell_about_doubts(ds, df, prev, today)
                prev_path.parent.mkdir(parents=True, exist_ok=True)
                df.attrs = {}
                df.to_parquet(prev_path, index=False)
                if st.get("raw_hash") != raw_hash:
                    st["last_changed"] = iso(now)
                st.update(raw_hash=raw_hash, parser_ok=True)
            if fresh:
                # Only a file that was read and passed every check replaces the record of the last one. Otherwise the
                # rows that stay published would point to a file they did not come from.
                _save_fetches(dsid, fetches)
                st["last_checked"] = iso(now)
            st.update(last_success=iso(now), state="ok", error=None, fetch_ids=[f.fetch_id for f in fetches])
            for f in fetches:
                all_fetches[f.fetch_id] = f.public()
            frames.append(df)
            log(f"  {dsid}: {len(df)} records")
        except Exception as e:  # keep last good data, open an issue
            log(f"  {dsid}: FAILED {type(e).__name__}: {e}")
            if not isinstance(e, PipelineError):
                traceback.print_exc()
            _issue_for_failure(dsid, source, e, status)
            st.update(state="quarantined", error=f"{type(e).__name__}: {e}", last_failure=iso(now))
            quarantined.append(dsid)
            if prev is not None:
                frames.append(prev)
                for f in (_load_fetches(dsid) or []):
                    all_fetches.setdefault(f.fetch_id, f.public())

    if not offline:
        tell_about_newer_releases(datasets, log)
    if not frames:
        raise PipelineError("no dataset available (first run with every source failing)")
    df = pd.concat(frames, ignore_index=True)
    derived = [ts.derive_flu_all_systems(df), ts.derive_dengue_annual(df, today)]
    df = pd.concat([df] + [d for d in derived if not d.empty], ignore_index=True)
    df = ts.add_series_ids(df)

    # ---- revision history
    hist_path = STATE / "revisions.parquet"
    history = pd.read_parquet(hist_path) if hist_path.exists() else None
    q_prefixes = tuple(f"{ds_by_id[q]['disease']}.{q}." for q in quarantined)
    new_history, changes = ts.record_revisions(history, df, snapshot_id, q_prefixes)
    snapshots: list[dict] = read_json(STATE / "snapshots.json", [])

    # ---- events
    ev_out = build_events(registry, diseases_doc, places, gazetteer, offline, now, status, all_fetches, log)
    ev_changed = ev_out["changed"]

    linked, linked_at = build_linked_reports(registry, diseases_doc, places, offline, now, status, all_fetches, log)

    coverage = build_coverage(registry, {c["m49"]: c["iso3"] for c in countryinfo if c["iso3"] in places}, offline, now, status, all_fetches, log)

    # ---- subnational products (their own cadence; a failure keeps the last published files)
    sub = subnational.run(registry, offline, now, _load_fetches, _save_fetches, log)

    weekly_regions = subnational.run_weekly(registry, offline, now, _load_fetches, _save_fetches, log)

    is_new_snapshot = (len(changes) > 0) or ev_changed or not snapshots
    if is_new_snapshot:
        new_history.to_parquet(hist_path, index=False)
        snapshots.append({"id": snapshot_id, "created_at": iso(now), "n_value_changes": int(len(changes)),
                          "n_revised": int((changes["kind"] == "revised").sum()) if len(changes) else 0,
                          "n_new": int((changes["kind"] == "new").sum()) if len(changes) else 0,
                          "n_removed": int((changes["kind"] == "removed").sum()) if len(changes) else 0,
                          "events_changed": bool(ev_changed)})
        write_json(STATE / "snapshots.json", snapshots, compact=False)
        history = new_history
        for dsid, st in status.items():
            if st.get("state") == "ok":
                st["last_good_snapshot"] = snapshot_id
    else:
        snapshot_id = snapshots[-1]["id"]
        log("no changes since", snapshot_id)
    write_json(STATE / "dataset_status.json", status, compact=False)
    write_json(STATE / "event_ids.json", ev_out["id_map"], compact=False)
    write_json(STATE / "event_history.json", ev_out["history"], compact=False)

    ctx = publish.Context(site=site, registry=registry, diseases_doc=diseases_doc, datasets=ds_by_id, places=places,
                          boundaries=boundaries, df=df, history=history, snapshots=snapshots, snapshot_id=snapshot_id,
                          fetches=all_fetches, ref_fetches={**{k: f.public() for k, f in ref_fetches.items()}, **({} if not sub else {v['dataset_id']: v for prods in sub.values() for prod in prods for v in prod['fetches'].values()}),
                                       **{v['dataset_id']: v for by in weekly_regions.values() for prod in by.values() for v in prod['fetches'].values()}},
                          status=status, events=ev_out["events"], event_history=ev_out["history"],
                          unmapped=ev_out["unmapped"], subnational=sub, weekly_regions=weekly_regions, linked_reports=linked, linked_reports_at=linked_at, coverage=coverage, now=now, changes=changes if is_new_snapshot else changes.iloc[0:0])
    summary = publish.publish_all(ctx, log)
    _restore_public_raw(snapshot_id)
    # Notice ids this run already knows about. The hourly check (uo.notice_check) compares the live feeds with this
    # list and starts a full update only when a feed lists a notice that is not in it.
    write_json(DATA_OUT / "events" / "report_ids.json", {
        "origin_type": "site-derived", "source_ids": sorted({d["source_id"] for d in load_yaml(CONFIG / "datasets.yaml")["events"]}),
        "snapshot_id": snapshot_id, "generated_at": iso(now), "report_ids": ev_out["known_ids"]})
    summary["changed"] = bool(is_new_snapshot)
    # ---- update history: one line per run (when it ran, whether it published anything, which sources failed), so
    # the status page can show that the site is being kept up and what went wrong. Offline rebuilds are not runs.
    runs: list = read_json(STATE / "run_log.json", [])
    if not offline:
        failed_now = [{"dataset_id": k, "error": str(v.get("error") or "")[:300]} for k, v in sorted(status.items())
                      if v.get("state") == "quarantined" and v.get("last_failure") == iso(now)]
        runs.append({"at": iso(now), "published": bool(is_new_snapshot), "snapshot_id": snapshot_id if is_new_snapshot else None,
                     "sources_checked": len(status), "failed": failed_now,
                     "seconds": int((dt.datetime.now(dt.timezone.utc) - now).total_seconds())})
        runs = runs[-600:]
        write_json(STATE / "run_log.json", runs, compact=False)
    write_json(DATA_OUT / "runs.json", {
        "origin_type": "site-derived", "source_ids": ["uo_site"], "generated_at": iso(now),
        "note": "One entry per pipeline run. 'published' is false when nothing had changed, so nothing was published. "
                "Runs that found nothing new are added to the public list at the next publication.",
        "runs": runs[-200:]})
    log("done", json.dumps(summary))
    return summary


def build_events(registry, diseases_doc, places, gazetteer, offline, now, status, all_fetches, log) -> dict:
    today = now.date()
    reports: list[dict] = []
    failed = []
    cfg = load_yaml(CONFIG / "datasets.yaml")["events"]
    normalizer = ev.DiseaseNormalizer(diseases_doc)
    last_good: dict = read_json(STATE / "event_reports.json", {})
    seen: dict[str, list[str]] = {}  # every notice id the feeds listed this run, kept even if the source is then quarantined
    for ds in cfg:
        dsid, source = ds["id"], registry[ds["source_id"]]
        st = status.setdefault(dsid, {})
        fresh = False
        try:
            fetches = _load_fetches(dsid) if offline else None
            if fetches is None:
                log("fetching", dsid)
                fetches = ev.FETCHERS[ds["connector"]](ds, registry)
                fresh = True
            parse = ev.PARSERS[ds["connector"]]
            reps = []
            for f in fetches:
                reps += parse(ds, open(f.raw_path, "rb").read(), f.fetch_id)
                all_fetches[f.fetch_id] = f.public()
            if ds.get("require_disease"):
                # A general feed: keep only notices whose title names a disease in the vocabulary.
                reps = [r for r in reps if normalizer.normalize(r["title"])[0] is not None]
            seen[dsid] = [r["report_id"] for r in reps]
            # feeds only list current notices: keep earlier ones from the last good run
            known = {r["report_id"]: r for r in last_good.get(dsid, [])}
            for r in reps:
                known[r["report_id"]] = r
            if ds.get("start"):
                # Notices first published before the dataset's start date are not shown (a source may re-issue its
                # archive under new dates). Compared before and after, so the size check below is not tripped.
                early = {i for i, r in known.items() if str(r["published"]) < str(ds["start"])}
                reps = [r for r in reps if r["report_id"] not in early]
                last_good[dsid] = [r for r in last_good.get(dsid, []) if r["report_id"] not in early]
                known = {i: r for i, r in known.items() if i not in early}
                if early:
                    log(f"  {dsid}: {len(early)} notices first published before {ds['start']} left out")
            prev_n = len(last_good.get(dsid, []))
            merged = list(known.values())
            problems = ev.validate_events(merged, prev_n)
            if problems:
                raise PipelineError("validation failed: " + "; ".join(problems))
            if fresh:   # as for the time series: only a good file replaces the record of the last good one
                _save_fetches(dsid, fetches)
                st["last_checked"] = iso(now)
            raw_hash = "+".join(f.raw_file_hash[:16] for f in fetches)
            if st.get("raw_hash") != raw_hash:
                st["last_changed"] = iso(now)
            st.update(last_success=iso(now), state="ok", error=None, raw_hash=raw_hash, fetch_ids=[f.fetch_id for f in fetches])
            last_good[dsid] = merged
            reports += merged
            log(f"  {dsid}: {len(merged)} reports")
        except Exception as e:
            log(f"  {dsid}: FAILED {type(e).__name__}: {e}")
            if not isinstance(e, PipelineError):
                traceback.print_exc()
            _issue_for_failure(dsid, source, e, status)
            st.update(state="quarantined", error=f"{type(e).__name__}: {e}", last_failure=iso(now))
            failed.append(dsid)
            reports += last_good.get(dsid, [])
            for f in (_load_fetches(dsid) or []):
                all_fetches.setdefault(f.fetch_id, f.public())
    write_json(STATE / "event_reports.json", last_good)
    geocoder = ev.Geocoder(places, load_yaml(CONFIG / "country_aliases.yaml"), gazetteer)
    reports = [dict(r) for r in reports]
    # A person's checks of the automated count readings (confirm, correct or reject), applied on every run.
    reviews = (load_yaml(CONFIG / "count_reviews.yaml") or {}).get("reviews") or []
    review_problems: list[str] = []
    reports, unmapped = ev.normalize_reports(reports, normalizer, geocoder, reviews, review_problems)
    if review_problems:
        record_issue("count-review", "Count reviews that could not be applied",
                     "These entries in `config/count_reviews.yaml` did not match an automated reading, so they changed "
                     "nothing. Please check them (never changed automatically):\n\n" + "\n".join(f"- {p}" for p in review_problems),
                     dedupe_key="count-reviews")
    suggested = {r["report_id"]: r.pop("count_suggestion", None) for r in reports}
    if unmapped:
        record_issue("unmapped-disease", "Unmapped disease names in event reports",
                     "These names from official notices are not in `config/diseases.yaml` and are shown under "
                     "\"Other / unclassified\". Please extend the mapping (never guessed automatically):\n\n"
                     + "\n".join(f"- {u}" for u in unmapped), dedupe_key="unmapped-diseases")
    id_map: dict = read_json(STATE / "event_ids.json", {})
    events = ev.group_events(reports, id_map, today)
    history: dict = read_json(STATE / "event_history.json", {})
    # Checks of what the site is about to say (uo.checks): doubtful closures are held, disagreements are reported.
    ev.carry_history(events, history)
    status_reviews, unreadable = checks.read_status_reviews(CONFIG / "status_reviews.yaml")
    held, bad_reviews = checks.hold_doubtful_closures(events, history, status_reviews)
    bad_reviews = unreadable + bad_reviews
    country_entries, bad_country = reviews_mod.read_review_list(CONFIG / "status_reviews.yaml", "countries")
    statements, bad_statements = reviews_mod.read_review_list(CONFIG / "who_statements.yaml", "statements")
    bad_reviews += bad_country + reviews_mod.apply_country_status(events, reports, country_entries)
    bad_reviews += bad_statements + reviews_mod.apply_statements(events, reports, statements)
    if held:
        record_issue("held-change", "Outbreak endings held for review",
                     "These outbreaks would now be shown as declared over, but their case counts were still rising. They stay open "
                     "until a person decides. Add an entry to `config/status_reviews.yaml` to approve or reject each one:\n\n"
                     + "\n".join(f"- {h}" for h in held), dedupe_key="held-endings")
    doubts = checks.inconsistent_events(events) + checks.unplaced_titles(reports)
    if doubts or bad_reviews:
        record_issue("event-check", "Outbreak notices that need a look",
                     "The place of these notices or events is unclear, or a review in `config/status_reviews.yaml` or `config/who_statements.yaml` could not be applied. "
                     "Nothing was changed automatically:\n\n" + "\n".join(f"- {d}" for d in doubts + bad_reviews), dedupe_key="event-checks")
    # Readings nobody has checked are on no page. The full list stays in private state for scripts/count_review_queue.py;
    # those of outbreaks still being reported also open one issue, because their pages show a sentence instead of a figure.
    write_json(STATE / "count_review_queue.json", {"events": [
        {"event_id": e["event_id"], "active": e["rank"]["active"], "reports": [
            {k: r.get(k) for k in ("report_id", "title", "url", "published", "countries", "table_images", "unchecked")} for r in e["reports"]]} for e in events]}, compact=False)
    unchecked = [(e, r, u) for e in events if e["rank"]["active"] for r in e["reports"][-1:] for u in r["unchecked"]]
    if unchecked:
        record_issue("count-check", "Counts in notices, waiting for a check",
                     "The program read these figures in the newest notice of an outbreak that is still being reported. The site shows the sentence, not the number, until "
                     "a person confirms or corrects it. Open each notice, compare, and copy the entry into `config/count_reviews.yaml`. "
                     "In an audit of all readings, more than a third were wrong, so expect to correct some:\n\n"
                     + "\n\n".join(f"- [{r['title']}]({r['url']}) ({r['published']}): “{u['quote']}”" + (f" Look twice: {', '.join(u['hold'])}." if u["hold"] else "")
                                   + "\n\n```yaml\n" + ev.review_entry(r["report_id"], u) + "\n```" for e, r, u in unchecked), dedupe_key="count-checks")
    # Case counts that a notice writes as a word are listed for a person, never published by the program.
    waiting = [(e, r, suggested[r["report_id"]]) for e in events if e["rank"]["active"] and not e["cases"] and not e["counts_withheld"].get("cases") for r in e["reports"] if suggested.get(r["report_id"])]
    if waiting:
        record_issue("count-suggestion", "Case counts written as words, waiting for a check",
                     "These notices state a small number of cases in words. The site shows no count for them. Open each notice, compare, and copy the entry into "
                     "`config/count_reviews.yaml` if it is right (never added automatically):\n\n"
                     + "\n\n".join(f"- [{r['title']}]({r['url']}) ({r['published']}): “{c['quote']}”\n\n```yaml\n- report_id: {r['report_id']}\n  field: cases\n  action: correct\n  value: {c['value']}\n"
                                   f"  case_definition: {c['case_definition']}\n  quote: {json.dumps(c['quote'], ensure_ascii=False)}\n  reviewed: \"YYYY-MM-DD\"\n```" for e, r, c in waiting), dedupe_key="count-suggestions")
    changed = False
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    for e in events:
        fp = ev.event_fingerprint(e)
        h = history.setdefault(e["event_id"], [])
        if not h or {k: v for k, v in h[-1].items() if k != "snapshot_id"} != fp:
            h.append({"snapshot_id": stamp, **fp})
            changed = True
    known_ids = sorted({r["report_id"] for rs in last_good.values() for r in rs} | {i for ids in seen.values() for i in ids})
    return {"events": events, "id_map": id_map, "history": history, "unmapped": unmapped, "changed": changed,
            "known_ids": known_ids}


def build_coverage(registry, m49_to_iso3, offline, now, status, all_fetches, log) -> dict | None:
    """Vaccination coverage (uo.coverage), asked for once a month. A failure keeps the last good files."""
    ds = load_yaml(CONFIG / "datasets.yaml")["vaccine_coverage"]
    dsid = ds["id"]
    st = status.setdefault(dsid, {})
    stored = _load_fetches(dsid)
    if stored and [f.url for f in stored] != [ds["url"].format(id=i["id"]) for i in ds["indicators"]]:
        stored = None
    try:
        due = not stored or not st.get("last_checked") or (now - dt.datetime.fromisoformat(st["last_checked"].replace("Z", "+00:00"))).total_seconds() / 86400 >= CHECK_EVERY_DAYS[registry[ds["source_id"]]["cadence"]] - 0.2
        if due and not offline:
            log("fetching", dsid)
            fresh = coverage_mod.fetch(ds, registry)
            if [f.raw_file_hash for f in fresh] != [f.raw_file_hash for f in stored or []]:
                st["last_changed"] = iso(now)
            _save_fetches(dsid, fresh)
            stored, st["last_checked"] = fresh, iso(now)
            st.update(last_success=iso(now), state="ok", error=None, fetch_ids=[f.fetch_id for f in fresh])
    except Exception as e:
        log(f"  {dsid}: FAILED {type(e).__name__}: {e}")
        if not isinstance(e, PipelineError):
            traceback.print_exc()
        _issue_for_failure(dsid, registry[ds["source_id"]], e, status)
        st.update(state="quarantined", error=f"{type(e).__name__}: {e}", last_failure=iso(now))
    if not stored:
        return None
    for f in stored:
        all_fetches[f.fetch_id] = f.public()
    by_key = {i["key"]: f for i, f in zip(ds["indicators"], stored)}
    parsed = {i["key"]: coverage_mod.parse(Path(by_key[i["key"]].raw_path).read_bytes(), i) for i in ds["indicators"]}
    doc = coverage_mod.document(parsed, ds, m49_to_iso3, by_key, st.get("last_checked"))
    log(f"  {dsid}: {len(doc['places'])} places, {doc['years'][0]}-{doc['years'][-1]}, codes without a place: {doc['unmatched_m49']}")
    if len(doc["places"]) < ds["expected_min_places"]:   # the files are fine, but their country codes no longer meet ours
        e = SchemaChange(f"vaccination coverage: only {len(doc['places'])} places recognised, expected at least {ds['expected_min_places']}")
        _issue_for_failure(dsid, registry[ds["source_id"]], e, status)
        st.update(state="quarantined", error=f"{type(e).__name__}: {e}", last_failure=iso(now))
        return None
    return doc


def build_linked_reports(registry, diseases_doc, places, offline, now, status, all_fetches, log) -> tuple[dict, str | None]:
    """Reports listed by title and link (uo.reports). A failure keeps the last good list, with the day it was read."""
    ds = load_yaml(CONFIG / "datasets.yaml")["linked_reports"]
    dsid = ds["id"]
    st = status.setdefault(dsid, {})
    try:
        fetches = _load_fetches(dsid) if offline else None
        if offline and fetches is None:
            return {}, None
        if fetches is None:
            log("fetching", dsid)
            fetches = reports_mod.fetch(ds, registry, now.date())
            found = [r for f in fetches for r in reports_mod.parse(Path(f.raw_path).read_bytes())]
            if not found:
                raise PipelineError("validation failed: no reports in the window")
            _save_fetches(dsid, fetches)
            st["last_checked"] = iso(now)
            keep = {Path(f.raw_path).name for f in fetches}   # the answer differs every day and is not archived: keep only the newest
            for old in (STATE / "raw" / dsid).iterdir():
                if old.name not in keep:
                    old.unlink()
        st.update(last_success=iso(now), state="ok", error=None, fetch_ids=[f.fetch_id for f in fetches])
    except Exception as e:
        log(f"  {dsid}: FAILED {type(e).__name__}: {e}")
        if not isinstance(e, PipelineError):
            traceback.print_exc()
        _issue_for_failure(dsid, registry[ds["source_id"]], e, status)
        st.update(state="quarantined", error=f"{type(e).__name__}: {e}", last_failure=iso(now))
        fetches = _load_fetches(dsid) or []
    for f in fetches:
        all_fetches[f.fetch_id] = f.public()
    found = [r for f in fetches for r in reports_mod.parse(Path(f.raw_path).read_bytes())]
    grouped = reports_mod.by_disease(found, ev.DiseaseNormalizer(diseases_doc), set(places), now.date())
    log(f"  {dsid}: {len(found)} reports, {sum(map(len, grouped.values()))} name a disease: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(grouped.items())))
    return grouped, st.get("last_checked")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="re-use the last fetched raw files")
    ap.add_argument("--clean", action="store_true", help="remove published data before writing")
    a = ap.parse_args(argv)
    if a.clean and DATA_OUT.exists():
        shutil.rmtree(DATA_OUT)
    try:
        summary = run(offline=a.offline)
        # Tell the workflow whether anything changed, so an unchanged run can stop before building and deploying.
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write(f"changed={'true' if summary.get('changed') else 'false'}\n")
    except PipelineError as e:
        record_issue("pipeline-failure", "Pipeline run failed", f"**Error:** {e}\n\nThe last good snapshot stays live.",
                     dedupe_key="pipeline-failure")
        print(f"[uo] pipeline failed: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
