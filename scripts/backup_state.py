#!/usr/bin/env python3
"""Dated copies of the pipeline state that cannot be downloaded again (above all the revision history).

    python scripts/backup_state.py save      # after a good run: at most one copy per ISO week and one per month
    python scripts/backup_state.py list
    python scripts/backup_state.py restore weekly/2026-W52 --to state      # writes local files only

Copies go to ``backup/`` in the private state bucket, outside ``state/`` and ``published/``, which the update workflow
overwrites. Eight weekly and twelve monthly copies are kept. ``save`` reads every new copy back and checks it before it
counts; only then are older ones removed. Nothing is ever written to the public bucket.

Needs the AWS CLI and R2_STATE_BUCKET, R2_ENDPOINT and the AWS_* credentials of the workflow.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = ["revisions.parquet", "snapshots.json", "event_ids.json", "event_history.json", "event_reports.json", "dataset_status.json", "run_log.json", "flags_seen.json"]
REQUIRED = {"revisions.parquet", "snapshots.json", "event_ids.json", "event_history.json"}
KEEP = {"weekly": 8, "monthly": 12}
NAME_RX = {"weekly": re.compile(r"\d{4}-W\d{2}"), "monthly": re.compile(r"\d{4}-\d{2}")}


def names(today: dt.date) -> dict[str, str]:
    y, w, _ = today.isocalendar()
    return {"weekly": f"{y}-W{w:02d}", "monthly": f"{today:%Y-%m}"}


def plan(existing: dict[str, list[str]], today: dt.date) -> tuple[list[str], list[str]]:
    """(copies to make, copies to remove once the new ones are verified), as "weekly/2026-W52"."""
    make, remove = [], []
    for kind, name in names(today).items():
        have = sorted(n for n in existing.get(kind, []) if NAME_RX[kind].fullmatch(n))
        if name not in have:
            make.append(f"{kind}/{name}")
        remove += [f"{kind}/{n}" for n in sorted({*have, name})[:-KEEP[kind]]]
    return make, remove


def verify(d: pathlib.Path) -> dict:
    """Read a copy the way the pipeline would. Raises when it could not be used."""
    import pandas as pd
    missing = [f for f in REQUIRED if not (d / f).exists()]
    if missing:
        raise ValueError(f"files missing: {', '.join(sorted(missing))}")
    docs = {f: json.loads((d / f).read_text(encoding="utf-8")) for f in FILES if f.endswith(".json") and (d / f).exists()}
    h = pd.read_parquet(d / "revisions.parquet")
    if not {"series_id", "period", "snapshot_id", "value"} <= set(h.columns) or h.empty:
        raise ValueError("the revision history is empty or has unexpected columns")
    known = {s["id"] for s in docs["snapshots.json"]}
    unknown = set(h["snapshot_id"].unique()) - known
    if unknown:
        raise ValueError(f"the revision history names {len(unknown)} snapshots that snapshots.json does not list")
    return {"rows": int(len(h)), "snapshots": len(known), "newest": max(known)}


def aws(*args: str) -> str:
    return subprocess.run(["aws", "s3", *args, "--endpoint-url", os.environ["R2_ENDPOINT"]], check=True, capture_output=True, text=True).stdout


def base() -> str:
    return f"s3://{os.environ['R2_STATE_BUCKET']}/backup"


def existing() -> dict[str, list[str]]:
    out = {}
    for kind in KEEP:
        try:
            listing = aws("ls", f"{base()}/{kind}/")
        except subprocess.CalledProcessError as e:
            if e.stderr.strip():   # an empty folder is exit code 1 without a message; anything else is a real error
                raise
            listing = ""
        out[kind] = [m.group(1) for m in re.finditer(r"PRE (\S+?)/", listing)]
    return out


def save(state: pathlib.Path, today: dt.date) -> int:
    make, remove = plan(existing(), today)
    if make:
        print("current state:", json.dumps(verify(state)))
    for name in make:
        for f in FILES:
            if (state / f).exists():
                aws("cp", str(state / f), f"{base()}/{name}/{f}", "--only-show-errors")
        with tempfile.TemporaryDirectory() as t:
            aws("cp", f"{base()}/{name}/", t, "--recursive", "--only-show-errors")
            print(f"saved and read back {name}:", json.dumps(verify(pathlib.Path(t))))
    for name in remove:
        if not re.fullmatch(r"(weekly|monthly)/[\dW-]+", name):
            raise ValueError(f"refusing to remove {name!r}")
        aws("rm", f"{base()}/{name}/", "--recursive", "--only-show-errors")
        print("removed", name)
    if not make:
        print("this week and month already have a copy")
    return 0


def restore(name: str, to: pathlib.Path) -> int:
    if not re.fullmatch(r"weekly/\d{4}-W\d{2}|monthly/\d{4}-\d{2}", name):
        print("name a copy as weekly/2026-W52 or monthly/2026-12", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as t:
        aws("cp", f"{base()}/{name}/", t, "--recursive", "--only-show-errors")
        info = verify(pathlib.Path(t))
        to.mkdir(parents=True, exist_ok=True)
        for f in FILES:
            if (pathlib.Path(t) / f).exists():
                (to / f).write_bytes((pathlib.Path(t) / f).read_bytes())
    print(f"restored {name} to {to}:", json.dumps(info))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["save", "list", "restore"])
    ap.add_argument("name", nargs="?", default="")
    ap.add_argument("--to", type=pathlib.Path, default=ROOT / "state")
    a = ap.parse_args(argv)
    if a.action == "save":
        return save(ROOT / "state", dt.datetime.now(dt.timezone.utc).date())
    if a.action == "list":
        print(json.dumps(existing(), indent=2))
        return 0
    return restore(a.name, a.to)


if __name__ == "__main__":
    sys.exit(main())
