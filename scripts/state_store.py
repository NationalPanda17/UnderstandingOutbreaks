#!/usr/bin/env python3
"""The pipeline's working state between runs, in the private bucket.

    python scripts/state_store.py restore          # before the pipeline
    python scripts/state_store.py save             # after it: a complete, checked copy, or nothing
    python scripts/state_store.py mark-deployed    # after a deploy: which snapshot is live

Everything the next run needs, except the raw source files, is packed into one archive, ``packs/<run>.tar.gz``. The
small file ``packs/current.json`` names the archive in use and is written last. A run that stops half way through
therefore leaves the previous state in use, whole. Before, about 5,000 files were uploaded one by one, which took six
minutes and could leave the revision history and the list of snapshots out of step.

Raw source files are named by their content, so they are only ever added (``state/raw/``). A run downloads only those it
may read again. The last ten archives are kept. Nothing is ever written to the public bucket.

``restore`` stops the update when the state is missing, damaged or shorter than it was: starting again from nothing
would erase the revision history, which cannot be downloaded again. See docs/BACKUP.md.

Needs the AWS CLI and R2_STATE_BUCKET, R2_ENDPOINT and the AWS_* credentials of the workflow.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from backup_state import verify  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEEP = 10
# What the pipeline reads back from the last published data; everything else there is written anew by every run.
PUBLISHED = ["snapshots", "weekly", "subnational"]
PACK_RX = re.compile(r"\d{8}T\d{6}Z-\w+\.tar\.gz")


def aws(*args: str) -> str:
    return subprocess.run(["aws", "s3", *args, "--endpoint-url", os.environ["R2_ENDPOINT"]], check=True, capture_output=True, text=True).stdout


def bucket() -> str:
    return f"s3://{os.environ['R2_STATE_BUCKET']}"


def listing(prefix: str) -> list[str]:
    try:
        out = aws("ls", f"{bucket()}/{prefix}")
    except subprocess.CalledProcessError as e:
        if (e.stderr or "").strip():   # nothing found is exit code 1 without a message; anything else is a real error
            raise
        return []
    return [ln.split()[-1] for ln in out.splitlines() if ln.strip()]


def sha256(p: pathlib.Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pack(root: pathlib.Path, target: pathlib.Path) -> None:
    state, data = root / "state", root / "site" / "public" / "data" / "v1"
    with tarfile.open(target, "w:gz", compresslevel=3) as t:
        for p in sorted(state.iterdir()):
            if p.name not in ("raw", "issues"):
                t.add(p, arcname=f"state/{p.name}")
        for name in PUBLISHED:
            if (data / name).exists():
                t.add(data / name, arcname=f"site/public/data/v1/{name}")


def raw_needed(root: pathlib.Path) -> set[str]:
    """Raw files the next run may read: the last good file of every dataset, and the public ones the snapshot lists."""
    need = set()
    for f in (root / "state" / "last_fetch").glob("*.json"):
        need |= {f"{r['dataset_id']}/{r['raw_file_hash']}" for r in json.loads(f.read_text(encoding="utf-8")) or []}
    snaps = json.loads((root / "state" / "snapshots.json").read_text(encoding="utf-8"))
    newest = root / "site" / "public" / "data" / "v1" / "snapshots" / f"{snaps[-1]['id']}.json"
    if newest.exists():
        need |= {f"{r['dataset_id']}/{r['raw_file_hash']}" for r in json.loads(newest.read_text(encoding="utf-8"))["raw_files"] if r.get("archive_public")}
    return need


def get_raw(root: pathlib.Path) -> None:
    need = sorted(raw_needed(root))
    if need:
        aws("sync", f"{bucket()}/state/raw/", str(root / "state" / "raw"), "--exclude", "*", *[x for n in need for x in ("--include", f"{n}.*")], "--only-show-errors")
    print(f"raw files the run may need: {len(need)}")


def output(**kv: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.writelines(f"{k}={v}\n" for k, v in kv.items())


def read_remote(name: str) -> dict | None:
    if name not in listing(f"packs/{name}"):
        return None
    return json.loads(aws("cp", f"{bucket()}/packs/{name}", "-"))


def restore(root: pathlib.Path) -> int:
    cur = read_remote("current.json")
    if cur is None:
        if [n for n in listing("packs/") if PACK_RX.fullmatch(n)]:
            raise SystemExit("packs/current.json is missing although archives exist. Nothing was started. See docs/BACKUP.md.")
        # the layout before December 2026: one object per file. Read once; the first save writes an archive.
        print("no archive yet: reading the earlier layout")
        aws("sync", f"{bucket()}/state/", str(root / "state"), "--only-show-errors")
        for name in PUBLISHED:
            aws("sync", f"{bucket()}/published/data/v1/{name}/", str(root / "site" / "public" / "data" / "v1" / name), "--only-show-errors")
        try:
            info = verify(root / "state")
        except Exception as e:
            raise SystemExit(f"the private bucket holds no usable state ({e}). Nothing was started. See docs/BACKUP.md.")
    else:
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t) / "pack.tar.gz"
            aws("cp", f"{bucket()}/packs/{cur['key']}", str(p), "--only-show-errors")
            if sha256(p) != cur["sha256"]:
                raise SystemExit(f"the archive {cur['key']} is damaged. Nothing was started. See docs/BACKUP.md.")
            with tarfile.open(p) as tar:
                tar.extractall(root, filter="data")
        info = verify(root / "state")
        if info["snapshots"] != cur["snapshots"]:
            raise SystemExit(f"the archive holds {info['snapshots']} snapshots, {cur['snapshots']} were expected. Nothing was started.")
        get_raw(root)
    live = (read_remote("deployed.json") or {}).get("snapshot")
    print("restored:", json.dumps(info), "live:", live)
    # The site can be behind the state when a deploy failed after the state was saved: this run must then deploy.
    output(behind="true" if live != info["newest"] else "false")
    return 0


def save(root: pathlib.Path, now: dt.datetime, run: str, allow_fewer: bool = False) -> int:
    info = verify(root / "state")
    cur = read_remote("current.json")
    if cur and info["snapshots"] < cur["snapshots"] and not allow_fewer:
        raise SystemExit(f"refusing to save {info['snapshots']} snapshots over {cur['snapshots']}")
    ours = {s["id"] for s in json.loads((root / "state" / "snapshots.json").read_text(encoding="utf-8"))}
    if cur and cur["newest"] not in ours and not allow_fewer:
        raise SystemExit(f"refusing to save: another run has saved snapshot {cur['newest']}, which this state does not contain")
    if (root / "state" / "raw").exists():
        aws("sync", str(root / "state" / "raw"), f"{bucket()}/state/raw/", "--size-only", "--only-show-errors")
    key = f"{now:%Y%m%dT%H%M%SZ}-{re.sub(r'[^0-9A-Za-z]', '', run) or 'manual'}.tar.gz"
    with tempfile.TemporaryDirectory() as t:
        p, back = pathlib.Path(t) / key, pathlib.Path(t) / "back"
        pack(root, p)
        digest = sha256(p)
        aws("cp", str(p), f"{bucket()}/packs/{key}", "--only-show-errors")
        aws("cp", f"{bucket()}/packs/{key}", str(back), "--only-show-errors")
        if sha256(back) != digest:
            raise SystemExit("the uploaded archive does not match; the previous state stays in use")
        ptr = pathlib.Path(t) / "current.json"
        ptr.write_text(json.dumps({"key": key, "sha256": digest, "snapshots": info["snapshots"], "newest": info["newest"],
                                   "rows": info["rows"], "saved_at": f"{now:%Y-%m-%dT%H:%M:%SZ}"}), encoding="utf-8")
        aws("cp", str(ptr), f"{bucket()}/packs/current.json", "--only-show-errors")
        print(f"saved {key} ({p.stat().st_size / 1e6:.1f} MB):", json.dumps(info))
    old = sorted(n for n in listing("packs/") if PACK_RX.fullmatch(n) and n != key)
    for n in old[:max(0, len(old) + 1 - KEEP)]:
        aws("rm", f"{bucket()}/packs/{n}", "--only-show-errors")
    return 0


def mark_deployed(root: pathlib.Path, now: dt.datetime) -> int:
    """Record what the live site shows, and the notices it knows, for the notice check (which may not reach the site)."""
    data = root / "site" / "public" / "data" / "v1"
    snap = json.loads((data / "manifest.json").read_text(encoding="utf-8"))["snapshot_id"]
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "deployed.json"
        p.write_text(json.dumps({"snapshot": snap, "at": f"{now:%Y-%m-%dT%H:%M:%SZ}"}), encoding="utf-8")
        aws("cp", str(data / "events" / "report_ids.json"), f"{bucket()}/packs/report_ids.json", "--only-show-errors")
        aws("cp", str(p), f"{bucket()}/packs/deployed.json", "--only-show-errors")
    print("live:", snap)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["restore", "save", "mark-deployed"])
    ap.add_argument("--root", type=pathlib.Path, default=ROOT)
    ap.add_argument("--allow-fewer", action="store_true", help="after restoring an older backup, whose history is shorter")
    a = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc)
    try:
        if a.action == "restore":
            return restore(a.root)
        if a.action == "save":
            return save(a.root, now, os.environ.get("GITHUB_RUN_ID", ""), a.allow_fewer)
        return mark_deployed(a.root, now)
    except subprocess.CalledProcessError as e:
        print(f"storage error: {(e.stderr or '').strip()[:500]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
