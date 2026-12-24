"""Tests of the maintenance scripts (backup, issues). Nothing here reaches a network."""
import datetime as dt
import importlib.util
import json
import subprocess
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


B, I = _load("backup_state"), _load("open_issues")


def _state(d: Path, snaps=("s1", "s2")):
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"series_id": ["a", "a"], "period": ["2026-01-05"] * 2, "snapshot_id": ["s1", "s2"], "value": [1.0, 2.0]}).to_parquet(d / "revisions.parquet")
    (d / "snapshots.json").write_text(json.dumps([{"id": s} for s in snaps]))
    for f in ("event_ids.json", "event_history.json", "event_reports.json"):
        (d / f).write_text("{}")
    return d


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    """A folder that answers the few AWS CLI calls the script makes."""
    root = tmp_path / "bucket"
    root.mkdir()
    local = lambda u: root / u.removeprefix("s3://private/") if u.startswith("s3://") else Path(u)  # noqa: E731

    def fake(*a):
        cmd, *rest = [x for x in a if x != "--only-show-errors"]
        rec = "--recursive" in rest
        rest = [local(x) for x in rest if x != "--recursive"]
        if cmd == "ls":
            subs = sorted(p.name for p in rest[0].iterdir()) if rest[0].exists() else []
            if not subs:
                raise subprocess.CalledProcessError(1, "aws", stderr="")
            return "\n".join(f"                           PRE {n}/" for n in subs)
        if cmd == "cp":
            for f in (rest[0].iterdir() if rec else [rest[0]]):
                out = rest[1] / f.name if rec else rest[1]
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(f.read_bytes())
        if cmd == "rm":
            assert "backup" in str(rest[0])
            import shutil
            shutil.rmtree(rest[0])
        return ""
    monkeypatch.setattr(B, "aws", fake)
    monkeypatch.setenv("R2_STATE_BUCKET", "private")
    return root


def test_backups_are_kept_for_eight_weeks_and_twelve_months():
    weeks = [f"2026-W{w:02d}" for w in range(40, 52)]
    make, remove = B.plan({"weekly": weeks, "monthly": ["2026-11", "2026-12"]}, dt.date(2026, 12, 24))
    assert make == ["weekly/2026-W52"] and remove == [f"weekly/2026-W{w}" for w in range(40, 45)]
    assert B.plan({"weekly": ["2026-W52"], "monthly": ["2026-12"]}, dt.date(2026, 12, 24)) == ([], [])
    assert B.plan({"weekly": ["notes"], "monthly": []}, dt.date(2026, 12, 24)) == (["weekly/2026-W52", "monthly/2026-12"], [])   # never touches other names


def test_a_copy_can_be_restored_and_is_checked_both_ways(bucket, tmp_path):
    src = _state(tmp_path / "state")
    B.save(src, dt.date(2026, 12, 24))
    assert sorted(p.name for p in (bucket / "backup").iterdir()) == ["monthly", "weekly"]
    assert B.restore("weekly/2026-W52", tmp_path / "restored") == 0
    assert pd.read_parquet(tmp_path / "restored" / "revisions.parquet").equals(pd.read_parquet(src / "revisions.parquet"))
    assert B.restore("../state", tmp_path / "x") == 2 and not (tmp_path / "x").exists()


def test_a_damaged_state_is_neither_saved_nor_restored_and_removes_nothing(bucket, tmp_path):
    for w in range(40, 52):
        _state(bucket / "backup" / "weekly" / f"2026-W{w}")
    bad = _state(tmp_path / "state", snaps=("s1",))
    with pytest.raises(ValueError, match="does not list"):
        B.save(bad, dt.date(2026, 12, 24))
    assert len(list((bucket / "backup" / "weekly").iterdir())) == 12
    (bucket / "backup" / "weekly" / "2026-W51" / "snapshots.json").unlink()
    with pytest.raises(ValueError, match="missing"):
        B.restore("weekly/2026-W51", tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_issues_are_not_repeated_without_news():
    now = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)
    issue = {"body": "names:\n- X", "createdAt": "2026-12-16T00:00:00Z", "comments": [{"body": "Still occurring.\n\nnames:\n- X", "createdAt": "2026-12-23T00:00:00Z"}]}
    assert not I.worth_a_comment(issue, "names:\n- X", now)
    assert I.worth_a_comment(issue, "names:\n- X\n- Y", now)
    assert I.worth_a_comment({**issue, "comments": []}, "names:\n- X", now)   # eight days without a word: a reminder


def test_settled_issues_are_closed_and_others_left_alone():
    lab = lambda *n: [{"name": x} for x in n]  # noqa: E731
    issues = [{"number": 15, "title": I.FAILED_TITLE, "labels": lab("pipeline")}, {"number": 16, "title": "[pipeline] Unmapped disease names in event reports", "labels": lab("pipeline", "unmapped-disease")},
              {"number": 20, "title": "[pipeline] Source failure: x", "labels": lab("pipeline", "source-failure")}, {"number": 21, "title": "A person's issue", "labels": []}]
    assert [n for n, _ in I.settled(issues, set())] == [15, 16]
    assert [n for n, _ in I.settled(issues, {issues[1]["title"]})] == [15]


def test_workflows_pin_every_action_and_tool_version():
    import re
    for f in (ROOT / ".github" / "workflows").glob("*.yml"):
        t = f.read_text(encoding="utf-8")
        for u in re.findall(r"uses:\s*(\S+)", t):
            assert u.startswith("./") or re.search(r"@[0-9a-f]{40}$", u), f"{f.name}: {u}"
        assert not re.search(r"wrangler@(?!\d+\.\d+\.\d+)", t), f.name
